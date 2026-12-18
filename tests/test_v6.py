"""第 6 版的测试：列表接管拖动的偏差（模拟）、TouchShaper、注入记录、重采样检查。

在 Windows 上也能跑：python -m unittest discover -s tests -p "test_*.py"
"""
import os
import sys
import tempfile
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="am-test-")  # 第 8 版：失败留档写到临时目录
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "sync"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "automation"))
sys.path.insert(0, os.path.join(ROOT, "manager"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import gestures as G  # noqa: E402
import scrcpy_proto as P  # noqa: E402
from sim_android_list import VirtualClock, record, simulate_list, spread  # noqa: E402

SIZE = (720, 1280)


def scenario(kind, shaper_on, clock=None):
    """在虚拟时间里跑一种操作，返回发给实例的事件 [(t_ms, action, fy)]。"""
    c = clock or VirtualClock()
    touch, events = record(c)
    hold = G.TAKEOVER_HOLD_MS if shaper_on else 0
    sh = G.TouchShaper(c.after, touch, size=lambda: SIZE, hold_ms=hold, now=c.now)
    extra = G.WHEEL_TAKEOVER_EXTRA if shaper_on else 0.0
    if kind.startswith("wheel"):
        w = G.WheelDragger(c.after, sh.touch, now=c.now, takeover_extra=extra)
        n, gap = {"wheel1": (1, 0), "wheel3_slow": (3, 300), "wheel3_fast": (3, 150)}[kind]
        for k in range(n):
            c.after(k * gap, lambda: w.notch(0.5, 0.6, -1))
    elif kind == "drag":
        # 鼠标匀速拖动 400 毫秒（每 16 毫秒一个移动），停住后停稳再松手
        rel = G.SteadyRelease(c.after, sh.touch)
        sh.touch(P.ACTION_DOWN, 0.5, 0.8)
        for i in range(1, 26):
            c.after(i * 16, lambda i=i: sh.touch(P.ACTION_MOVE, 0.5, 0.8 - 0.4 * i / 25))
        c.after(26 * 16 + 300, lambda: rel.start(0.5, 0.4))
    c.run()
    return events


class TestListTakeover(unittest.TestCase):
    """模拟安卓列表：第 5 版（没有 TouchShaper）各台差 16 像素的整数倍，第 6 版为 0。"""

    def test_v5_reproduces_offsets(self):
        worst = max(max(spread(scenario(k, False))) for k in ("wheel1", "wheel3_slow", "drag"))
        self.assertGreaterEqual(worst, 16)

    def test_v6_removes_offsets(self):
        for kind in ("wheel1", "wheel3_slow", "wheel3_fast", "drag"):
            for jitter in (0, 30):
                with self.subTest(kind=kind, jitter=jitter):
                    self.assertEqual(max(spread(scenario(kind, True), jitter_ms=jitter)), 0)

    def test_wheel_distance_kept(self):
        """接管会吃掉开头 3%，滚轮多拖一点补回：一格仍约滚 10% 屏幕高度。"""
        px = simulate_list(scenario("wheel1", True))
        self.assertAlmostEqual(px / 1280, G.WHEEL_STEP, delta=0.01)
        px3 = simulate_list(scenario("wheel3_slow", True))
        self.assertAlmostEqual(px3 / 1280, 3 * G.WHEEL_STEP, delta=0.015)


class TestTouchShaper(unittest.TestCase):
    def make(self, hold=G.TAKEOVER_HOLD_MS):
        c = VirtualClock()
        touch, ev = record(c)
        sh = G.TouchShaper(c.after, touch, size=lambda: SIZE, hold_ms=hold, now=c.now)
        return c, sh, ev

    def test_tap_passes_through(self):
        c, sh, ev = self.make()
        sh.touch(P.ACTION_DOWN, 0.5, 0.5)
        c.after(5, lambda: sh.touch(P.ACTION_MOVE, 0.5, 0.505))
        c.after(80, lambda: sh.touch(P.ACTION_UP, 0.5, 0.505))
        c.run()
        self.assertEqual([a for _, a, _ in ev], [P.ACTION_DOWN, P.ACTION_UP])
        self.assertEqual(ev[-1][0], 80)
        self.assertEqual(sh.takeovers, 0)

    def test_takeover_jump_and_hold(self):
        c, sh, ev = self.make()
        sh.touch(P.ACTION_DOWN, 0.5, 0.8)
        for i in range(1, 30):
            c.after(i * 16, lambda i=i: sh.touch(P.ACTION_MOVE, 0.5, 0.8 - 0.01 * i))
        c.after(30 * 16, lambda: sh.touch(P.ACTION_UP, 0.5, 0.5))
        c.run()
        moves = [(t, y) for t, a, y in ev if a == P.ACTION_MOVE]
        t0, y0 = moves[0]
        self.assertGreaterEqual(t0, G.TAKEOVER_MIN_MS)
        self.assertGreater(0.8 - y0, G.TAKEOVER_DIST)              # 超过阈值
        self.assertLessEqual(0.8 - y0, G.TAKEOVER_DIST * 1.05 + 1e-9)  # 固定走 dist，不是最新位置
        self.assertGreaterEqual(moves[1][0] - t0, G.TAKEOVER_HOLD_MS)       # 停够了才发下一步
        self.assertEqual(ev[-1][1], P.ACTION_UP)
        self.assertAlmostEqual(ev[-1][2], 0.5)

    def test_quick_flick_up_deferred(self):
        c, sh, ev = self.make()
        sh.touch(P.ACTION_DOWN, 0.5, 0.8)
        c.after(10, lambda: sh.touch(P.ACTION_MOVE, 0.5, 0.6))
        c.after(20, lambda: sh.touch(P.ACTION_UP, 0.5, 0.5))
        c.run()
        acts = [a for _, a, _ in ev]
        self.assertEqual(acts[0], P.ACTION_DOWN)
        self.assertEqual(acts[-1], P.ACTION_UP)
        self.assertGreaterEqual(ev[-1][0], 20 + G.TAKEOVER_HOLD_MS - 20)
        self.assertEqual(acts.count(P.ACTION_UP), 1)

    def test_new_down_flushes_pending_up(self):
        c, sh, ev = self.make()
        sh.touch(P.ACTION_DOWN, 0.5, 0.8)
        c.after(50, lambda: sh.touch(P.ACTION_MOVE, 0.5, 0.6))
        c.after(60, lambda: sh.touch(P.ACTION_UP, 0.5, 0.6))
        c.after(70, lambda: sh.touch(P.ACTION_DOWN, 0.3, 0.3))
        c.after(500, lambda: sh.touch(P.ACTION_UP, 0.3, 0.3))
        c.run()
        acts = [a for _, a, _ in ev if a != P.ACTION_MOVE]
        self.assertEqual(acts, [P.ACTION_DOWN, P.ACTION_UP, P.ACTION_DOWN, P.ACTION_UP])

    def test_disabled_is_passthrough(self):
        c, sh, ev = self.make(hold=0)
        sh.touch(P.ACTION_DOWN, 0.5, 0.8)
        sh.touch(P.ACTION_MOVE, 0.5, 0.7)
        sh.touch(P.ACTION_UP, 0.5, 0.7)
        self.assertEqual([(a, y) for _, a, y in ev],
                         [(P.ACTION_DOWN, 0.8), (P.ACTION_MOVE, 0.7), (P.ACTION_UP, 0.7)])

    def test_horizontal_uses_aspect(self):
        """横向 3% 屏幕高度换算成宽度比例更大：720 宽时要走 0.03*1280/720 才接管。"""
        c, sh, ev = self.make()
        sh.touch(P.ACTION_DOWN, 0.5, 0.5)
        c.after(50, lambda: sh.touch(P.ACTION_MOVE, 0.54, 0.5))
        c.run()
        self.assertEqual(sh.takeovers, 0)
        c.after(10, lambda: sh.touch(P.ACTION_MOVE, 0.6, 0.5))
        c.run()
        self.assertEqual(sh.takeovers, 1)



class TestScreencapCheck(unittest.TestCase):
    """报告 6.2：截图报 gralloc 错误、被报错打断时不显示成花屏。"""

    def test_cases(self):
        import devices as D
        good = D.PNG_SIG + b"x" * 100 + D.PNG_END
        self.assertEqual(D.check_screencap(good), "")
        self.assertIn("重启", D.check_screencap(b"E gralloc-mapper is missing\n" + good))
        self.assertIn("重启", D.check_screencap(good[:50] + b"Aborted"))
        self.assertIn("不完整", D.check_screencap(good[:60]))
        self.assertIn("没拿到", D.check_screencap(b""))
        self.assertIn("不是图片", D.check_screencap(b"error: device offline"))


class TestHardStop(unittest.TestCase):
    """报告 6.3：按时间跑，默认跑完当前一轮；hard_stop 到点立即停，算完成。"""

    @staticmethod
    def script(d, ctx):
        for _ in range(10):
            ctx.sleep(0.2)     # 一轮约 2 秒

    def run_it(self, hard):
        from runner import ScriptRunner, DONE
        r = ScriptRunner(self.script, ["a", "b"], minutes=0.5 / 60, hard_stop=hard,
                         connect=lambda s: object(), stagger=0).start()
        t0 = time.monotonic()
        self.assertTrue(r.wait(10))
        used = time.monotonic() - t0
        self.assertTrue(all(x.status == DONE for x in r.runs.values()))
        return used, r

    def test_soft_finishes_round(self):
        used, r = self.run_it(False)
        self.assertGreaterEqual(used, 1.9)                 # 0.5 秒到点，仍跑完 2 秒的一轮
        self.assertTrue(all(x.rounds_done == 1 for x in r.runs.values()))

    def test_hard_stops_at_deadline(self):
        used, r = self.run_it(True)
        self.assertLess(used, 0.9)
        self.assertTrue(all(x.rounds_done == 0 for x in r.runs.values()))

    def test_cli_flag(self):
        import run_script
        a = run_script.parse_args(["x.py", "--minutes", "1", "--hard-stop"])
        self.assertTrue(a.hard_stop)


class TestBenchHelpers(unittest.TestCase):
    def test_displacement(self):
        from sync_bench import displacement, parse_nodes
        def xml(shift):
            nodes = "".join(f'<node text="item {i}" resource-id="t" class="T" content-desc="" '
                            f'bounds="[0,{100 * i - shift}][720,{100 * i - shift + 80}]"/>' for i in range(10))
            return (f'<?xml version="1.0"?><hierarchy><node text="标题" class="T" content-desc="" '
                    f'bounds="[0,0][720,80]"/>{nodes}<node text="dup" class="T" content-desc="" bounds="[0,1][1,2]"/>'
                    f'<node text="dup" class="T" content-desc="" bounds="[0,1][1,2]"/></hierarchy>')
        self.assertEqual(displacement(parse_nodes(xml(0)), parse_nodes(xml(128))), 128)
        self.assertEqual(displacement(parse_nodes(xml(0)), parse_nodes(xml(0))), 0)
        self.assertIsNone(displacement(parse_nodes(xml(0)), parse_nodes("<hierarchy/>")))
        self.assertEqual(parse_nodes("not xml"), {})

    def test_trace_parse(self):
        import devices as D
        rows = D.parse_trace("T 0 1 2 1000 50 50 51\nT 2 1 3 1016 66 68 69\njunk\nK 1 4 0 1100 150 150 150\n")
        self.assertEqual(len(rows), 3)
        st = D.trace_summary(rows)
        self.assertEqual(st["late_max"], 2)
        self.assertEqual(st["cost_max"], 1)
        self.assertEqual(st["gap_max"], 0)


class TestResamplingAndTraceArgs(unittest.TestCase):
    def setUp(self):
        from test_v5 import make_fake_adb
        import devices as D
        self.D = D
        self.dir = tempfile.mkdtemp()
        os.environ["FAKE_ADB_DIR"] = self.dir
        self.adb = D.Adb(make_fake_adb(self.dir))

    def tearDown(self):
        for k in ("FAKE_RESAMPLING", "FAKE_RESAMPLING_127_0_0_1_5557"):
            os.environ.pop(k, None)

    def test_read_resampling(self):
        os.environ["FAKE_RESAMPLING"] = "0"
        os.environ["FAKE_RESAMPLING_127_0_0_1_5557"] = ""
        self.assertTrue(self.D.resampling_off(self.D.read_resampling(self.adb, "127.0.0.1:5556")))
        self.assertFalse(self.D.resampling_off(self.D.read_resampling(self.adb, "127.0.0.1:5557")))

    def test_trace_command(self):
        D = self.D
        l1 = D.MsyncLauncher(self.adb, "s", D.MSYNC_JAR, 50)
        l2 = D.MsyncLauncher(self.adb, "s", D.MSYNC_JAR, 50, trace=D.trace_remote_path("127.0.0.1:5556"))
        self.assertEqual(l1.command([])[-1], "50")
        self.assertEqual(l2.command([])[-1], "/data/local/tmp/msync-trace-127_0_0_1_5556.txt")



class FakeWin:
    """假的 Windows 命令：模拟一台没装 WSL 的电脑，一步步装好。"""

    def __init__(self):
        self.calls = []
        self.wsl_ok = False
        self.distros = []
        self.kernel = "6.6.87.2-microsoft-standard-WSL2"
        self.docker = False
        self.image = False
        self.running = 0
        self.virt = "H=False\nV=True"

    def run(self, args, timeout=600, env=None):
        self.calls.append(list(args))
        a = " ".join(args)
        if args[0] == "powershell":
            return 0, self.virt
        if a == "wsl --status":
            return (0, "默认版本: 2") if self.wsl_ok else (1, "未安装")
        if a == "wsl -l -q":
            return 0, "\n".join(self.distros)
        if a.startswith("wsl --install -d"):
            self.distros.append(args[3])
            return 0, ""
        if a == "wsl --shutdown":
            self.kernel = "6.18.58.1-microsoft-standard-WSL2-redroid+"
            return 0, ""
        if args[0] == "wsl":
            inner = args[args.index("-e") + 1:]
            j = " ".join(inner)
            if inner == ["true"]:
                return 0, ""
            if inner[:2] == ["uname", "-r"]:
                return 0, self.kernel + "\n"
            if "DOCKER_OK" in j and "apt-get" in j:
                self.docker = True
                return 0, "DOCKER_OK"
            if "DOCKER_OK" in j:
                return 0, "DOCKER_OK" if self.docker else ""
            if inner[:3] == ["docker", "image", "inspect"]:
                return (0, "IMAGE_OK") if self.image else (1, "No such image")
            if inner[:2] == ["docker", "pull"]:
                self.image = True
                return 0, ""
            if inner[:2] == ["docker", "ps"]:
                return 0, "\n".join(f"redroid-{i + 1}" for i in range(self.running))
            if inner[0] == "bash" and inner[1].endswith("start_instances.sh"):
                self.running = int(inner[2])
                return 0, ""
        return 1, "unexpected: " + a

    def run_admin(self, exe, params, timeout=1800):
        self.calls.append([exe, params, "admin"])
        self.wsl_ok = True
        return 0, ""


class TestEnvSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("APPDATA", "LOCALAPPDATA", "SCRCPY_DIR")}
        os.environ["APPDATA"] = os.path.join(self.tmp, "appdata")
        os.environ["LOCALAPPDATA"] = os.path.join(self.tmp, "local")
        os.environ.pop("SCRCPY_DIR", None)
        root = os.path.join(self.tmp, "install")
        os.makedirs(os.path.join(root, "kernel"))
        with open(os.path.join(root, "kernel", "bzImage-redroid"), "wb") as f:
            f.write(b"KERNEL")
        self.root = root
        import envsetup as E
        self.E = E

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def make(self, fake, asks=None):
        home = os.path.join(self.tmp, "home")
        os.makedirs(home, exist_ok=True)
        log = []
        env = self.E.EnvSetup(runner=fake, log=log.append, ask=lambda q: (asks.append(q) if asks is not None else None) or True,
                              install_root=self.root, home=home, kernel_dir=os.path.join(self.tmp, "wsl-kernel"),
                              is_windows=True)
        return env, home, log

    def test_wslconfig_merge(self):
        up = self.E.EnvSetup.update_wslconfig
        k = r"C:\wsl-kernel\bzImage-redroid"
        new = up("[wsl2]\nmemory=6GB\nkernel=C:\\old\n[experimental]\nx=1\n", k)
        self.assertIn("memory=6GB", new)
        self.assertIn("kernel=C:\\\\wsl-kernel\\\\bzImage-redroid", new)
        self.assertNotIn("old", new)
        self.assertIn("[experimental]\nx=1", new)
        self.assertEqual(new.count("kernel="), 1)
        fresh = up("", k)
        self.assertIn("[wsl2]", fresh)
        self.assertIn("memory=9GB", fresh)
        other = up("[boot]\nsystemd=true\n", k)
        self.assertIn("[boot]\nsystemd=true", other)
        self.assertIn("[wsl2]\nkernel=", other)

    def test_full_flow_needs_reboot_then_finishes(self):
        fake = FakeWin()
        env, home, log = self.make(fake)
        # 第一次：装好 WSL 后 wsl --status 仍然失败（没重启）
        fake.run_admin = lambda exe, params, timeout=1800: (fake.calls.append(["admin", params]), (0, ""))[1]
        self.assertFalse(env.run_all())
        self.assertEqual(env.by_key["wsl"].state, self.E.REBOOT)
        self.assertIn(["admin", "--install --no-distribution"], fake.calls)
        self.assertTrue(self.E.load_config().get("wsl_install_requested"))
        # 重启后：WSL 好了，往下走完所有步骤
        fake.wsl_ok = True
        env2, _, _ = self.make(fake)
        with open(os.path.join(home, ".wslconfig"), "w") as f:
            f.write("[wsl2]\nmemory=6GB\n")
        ok = env2.run_all()
        states = {s.key: s.state for s in env2.steps}
        self.assertTrue(ok, states)
        self.assertEqual(self.E.load_config()["wsl_distro"], "Ubuntu-24.04")
        self.assertEqual(self.E.load_config()["wsl_user"], "root")
        with open(os.path.join(home, ".wslconfig")) as f:
            cfg = f.read()
        self.assertIn("memory=6GB", cfg)
        self.assertIn("bzImage-redroid", cfg)
        self.assertTrue([n for n in os.listdir(home) if n.startswith(".wslconfig.bak-")])
        with open(os.path.join(self.tmp, "wsl-kernel", "bzImage-redroid"), "rb") as f:
            self.assertEqual(f.read(), b"KERNEL")
        self.assertEqual(fake.running, 3)
        self.assertTrue(self.E.setup_done())
        # scrcpy 下载不了（假环境没有网络）不影响完成
        self.assertNotEqual(states["scrcpy"], self.E.OK)

    def test_virtualization_off_stops(self):
        fake = FakeWin()
        fake.virt = "H=False\nV=False"
        env, _, _ = self.make(fake)
        self.assertFalse(env.run_all())
        self.assertEqual(env.by_key["virt"].state, self.E.USER)
        self.assertIn("BIOS", env.by_key["virt"].detail)
        self.assertFalse(any(c[0] == "wsl" for c in fake.calls))

    def test_decline_kernel(self):
        fake = FakeWin()
        fake.wsl_ok = True
        fake.distros = ["Ubuntu"]
        env, _, _ = self.make(fake)
        env.ask = lambda q: "内核" not in q
        self.assertFalse(env.run_all())
        self.assertEqual(env.by_key["kernel"].state, self.E.USER)
        self.assertEqual(self.E.load_config()["wsl_distro"], "Ubuntu")
        self.assertNotIn(["wsl", "--shutdown"], fake.calls)

    def test_scrcpy_download_verified(self):
        import hashlib
        import io
        import json as J
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("scrcpy-win64-v9.9/scrcpy-server", b"jar")
            z.writestr("scrcpy-win64-v9.9/adb.exe", b"exe")
        data = buf.getvalue()
        base = "https://github.com/Genymobile/scrcpy/releases/download/v9.9/"
        rel = {"assets": [{"name": "scrcpy-win64-v9.9.zip", "browser_download_url": base + "scrcpy-win64-v9.9.zip"},
                          {"name": "SHA256SUMS.txt", "browser_download_url": base + "SHA256SUMS.txt"}]}
        good = hashlib.sha256(data).hexdigest()

        def fetch_with(sumline):
            def fetch(url):
                if url == self.E.SCRCPY_API:
                    return J.dumps(rel).encode()
                if url.endswith(".zip"):
                    return data
                return sumline.encode()
            return fetch
        env, _, _ = self.make(FakeWin())
        s = env.setup_scrcpy(fetch_with("0" * 64 + "  scrcpy-win64-v9.9.zip\n"))
        self.assertEqual(s.state, self.E.FAIL)
        s = env.setup_scrcpy(fetch_with(good + "  scrcpy-win64-v9.9.zip\n"))
        self.assertEqual(s.state, self.E.OK, s.detail)
        self.assertTrue(os.path.exists(os.path.join(s.detail, "scrcpy-server")))
        self.assertEqual(self.E.load_config()["scrcpy_dir"], s.detail)
        # 下载地址不是官方发布页时停下
        rel["assets"][0]["browser_download_url"] = "https://example.invalid/x.zip"
        s = env.setup_scrcpy(fetch_with(good + "  scrcpy-win64-v9.9.zip\n"))
        self.assertEqual(s.state, self.E.FAIL)


if __name__ == "__main__":
    unittest.main()
