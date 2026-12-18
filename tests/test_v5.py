"""第 5 版的测试：自己的注入服务 msync（Python 客户端、假设备、真正的 Java 核心）。

在 Windows 上也能跑：python -m unittest discover -s tests -p "test_*.py"
需要 Java 的测试（javac 和 java 都在 PATH 里）没有 Java 时会自动跳过。"""
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="am-test-")  # 第 8 版：失败留档写到临时目录
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "sync"))

import devices as D  # noqa: E402
import msync_proto as M  # noqa: E402
import scrcpy_proto as P  # noqa: E402

HAS_JAVA = bool(shutil.which("javac") and shutil.which("java"))


def make_fake_adb(d):
    if sys.platform == "win32":
        wrapper = os.path.join(d, "adb.bat")
        with open(wrapper, "w") as f:
            f.write(f'@"{sys.executable}" -I "{os.path.join(HERE, "fake_adb.py")}" %*\n')
    else:
        wrapper = os.path.join(d, "adb")
        with open(wrapper, "w") as f:
            f.write(f'#!/bin/sh\nexec "{sys.executable}" -I "{os.path.join(HERE, "fake_adb.py")}" "$@"\n')
        os.chmod(wrapper, os.stat(wrapper).st_mode | stat.S_IEXEC)
    return wrapper


def compile_java(out):
    src = [os.path.join(ROOT, "server", "src", "msync", "Core.java")]
    tdir = os.path.join(ROOT, "server", "test", "msync")
    src += [os.path.join(tdir, f) for f in os.listdir(tdir) if f.endswith(".java")]
    subprocess.run(["javac", "--release", "8", "-nowarn", "-d", out] + src, check=True, capture_output=True)


class ProtoTest(unittest.TestCase):
    def test_sizes_and_roundtrip(self):
        t = 123456789012
        self.assertEqual(len(M.encode_touch(0, 10, 20, t)), 20)
        self.assertEqual(len(M.encode_key(0, 4, t)), 22)
        self.assertEqual(len(M.encode_scroll(1, 2, 0.0, -1.0, t)), 25)
        self.assertEqual(len(M.encode_ping(t)), 9)
        msgs = M.decode_messages(M.encode_touch(2, 10, 20, t) + M.encode_key(1, 4, t + 1)
                                 + M.encode_scroll(1, 2, 0.0, -1.0, t + 2))
        self.assertEqual(msgs[0], (M.MSG_TOUCH, 2, 10, 20, 0xFFFF, t))
        self.assertEqual(msgs[1], (M.MSG_KEY, 1, 4, 0, 0, t + 1))
        self.assertEqual(msgs[2][0], M.MSG_SCROLL)
        self.assertEqual(msgs[2][4], -1.0)
        self.assertEqual(M.encode_touch(1, 0, 0, t)[10:12], b"\x00\x00")   # 抬起时压力为 0

    def test_pong(self):
        data = struct.pack(">Bqqiiii", 4, 99, 1000, 5, 1, 12, 2)
        self.assertEqual(M.decode_pong(data), dict(echo_us=99, uptime_ms=1000, injected=5, late=1,
                                                   max_late_ms=12, reanchors=2))
        self.assertEqual(M.PONG_SIZE, len(data))


class FakeCtl:
    def __init__(self, timestamped):
        self.timestamped = timestamped
        self.calls = []

    def touch(self, *a, **kw):
        self.calls.append((a, kw))


class BroadcastTimestampTest(unittest.TestCase):
    def test_same_timestamp_for_all_and_scrcpy_untouched(self):
        a, b, c = FakeCtl(True), FakeCtl(True), FakeCtl(False)
        slots = [D.DeviceSlot(str(i), None, x) for i, x in enumerate((a, b, c))]
        br = D.Broadcaster(slots)
        br.touch(P.ACTION_DOWN, 0.5, 0.5)
        self.assertEqual(a.calls[0][1], b.calls[0][1])          # 两台 msync 拿到同一个时间
        self.assertIn("t_us", a.calls[0][1])
        self.assertEqual(c.calls[0][1], {})                     # scrcpy 不认这个参数，不传


class _FakeAdbCase(unittest.TestCase):
    SERIALS = ["127.0.0.1:5556", "127.0.0.1:5557", "127.0.0.1:5558"]

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.adb = D.Adb(make_fake_adb(self.dir))
        self._env = dict(os.environ)
        os.environ.update(FAKE_ADB_DIR=self.dir, FAKE_DEVICES=",".join(self.SERIALS), FAKE_SERVER_DELAY="0.1")
        D.ServerLauncher._pushed.clear()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        shutil.rmtree(self.dir, ignore_errors=True)

    def slots(self, **kw):
        out = []
        for s in self.SERIALS:
            f = lambda s=s: D.MsyncControl(self.adb, s, **kw).start()  # noqa: E731
            out.append(D.DeviceSlot(s, f, f()))
        return out


class MsyncFakeDeviceTest(_FakeAdbCase):
    def wait_file(self, path, n, timeout=5):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if os.path.exists(path) and os.path.getsize(path) >= n:
                with open(path, "rb") as f:
                    return f.read()
            time.sleep(0.05)
        self.fail(f"{path} 没收到 {n} 字节")

    def test_broadcast_same_bytes_and_ping(self):
        jar = os.path.join(self.dir, "msync-inject.jar")
        open(jar, "wb").close()
        slots = self.slots(jar=jar, buffer_ms=40)
        b = D.Broadcaster(slots)
        b.touch(P.ACTION_DOWN, 0.5, 0.5)
        b.touch(P.ACTION_MOVE, 0.5, 0.8)
        b.touch(P.ACTION_UP, 0.5, 0.8)
        b.key(P.KEYCODE_BACK)
        n = 3 * 20 + 2 * 22
        data = [self.wait_file(os.path.join(self.dir, s.replace(":", "_") + ".msync.bin"), n) for s in self.SERIALS]
        self.assertEqual(data[0][:n], data[1][:n])
        self.assertEqual(data[0][:n], data[2][:n])
        msgs = M.decode_messages(data[0][:n])
        self.assertEqual([m[1] for m in msgs[:3]], [0, 2, 1])
        self.assertEqual((msgs[1][2], msgs[1][3]), (360, 1023))
        times = [m[-1] for m in msgs]
        self.assertEqual(times, sorted(times))                   # 时间只增不减
        # 探测：统计会回来
        b.injection_stats()
        t0 = time.time()
        while time.time() - t0 < 3 and not slots[0].ctl.stats:
            time.sleep(0.05)
        self.assertEqual(slots[0].ctl.stats.get("injected"), 5)
        self.assertTrue(all(s.ctl.is_alive() for s in slots))
        b.close()

    def test_missing_jar_is_clear_error(self):
        with self.assertRaises(RuntimeError) as cm:
            D.MsyncControl(self.adb, self.SERIALS[0], jar=os.path.join(self.dir, "nope.jar"))
        self.assertIn("注入服务", str(cm.exception))


@unittest.skipUnless(HAS_JAVA, "没有 Java，跳过")
class MsyncJavaTest(_FakeAdbCase):
    """运行真正的 Java 核心（换成 TCP 和记录文件），模拟一台设备很忙：
    用 scrcpy 的方式（按处理时刻打时间）三台的事件间隔各不相同，用 msync 则完全一样。"""

    @classmethod
    def setUpClass(cls):
        cls.cls_dir = tempfile.mkdtemp()
        compile_java(cls.cls_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.cls_dir, ignore_errors=True)

    def test_core_unit(self):
        r = subprocess.run(["java", "-cp", self.cls_dir, "msync.CoreTest"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CoreTest OK", r.stdout)

    def read_log(self, serial, n, timeout=8):
        p = os.path.join(self.dir, serial.replace(":", "_") + ".msync.txt")
        t0 = time.time()
        while time.time() - t0 < timeout:
            if os.path.exists(p):
                with open(p) as f:
                    rows = [l.split() for l in f.read().splitlines()]
                if len(rows) >= n:
                    return rows
            time.sleep(0.05)
        self.fail(f"{serial} 的记录不够 {n} 行")

    def test_spacing_identical_under_load(self):
        jar = os.path.join(self.dir, "msync-inject.jar")
        open(jar, "wb").close()
        os.environ["FAKE_MSYNC_JAVA"] = self.cls_dir
        # 第二台每隔几个事件卡 35 到 70 毫秒，第三台卡得更乱
        os.environ["FAKE_MSYNC_STALL_127_0_0_1_5557"] = "0,35,0,0,70,0"
        os.environ["FAKE_MSYNC_STALL_127_0_0_1_5558"] = "50,0,20,90,0,10,0"
        slots = self.slots(jar=jar, buffer_ms=60)
        b = D.Broadcaster(slots)
        n = 14
        b.touch(P.ACTION_DOWN, 0.5, 0.2)
        for i in range(1, n - 1):
            time.sleep(0.016)
            b.touch(P.ACTION_MOVE, 0.5, 0.2 + 0.04 * i)
        time.sleep(0.016)
        b.touch(P.ACTION_UP, 0.5, 0.2 + 0.04 * (n - 2))
        logs = [self.read_log(s, n) for s in self.SERIALS]
        b.close()
        ev = [[int(r[5]) for r in rows[:n]] for rows in logs]          # 写进事件的时间
        wall = [[int(r[6]) for r in rows[:n]] for rows in logs]        # 真正处理到的时刻
        gaps = [[e[i + 1] - e[i] for i in range(n - 1)] for e in ev]
        self.assertEqual(gaps[0], gaps[1])
        self.assertEqual(gaps[0], gaps[2])
        self.assertTrue(all(12 <= g <= 40 for g in gaps[0]), gaps[0])  # 大约 16 毫秒一次
        wall_gaps = [[w[i + 1] - w[i] for i in range(n - 1)] for w in wall]
        if os.environ.get("SHOW_GAPS"):
            print("\n事件时间间隔:", gaps, "\n处理时刻间隔:", wall_gaps)
        self.assertNotEqual(wall_gaps[0], wall_gaps[2])                # 处理时刻确实被打乱了
        self.assertEqual([r[1] for r in logs[0][:n]], ["0"] + ["2"] * (n - 2) + ["1"])
        self.assertEqual([r[3] for r in logs[0][:n]], [r[3] for r in logs[2][:n]])   # 坐标一样


if __name__ == "__main__":
    unittest.main()


# ======================= 自动化脚本（第 5 版） =======================
sys.path.insert(0, os.path.join(ROOT, "automation"))
import runner as R  # noqa: E402

PKG = "com.tencent.qqmusic"


def make_apk(path, abis=("arm64-v8a",)):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", b"x")
        z.writestr("classes.dex", b"x")
        for a in abis:
            z.writestr(f"lib/{a}/libfoo.so", b"x")
    return path


class El:
    def __init__(self, dev, sel):
        self.dev, self.sel = dev, sel

    def _find(self):
        return self.dev.match(self.sel)

    @property
    def exists(self):
        return self._find() is not None

    @property
    def info(self):
        e = self._find()
        return {"className": e[0], "text": e[1]} if e else {}

    def click(self, timeout=None):
        e = self._find()
        self.dev.on_click(e)


class FakeMusic:
    """音乐软件的假设备：主页 → 搜索页 → 结果页 → 播放。"""

    def __init__(self, serial, installed=False, abis="x86_64,x86", agreement=False, login=False,
                 intent_ok=False, stop_after=None):
        self.serial = serial
        self.installed = installed
        self.abis = abis
        self.agreement = agreement
        self.login = login
        self.intent_ok = intent_ok
        self.stop_after = stop_after
        self.page = "none"
        self.query = ""
        self.play_started = None
        self.pushed = []
        self.calls = []

    # --- 界面元素：(类名, 文字, 名字) ---
    def elements(self):
        if self.page == "home":
            els = [("android.widget.ImageView", "", "search_icon"), ("android.widget.TextView", "推荐", "tab")]
            if self.agreement:
                els += [("android.widget.TextView", "用户协议和隐私政策", "t"), ("android.widget.Button", "同意", "agree")]
            return els
        if self.page == "search":
            return [("android.widget.EditText", self.query, "edit")]
        if self.page == "results":
            return [("android.widget.EditText", self.query, "edit"), ("android.widget.Button", "搜索", "go"),
                    ("android.widget.TextView", self.query.split()[0] + " - 周杰伦", "row0")]
        if self.page == "login":
            return [("android.widget.TextView", "QQ登录", "q"), ("android.widget.TextView", "微信登录", "w")]
        return []

    def match(self, sel):
        found = []
        for e in self.elements():
            cls, text, rid = e
            ok = True
            for k, v in sel.items():
                if k == "instance":
                    continue
                if k == "text":
                    ok &= text == v
                elif k == "textContains":
                    ok &= v in text
                elif k == "descriptionContains":
                    ok &= False
                elif k == "resourceIdMatches":
                    ok &= bool(re.match(v, rid))
                elif k == "className":
                    ok &= cls == v
                elif k in ("clickable", "focused"):
                    ok &= True
            if ok:
                found.append(e)
        i = sel.get("instance", 0)
        return found[i] if i < len(found) else None

    def on_click(self, e):
        self.calls.append(("click", e[2]))
        if e[2] == "search_icon" and not self.agreement:
            self.page = "search"
        elif e[2] == "go":
            pass
        elif e[2] == "row0":
            if self.login:
                self.page = "login"
            else:
                self.play_started = time.monotonic()

    def __call__(self, **sel):
        return El(self, sel)

    # --- uiautomator2 接口 ---
    def shell(self, cmd):
        self.calls.append(("shell", tuple(cmd)))
        if cmd[:2] == ["pm", "path"]:
            return f"package:/data/app/{PKG}/base.apk\n" if self.installed else ""
        if cmd[:2] == ["getprop", "ro.product.cpu.abilist"]:
            return self.abis + "\n"
        if cmd[:2] == ["pm", "install"]:
            if not set(self.abis.split(",")) & {"arm64-v8a"}:
                return "Failure [INSTALL_FAILED_NO_MATCHING_ABIS: Failed to extract native libraries, res=-113]"
            self.installed = True
            return "Success\n"
        if cmd[:2] == ["dumpsys", "media_session"]:
            playing = self.play_started is not None and (
                self.stop_after is None or time.monotonic() - self.play_started < self.stop_after)
            st = 3 if playing else 2
            return ("MEDIA SESSION SERVICE (dumpsys media_session)\n  Sessions Stack - have 1 sessions:\n"
                    f"    QQMusic {PKG}/QQMusic (userId=0)\n      ownerPid=1\n      package={PKG}\n"
                    f"      active=true\n      state=PlaybackState {{state={st}, position=0}}\n")
        if cmd[:2] == ["dumpsys", "audio"]:
            return ""
        if cmd[:2] == ["am", "start"]:
            if self.intent_ok:
                self.play_started = time.monotonic()
                return "Starting: Intent { act=android.media.action.MEDIA_PLAY_FROM_SEARCH }"
            return "Error: Activity not started, unable to resolve Intent"
        return ""

    def push(self, src, dst):
        self.pushed.append((src, dst))

    def app_start(self, pkg, stop=False):
        self.calls.append(("app_start", pkg))
        if self.installed:
            self.page = "home"

    def app_current(self):
        return {"package": PKG if self.page != "none" else "com.android.launcher3"}

    def dump_hierarchy(self):
        return "".join(f'<node class="{c}" text="{t}" content-desc="" />' for c, t, _ in self.elements())

    def send_keys(self, text, clear=False):
        self.query = text

    def press(self, key):
        self.calls.append(("press", key))
        if key == "enter" and self.page == "search":
            self.page = "results"


class MusicScriptTest(unittest.TestCase):
    SER = ["127.0.0.1:5556", "127.0.0.1:5557", "127.0.0.1:5558"]
    SCRIPT = os.path.join(ROOT, "automation", "scripts", "example_music.py")

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_music(self, params, per_device):
        devs, logs = {}, []

        def connect(s):
            devs[s] = FakeMusic(s, **per_device(s))
            return devs[s]
        r = R.ScriptRunner(self.SCRIPT, self.SER, params=params, connect=connect,
                           on_log=lambda s, t: logs.append((s, t)), stagger=0.01).start()
        self.assertTrue(r.wait(60))
        return r, devs, logs

    def test_install_search_and_play_together(self):
        apk = make_apk(os.path.join(self.tmp, "qqmusic.apk"))
        r, devs, logs = self.run_music({"apk": apk, "song": "晴天 周杰伦", "listen": "1"},
                                       lambda s: dict(abis="x86_64,arm64-v8a"))
        self.assertEqual({x.status for x in r.runs.values()}, {R.DONE}, logs)
        starts = [d.play_started for d in devs.values()]
        self.assertTrue(all(starts))
        self.assertLess(max(starts) - min(starts), 0.5)          # 各台差不多同时开始播放
        for d in devs.values():
            self.assertEqual(d.pushed[0][1], "/data/local/tmp/msync-music.apk")
            self.assertIn(("press", "enter"), d.calls)

    def test_x86_only_instance_gets_clear_error_before_install(self):
        apk = make_apk(os.path.join(self.tmp, "qqmusic.apk"))
        r, devs, logs = self.run_music({"apk": apk, "listen": "1"}, lambda s: dict(abis="x86_64,x86"))
        self.assertEqual({x.status for x in r.runs.values()}, {R.FAILED})
        self.assertIn("ARM 转译", r.runs[self.SER[0]].error)
        self.assertEqual(devs[self.SER[0]].pushed, [])            # 没有白白推送安装包

    def test_agreement_and_login_are_left_to_user(self):
        def per(s):
            if s.endswith("5556"):
                return dict(installed=True, agreement=True)
            if s.endswith("5557"):
                return dict(installed=True, login=True)
            return dict(installed=True)
        r, devs, logs = self.run_music({"listen": "1"}, per)
        self.assertEqual(r.runs[self.SER[0]].status, R.NEEDS_USER)
        self.assertIn("隐私", r.runs[self.SER[0]].error)
        self.assertNotIn(("click", "agree"), devs[self.SER[0]].calls)   # 不替你点“同意”
        self.assertEqual(r.runs[self.SER[1]].status, R.NEEDS_USER)
        self.assertIn("登录", r.runs[self.SER[1]].error)
        self.assertEqual(r.runs[self.SER[2]].status, R.DONE)           # 别的设备不用一直等它们

    def test_not_installed_without_apk_needs_user(self):
        r, devs, logs = self.run_music({"listen": "1"}, lambda s: {})
        self.assertEqual({x.status for x in r.runs.values()}, {R.NEEDS_USER})
        self.assertIn("apk=", r.runs[self.SER[0]].error)

    def test_intent_path_and_playback_stopping_detected(self):
        r, devs, logs = self.run_music({"listen": "3"}, lambda s: dict(installed=True, intent_ok=True,
                                                                         stop_after=1.0))
        self.assertEqual({x.status for x in r.runs.values()}, {R.FAILED})
        self.assertIn("播放中途停了", r.runs[self.SER[0]].error)
        self.assertFalse(any(c[0] == "click" and c[1] == "row0" for c in devs[self.SER[0]].calls))


class SettingsSwipeTest(unittest.TestCase):
    """第 4 版报告 6.4：设置从顶部开始时，要多翻几次才看得到“关于手机”。"""

    def test_keeps_swiping(self):
        class Dev:
            def __init__(self):
                self.swipes, self.clicked = 0, None

            def window_size(self):
                return (720, 1280)

            info = {"currentPackageName": "com.android.settings"}

            def app_start(self, pkg):
                pass

            def swipe_ext(self, d, scale=0.9):
                self.swipes += 1

            def press(self, k):
                pass

            def __call__(self, text):
                dev = self

                class S:
                    exists = text == "关于手机" and dev.swipes >= 4

                    def click(self):
                        dev.clicked = text
                return S()
        dev = Dev()
        r = R.ScriptRunner(os.path.join(ROOT, "automation", "scripts", "example_settings.py"), ["x"],
                           connect=lambda s: dev, stagger=0).start()
        self.assertTrue(r.wait(30))
        self.assertEqual(r.runs["x"].status, R.DONE)
        self.assertEqual(dev.swipes, 4)
        self.assertEqual(dev.clicked, "关于手机")


class WaitAllTest(unittest.TestCase):
    def test_wait_all_releases_together_and_skips_finished(self):
        times = {}

        def script(d, ctx):
            if ctx.index == 2:
                raise R.NeedsUser("要登录")
            time.sleep(0.3 * ctx.index)
            ctx.wait_all("go", timeout=5)
            times[ctx.serial] = time.monotonic()
        r = R.ScriptRunner(script, ["a", "b", "c"], connect=lambda s: None, stagger=0).start()
        self.assertTrue(r.wait(10))
        self.assertEqual(r.runs["c"].status, R.NEEDS_USER)
        self.assertLess(abs(times["a"] - times["b"]), 0.15)


class MinutesTest(unittest.TestCase):
    def test_runs_until_time_is_up(self):
        n = []
        r = R.ScriptRunner(lambda d, ctx: (n.append(ctx.round), ctx.sleep(0.2)), ["a"], connect=lambda s: None,
                           stagger=0, minutes=1.0 / 60).start()     # 1 秒
        self.assertTrue(r.wait(10))
        self.assertEqual(r.runs["a"].status, R.DONE)
        self.assertTrue(3 <= len(n) <= 6, n)
