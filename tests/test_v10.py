"""第 10 版的测试：Houdini 上浏览器晚崩溃不再误报打开、示例脚本一次读整屏、升级弹窗只点取消、
看护几台同时记指标、WebGL1 兼容模式、常用应用自动补装、amctl 的新命令和设置。

在 Windows 上也能跑：python -m unittest discover -s tests -p "test_*.py"（要 bash 的几项会自动跳过）
"""
import datetime
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="am-test-")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for sub in ("sync", "automation", "manager", "tools"):
    sys.path.insert(0, os.path.join(ROOT, sub))
sys.path.insert(0, HERE)

import browser as BR  # noqa: E402
from test_v7 import FakeAdbCase, SER  # noqa: E402
import test_v9  # noqa: E402  (它的 FakeD)

CHROME = "com.android.chrome"
NEED_BASH = unittest.skipIf(sys.platform == "win32" or not shutil.which("bash"), "要在 Linux/WSL 的 bash 里跑")
ENV_KEYS = ("FAKE_LATE_CRASH_PKGS", "FAKE_CRASH_AFTER", "FAKE_NATIVE_BRIDGE", "FAKE_BROWSERS", "FAKE_CRASH_PKGS",
            "FAKE_BOOTED")


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "automation", "scripts", name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class AppdataCase(FakeAdbCase):
    def setUp(self):
        super().setUp()
        self._appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = tempfile.mkdtemp()
        self._saved = (BR.DEFAULT_VERIFY, BR.RECHECK_DELAY)

    def tearDown(self):
        BR.DEFAULT_VERIFY, BR.RECHECK_DELAY = self._saved
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        if self._appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._appdata
        super().tearDown()


class TestLateCrash(AppdataCase):
    """第 9 版报告 5.1：Houdini 镜像上 Chrome 159 打开 6 到 8 秒后才崩溃，6 秒的确认窗口会误报“已打开”。"""

    def late_chrome(self, after):
        os.environ["FAKE_BROWSERS"] = CHROME
        os.environ["FAKE_LATE_CRASH_PKGS"] = CHROME
        os.environ["FAKE_CRASH_AFTER"] = str(after)

    def test_recheck_catches_crash_after_window(self):
        self.late_chrome(1.2)
        BR.DEFAULT_VERIFY, BR.RECHECK_DELAY = 0.6, 1.2       # 盯的时间比崩溃早结束，靠复查抓到
        logs = []
        res = BR.open_on_all(self.adb, SER, "example.com", wanted=CHROME, log=logs.append)
        self.assertTrue(all(e and "进程退出" in e for _, e in res.values()), res)
        self.assertTrue(any("最多约" in t for t in logs))

    def test_houdini_window_longer(self):
        self.late_chrome(2.0)
        BR.DEFAULT_VERIFY, BR.RECHECK_DELAY = 1.0, 0
        old_factor, BR.HOUDINI_FACTOR = BR.HOUDINI_FACTOR, 3.0   # 测试里放大差距，机器忙时也稳定
        self.addCleanup(setattr, BR, "HOUDINI_FACTOR", old_factor)
        res = BR.open_on_all(self.adb, SER[:1], "example.com", wanted=CHROME, log=lambda t: None)
        self.assertIsNone(res[SER[0]][1])                     # 普通镜像：1 秒窗口抓不到（说明测试有效）
        os.environ["FAKE_NATIVE_BRIDGE"] = "libhoudini.so"
        self.assertAlmostEqual(BR.verify_seconds(self.adb, SER[0]), 3.0)
        res = BR.open_on_all(self.adb, SER[1:2], "example.com", wanted=CHROME, log=lambda t: None)
        self.assertIn("进程退出", res[SER[1]][1])            # Houdini：窗口长一半，抓到

    def test_verify_seconds_priority(self):
        BR.DEFAULT_VERIFY = 12.0
        self.assertEqual(BR.verify_seconds(self.adb, SER[0]), 12.0)
        os.environ["FAKE_NATIVE_BRIDGE"] = "libhoudini.so"
        self.assertEqual(BR.verify_seconds(self.adb, SER[0]), 18.0)     # 默认：Houdini 18 秒
        os.environ.pop("FAKE_NATIVE_BRIDGE")
        self.assertEqual(BR.verify_seconds(self.adb, SER[0], 3), 3.0)
        import amctl
        self.assertEqual(amctl.main(["config", "browser_verify", "20"]), 0)
        self.assertEqual(BR.verify_seconds(self.adb, SER[0]), 20.0)
        self.assertEqual(amctl.main(["config", "browser_verify", "abc"]), 2)
        self.assertEqual(amctl.main(["config", "browser_verify", "500"]), 2)

    def test_normal_browser_ok_and_sync_window_summary(self):
        BR.DEFAULT_VERIFY, BR.RECHECK_DELAY = 0.5, 0.3
        os.environ["FAKE_BROWSERS"] = CHROME
        import sync_app
        msg = sync_app.make_url_opener(self.adb)(SER, "example.com")
        self.assertEqual(msg, f"{len(SER)} 台都已打开")
        os.environ["FAKE_LATE_CRASH_PKGS"] = CHROME
        os.environ["FAKE_CRASH_AFTER"] = "0.6"
        msg = sync_app.make_url_opener(self.adb)(SER, "example.com")
        self.assertIn(f"0 台已打开，{len(SER)} 台没打开", msg)

    def test_amctl_open_verify_flag(self):
        import amctl
        os.environ["FAKE_BROWSERS"] = CHROME
        os.environ["FAKE_LATE_CRASH_PKGS"] = CHROME
        os.environ["FAKE_CRASH_AFTER"] = "0.5"
        BR.RECHECK_DELAY = 0.2
        args = ["browser", "open", "example.com", "--browser", "chrome", "--adb", self.adb.exe,
                "--serials", SER[0]]
        self.assertEqual(amctl.main(args + ["--verify", "1.5"]), 1)
        self.assertEqual(amctl.main(args + ["--verify", "0"]), 0)   # 0 = 不检查


class TestExampleBrowserFast(FakeAdbCase):
    def tearDown(self):
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        super().tearDown()

    def test_slow_screen_still_bounded(self):
        """每读一次界面要 1 秒（像 Houdini）时，Chrome 晚崩溃也能在几秒内报出来，不会拖到三分钟。"""
        import runner as R

        class SlowD(test_v9.FakeD):
            def dump_hierarchy(self):
                time.sleep(1.0)
                return '<hierarchy><node text="" resource-id="x" bounds="[0,0][1,1]"/></hierarchy>'

        os.environ["FAKE_BROWSERS"] = CHROME
        os.environ["FAKE_LATE_CRASH_PKGS"] = CHROME
        os.environ["FAKE_CRASH_AFTER"] = "2"
        t0 = time.monotonic()
        r = R.ScriptRunner(os.path.join(ROOT, "automation", "scripts", "example_browser.py"), SER[:2],
                           connect=lambda s: SlowD(self.adb, s), stagger=0,
                           params={"url": "example.com", "browser": "chrome", "scrolls": "0", "wait": "15"},
                           evidence_dir=tempfile.mkdtemp())
        r.start().wait(60)
        for s in SER[:2]:
            self.assertEqual(r.runs[s].status, R.FAILED, r.runs[s].error)
            self.assertIn("进程退出", r.runs[s].error)
        self.assertLess(time.monotonic() - t0, 12)

    def test_screen_nodes(self):
        m = load_script("example_browser")

        class D:
            def dump_hierarchy(self):
                return ('<hierarchy><node index="0" text="example.com" resource-id="com.android.chrome:id/url_bar" '
                        'content-desc="" bounds="[0,0][9,9]"/></hierarchy>')
        nodes = m.screen_nodes(D())
        self.assertEqual(nodes[0]["resource-id"], "com.android.chrome:id/url_bar")
        self.assertEqual(nodes[0]["text"], "example.com")


class FakeCtx:
    def __init__(self):
        self.logs = []

    def log(self, t):
        self.logs.append(t)

    def sleep(self, s):
        pass


class FakeMusicD:
    def __init__(self, xml, fail_click=False):
        self.xml, self.fail_click, self.clicks = xml, fail_click, []

    def dump_hierarchy(self):
        return self.xml

    def app_current(self):
        return {"package": "com.tencent.qqmusic"}

    def click(self, x, y):
        if self.fail_click:
            raise RuntimeError("gone")
        self.clicks.append((x, y))


def node(text, b):
    return f'<node text="{text}" resource-id="" content-desc="" bounds="{b}"/>'


class TestMusicDialogs(unittest.TestCase):
    def setUp(self):
        self.m = load_script("example_music")

    def test_upgrade_only_cancel(self):
        xml = "<hierarchy>" + node("发现新版本", "[0,0][720,100]") + node("马上升级", "[400,780][680,860]") \
              + node("取消", "[40,780][400,860]") + "</hierarchy>"
        d, ctx = FakeMusicD(xml), FakeCtx()
        self.assertTrue(self.m.check_blockers(d, ctx, "com.tencent.qqmusic"))
        self.assertEqual(d.clicks, [(220, 820)])               # 点的是“取消”的中心
        self.assertIn("没有升级", ctx.logs[-1])

    def test_skip_with_countdown_and_gone(self):
        xml = "<hierarchy>" + node("跳过 3", "[600,40][700,100]") + "</hierarchy>"
        d, ctx = FakeMusicD(xml), FakeCtx()
        self.assertTrue(self.m.check_blockers(d, ctx, "com.tencent.qqmusic"))
        self.assertEqual(d.clicks, [(650, 70)])
        d2, ctx2 = FakeMusicD(xml, fail_click=True), FakeCtx()
        self.assertTrue(self.m.check_blockers(d2, ctx2, "com.tencent.qqmusic"))   # 点不到也不报错
        self.assertIn("没点到", ctx2.logs[-1])

    def test_nothing_to_dismiss(self):
        d = FakeMusicD("<hierarchy>" + node("推荐", "[0,0][100,100]") + "</hierarchy>")
        self.assertFalse(self.m.check_blockers(d, FakeCtx(), "com.tencent.qqmusic"))
        self.assertEqual(d.clicks, [])


class TestApps(AppdataCase):
    def apk(self):
        return os.path.join(ROOT, "browser", "am-browser.apk")

    def test_ensure_installs_missing_once(self):
        import apps as A
        logs = []
        res = A.ensure_apps(self.adb, SER, [self.apk()], log=logs.append)
        for s in SER:
            self.assertEqual(res[s], [(BR.BUILTIN_PKG, None)])
            self.assertEqual(self.read(s, "reasons.txt"), ["4"])    # 按“用户安装”登记，桌面放图标
        self.assertIn("新装 3 个", logs[-1])
        res = A.ensure_apps(self.adb, SER, [self.apk()], log=logs.append)
        self.assertTrue(all(r == [(BR.BUILTIN_PKG, "已装过")] for r in res.values()))
        self.assertEqual(self.read(SER[0], "reasons.txt"), ["4"])    # 没有再装

    def test_not_booted(self):
        import apps as A
        os.environ["FAKE_BOOTED"] = "0"
        res = A.ensure_apps(self.adb, SER[:1], [self.apk()], log=lambda t: None, boot_timeout=0.1)
        self.assertEqual(res[SER[0]], [(BR.BUILTIN_PKG, "这台没开机完成")])

    def test_amctl_apps(self):
        import amctl
        import apps as A
        self.assertEqual(amctl.main(["apps"]), 0)
        self.assertEqual(amctl.main(["apps", "set", "/no/such.apk"]), 2)
        self.assertEqual(amctl.main(["apps", "set", self.apk()]), 0)
        self.assertEqual(A.preset_files()[0], [os.path.abspath(self.apk())])
        self.assertEqual(amctl.main(["apps", "install", "--adb", self.adb.exe, "--serials", ",".join(SER)]), 0)
        self.assertEqual(self.read(SER[2], "reasons.txt"), ["4"])
        self.assertEqual(amctl.main(["apps", "clear"]), 0)
        self.assertEqual(A.preset_files(), ([], []))

    def test_preset_parse(self):
        import apps as A
        files, missing = A.preset_files({"preset_apks": f'"{self.apk()}"; /gone/x.apk ;'})
        self.assertEqual(files, [self.apk()])
        self.assertEqual(missing, ["/gone/x.apk"])


class TestWebgl(AppdataCase):
    def test_on_off_and_amctl(self):
        import amctl
        import apps as A
        import devices as D
        self.assertFalse(A.webgl_state(self.adb, SER[0]))
        res = A.set_webgl(self.adb, SER, True, log=lambda t: None)
        self.assertTrue(all(e is None for e in res.values()))
        self.assertTrue(A.webgl_state(self.adb, SER[1]))
        self.assertEqual(amctl.main(["webgl", "off", "--adb", self.adb.exe, "--serials", SER[0]]), 0)
        self.assertFalse(A.webgl_state(self.adb, SER[0]))
        self.assertTrue(A.webgl_state(self.adb, SER[1]))
        self.assertEqual(D.load_config()["webgl_compat"], "0")
        self.assertEqual(D.instance_env()["WEBGL_COMPAT"], "0")
        self.assertEqual(amctl.main(["config", "webgl_compat", "2"]), 2)
        self.assertEqual(amctl.main(["config", "webgl_compat", "1"]), 0)

    def test_off_keeps_other_contents(self):
        import apps as A
        path = os.path.join(self.dir, f"{SER[0].replace(':', '_')}.webview-cmdline")
        with open(path, "w") as f:
            f.write("_ --some-other-flag\n")
        A.set_webgl(self.adb, SER[:1], False, log=lambda t: None)
        self.assertTrue(os.path.exists(path))                 # 不是本程序写的，不删


FAKE_DOCKER = r'''#!/bin/bash
S="${FAKE_STATE:?}"
case "$1" in
  image|ps) exit 0;;
  inspect) echo "";;
  run) shift; printf '%s\n' "$@" >> "$S/run-args"; echo cid;;
  exec)
    case "$*" in
      *sys.boot_completed*) echo 1;;
      *webview-command-line*) echo "$2 $*" >> "$S/webgl";;
    esac;;
  stats) echo stats;;
esac
'''


@NEED_BASH
class TestStartWebgl(unittest.TestCase):
    def run_script(self, env_extra):
        tmp = tempfile.mkdtemp()
        wsl = os.path.join(tmp, "wsl")
        shutil.copytree(os.path.join(ROOT, "wsl"), wsl)
        with open(os.path.join(wsl, "check_kernel.sh"), "w") as f:
            f.write("exit 0\n")
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "docker"), "w") as f:
            f.write(FAKE_DOCKER)
        os.chmod(os.path.join(bindir, "docker"), 0o755)
        state = os.path.join(tmp, "state")
        os.makedirs(state)
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], FAKE_STATE=state, **env_extra)
        r = subprocess.run(["bash", os.path.join(wsl, "start_instances.sh"), "2"], env=env, capture_output=True,
                           text=True, timeout=60)
        path = os.path.join(state, "webgl")
        return r, (open(path).read().splitlines() if os.path.exists(path) else [])

    def test_default_on(self):
        r, lines = self.run_script({})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(lines), 2)
        self.assertTrue(all("--ignore-gpu-blocklist" in x and "chmod 644" in x for x in lines))
        self.assertIn("已打开 WebGL1 兼容模式", r.stdout)

    def test_off_removes_only_ours(self):
        r, lines = self.run_script({"WEBGL_COMPAT": "0"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(all("rm -f" in x and "--ignore-gpu-blocklist" in x for x in lines))
        self.assertNotIn("已打开 WebGL1", r.stdout)


@NEED_BASH
class TestWatchdogParallel(unittest.TestCase):
    def test_same_planned_time_on_all(self):
        tmp = tempfile.mkdtemp()
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        # 每次采集要 1 秒：串行时第二台会晚 1 秒，并行时两台同一时间
        slow = open(os.path.join(HERE, "fake_docker.sh")).read().replace(
            "*/system/bin/sh\\ -c*)\n", "*/system/bin/sh\\ -c*)\n        sleep 1\n")
        with open(os.path.join(bindir, "docker"), "w") as f:
            f.write(slow)
        os.chmod(os.path.join(bindir, "docker"), 0o755)
        state = os.path.join(tmp, "state")
        os.makedirs(state)
        logs = os.path.join(tmp, "logs")
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], FAKE_DOCKER_STATE=state,
                   INTERVAL="1", MAX_ROUNDS="7", GFX_EVERY="0", METRICS_INTERVAL="3", LOG_DIR=logs)
        env.pop("METRICS_EVERY", None)
        subprocess.run(["bash", os.path.join(ROOT, "wsl", "watchdog.sh")], env=env, capture_output=True, timeout=90)
        rows = {}
        for n in ("redroid-1", "redroid-2"):
            with open(os.path.join(logs, f"metrics-{n}.csv"), encoding="utf-8") as f:
                rows[n] = [r.split(",")[0] for r in f.read().splitlines()[1:]]
        self.assertGreaterEqual(len(rows["redroid-1"]), 2, rows)
        self.assertEqual(rows["redroid-1"], rows["redroid-2"])        # 两台记的是同一个计划时间
        ts = [datetime.datetime.strptime(t, "%Y-%m-%d_%H:%M:%S") for t in rows["redroid-1"]]
        self.assertTrue(all((b - a).total_seconds() % 3 == 0 for a, b in zip(ts, ts[1:])), rows)


@NEED_BASH
class TestStopOnlyNumbered(unittest.TestCase):
    """第 9 版报告 3.4：stop_instances.sh --rm 把另开的 redroid-houdini-test 也删了。"""

    def run_stop(self, env_extra):
        tmp = tempfile.mkdtemp()
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "docker"), "w") as f:
            f.write('#!/bin/bash\ncase "$1" in\n  ps) printf "redroid-1\\nredroid-2\\nredroid-houdini-test\\nother\\n";;\n'
                    '  *) echo "$*" >> "$STATE";;\nesac\n')
        os.chmod(os.path.join(bindir, "docker"), 0o755)
        state = os.path.join(tmp, "calls")
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], STATE=state, **env_extra)
        subprocess.run(["bash", os.path.join(ROOT, "wsl", "stop_instances.sh"), "--rm"], env=env, check=True,
                       capture_output=True)
        return open(state).read()

    def test_default_numbered_only(self):
        calls = self.run_stop({})
        self.assertIn("rm redroid-1 redroid-2", calls.replace("\n", " "))
        self.assertNotIn("houdini-test", calls)

    def test_all(self):
        self.assertIn("redroid-houdini-test", self.run_stop({"ALL": "1"}))


class TestVersion(unittest.TestCase):
    def test_version(self):
        from version import VERSION
        self.assertEqual(VERSION, "0.10.0")


if __name__ == "__main__":
    unittest.main()
