"""第 8 版的测试：浏览器按包名检测（系统默认浏览器挡不住）、脚本失败现场留档、
看护脚本的崩溃前指标、诊断包。

在 Windows 上也能跑：python -m unittest discover -s tests -p "test_*.py"（看护脚本那项需要 bash，会自动跳过）
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="am-test-")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for sub in ("sync", "automation", "manager", "tools"):
    sys.path.insert(0, os.path.join(ROOT, sub))
sys.path.insert(0, HERE)

import browser as BR  # noqa: E402
BR.DEFAULT_VERIFY = 1.0   # 第 9 版：测试里打开后只盯 1 秒
BR.RECHECK_DELAY = 0.2
from test_v7 import FakeAdbCase, SER  # noqa: E402

SHELL = "org.chromium.webview_shell"


class TestBrowserDetection(FakeAdbCase):
    """第 7 版报告 6.1：redroid 镜像把 WebView 测试工具设成默认浏览器，不带包名的查询只返回它。"""

    def setUp(self):
        super().setUp()
        os.environ["FAKE_DEFAULT_BROWSER"] = SHELL

    def tearDown(self):
        os.environ.pop("FAKE_DEFAULT_BROWSER", None)
        os.environ.pop("FAKE_BROWSERS", None)
        super().tearDown()

    def test_builtin_found_despite_default(self):
        self.assertEqual(BR.installed_browsers(self.adb, SER[0]), [SHELL])
        BR.install_all(self.adb, SER, BR.builtin_plan(), log=lambda t: None)
        self.assertEqual(BR.installed_browsers(self.adb, SER[0]), [BR.BUILTIN_PKG, SHELL])
        res = BR.open_on_all(self.adb, SER, "example.com", log=lambda t: None)
        self.assertTrue(all(p == BR.BUILTIN_PKG and e is None for p, e in res.values()), res)
        res = BR.open_on_all(self.adb, SER, "example.com", wanted=BR.BUILTIN_PKG, log=lambda t: None)
        self.assertTrue(all(p == BR.BUILTIN_PKG and e is None for p, e in res.values()), res)

    def test_order_and_names(self):
        os.environ["FAKE_BROWSERS"] = "com.example.other,com.android.chrome"
        BR.install_all(self.adb, SER[:1], BR.builtin_plan(), log=lambda t: None)
        got = BR.installed_browsers(self.adb, SER[0])
        self.assertEqual(got, ["com.android.chrome", "com.example.other", BR.BUILTIN_PKG, SHELL])
        self.assertIn("WebView 测试工具", BR.display_name(SHELL))
        # 用户指定一个不在列表里的包名，也按包名单独查
        self.assertIn("com.example.other", BR.browser_query_script(["com.example.other"]))
        self.assertNotIn("bad;rm", BR.browser_query_script(["bad;rm"]))

    def test_parse_output(self):
        out = "BROWSER com.androidmulti.browser\nIMPLICIT\npriority=0\n  org.chromium.webview_shell/.Main\n" \
              "  org.chromium.webview_shell/.Main\njunk line\n"
        self.assertEqual(BR.parse_browser_output(out), [BR.BUILTIN_PKG, SHELL])
        self.assertEqual(BR.parse_browser_output(""), [])

    def test_example_script_uses_same_detection(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "example_browser", os.path.join(ROOT, "automation", "scripts", "example_browser.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        adb = self.adb

        class D:
            def shell(self, cmd):
                return subprocess.run([adb.exe, "-s", SER[0], "shell", cmd], capture_output=True,
                                      text=True).stdout
        BR.install_all(adb, SER[:1], BR.builtin_plan(), log=lambda t: None)
        self.assertEqual(m.installed(D()), [BR.BUILTIN_PKG, SHELL])
        logs = []

        class Ctx:
            def log(self, t):
                logs.append(t)
        self.assertEqual(m.choose(D(), Ctx(), "auto", True), BR.BUILTIN_PKG)
        self.assertEqual(m.choose(D(), Ctx(), BR.BUILTIN_PKG, True), BR.BUILTIN_PKG)
        self.assertFalse(any("安装内置浏览器" in t for t in logs))     # 装过了就不再重装


class EvidenceDevice:
    def __init__(self):
        self.shell_calls = []

    def screenshot(self, path):
        with open(path, "wb") as f:
            f.write(b"\x89PNG fake")

    def dump_hierarchy(self):
        return "<hierarchy><node text='弹窗'/></hierarchy>"

    def shell(self, cmd):
        self.shell_calls.append(cmd)
        return "12-19 01:02:03.000 E/Test: something broke"


class TestEvidence(unittest.TestCase):
    def run_script(self, fn, evidence):
        import runner as R
        dev = EvidenceDevice()
        r = R.ScriptRunner(fn, ["127.0.0.1:5556", "127.0.0.1:5557"], connect=lambda s: dev, stagger=0,
                           evidence_dir=evidence, params={"x": "1"})
        logs = []
        r.on_log = lambda s, t: logs.append((s, t))
        r.start().wait(20)
        return r, logs

    def test_error_and_needs_user_saved(self):
        import runner as R
        tmp = tempfile.mkdtemp()

        def script(d, ctx):
            if ctx.index == 0:
                raise RuntimeError("找不到按钮")
            raise R.NeedsUser("要你同意协议")
        r, logs = self.run_script(script, tmp)
        self.assertEqual(r.runs["127.0.0.1:5556"].status, R.FAILED)
        self.assertEqual(r.runs["127.0.0.1:5557"].status, R.NEEDS_USER)
        run = os.path.join(tmp, os.listdir(tmp)[0])
        for dev, reason in (("127_0_0_1_5556", "找不到按钮"), ("127_0_0_1_5557", "要你同意协议")):
            names = sorted(os.listdir(os.path.join(run, dev)))
            self.assertEqual(names, ["error.txt", "logcat.txt", "screen.png", "ui.xml"])
            with open(os.path.join(run, dev, "error.txt"), encoding="utf-8") as f:
                self.assertIn(reason, f.read())
        with open(os.path.join(run, "127_0_0_1_5556", "error.txt"), encoding="utf-8") as f:
            self.assertIn("Traceback", f.read())
        self.assertTrue(any("现场已保存" in t for _, t in logs))

    def test_success_saves_nothing_and_can_disable(self):
        tmp = tempfile.mkdtemp()
        self.run_script(lambda d, ctx: None, tmp)
        self.assertEqual(os.listdir(tmp), [])

        def bad(d, ctx):
            raise RuntimeError("x")
        r, logs = self.run_script(bad, False)
        self.assertFalse(any("现场已保存" in t for _, t in logs))


@unittest.skipIf(sys.platform == "win32" or not shutil.which("bash"), "看护脚本要在 Linux/WSL 的 bash 里跑")
class TestWatchdogMetrics(unittest.TestCase):
    def test_metrics_and_summary(self):
        tmp = tempfile.mkdtemp()
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        shutil.copy(os.path.join(HERE, "fake_docker.sh"), os.path.join(bindir, "docker"))
        os.chmod(os.path.join(bindir, "docker"), 0o755)
        state = os.path.join(tmp, "state")
        os.makedirs(state)
        logs = os.path.join(tmp, "logs")
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], FAKE_DOCKER_STATE=state,
                   INTERVAL="0", MAX_ROUNDS="9", METRICS_EVERY="1", LOG_DIR=logs)
        r = subprocess.run(["bash", os.path.join(ROOT, "wsl", "watchdog.sh")], env=env, capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(state, "restarts")) as f:
            self.assertEqual(f.read().split(), ["redroid-2"])        # 只重启出问题的那台
        crash = [d for d in os.listdir(logs) if d.startswith("redroid-2-")]
        self.assertEqual(len(crash), 1)
        cdir = os.path.join(logs, crash[0])
        for n in ("metrics-before.csv", "metrics-summary.txt", "surfaceflinger.txt", "meminfo.txt",
                  "host-meminfo.txt", "graphics-errors.txt"):
            self.assertTrue(os.path.exists(os.path.join(cdir, n)), n)
        with open(os.path.join(cdir, "metrics-summary.txt"), encoding="utf-8") as f:
            self.assertIn("图形服务自己的问题", f.read())
        with open(os.path.join(logs, "metrics-redroid-1.csv"), encoding="utf-8") as f:
            rows = f.read().splitlines()
        self.assertEqual(len(rows), 10)                          # 表头 + 9 轮
        self.assertEqual(rows[1].split(",")[2:], ["500", "100", "40", "222", "30"])


class TestDiag(FakeAdbCase):
    def test_build_zip_scrubbed(self):
        import diag
        tmp = tempfile.mkdtemp()
        ev = os.path.join(tmp, "runs")
        os.makedirs(os.path.join(ev, "20261219-010101-example", "127_0_0_1_5556"))
        with open(os.path.join(ev, "20261219-010101-example", "127_0_0_1_5556", "error.txt"), "w",
                  encoding="utf-8") as f:
            f.write("路径 C:\\Users\\testuser\\AppData\\Local\\x 用户 testuser 出错")
        with open(os.path.join(ev, "20261219-010101-example", "127_0_0_1_5556", "screen.png"), "wb") as f:
            f.write(b"png")
        out = os.path.join(tmp, "diag.zip")
        path = diag.build(out, env=None, adb=self.adb, wsl_run=lambda s: (0, b"TARDATA"), evidence_root=ev,
                          user="testuser", home="C:\\Users\\testuser", log=lambda t: None)
        self.assertEqual(path, out)
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            self.assertIn("summary.txt", names)
            self.assertIn("devices.txt", names)
            self.assertIn("watchdog-logs.tar.gz", names)
            self.assertIn("runs/20261219-010101-example/127_0_0_1_5556/screen.png", names)
            err = z.read("runs/20261219-010101-example/127_0_0_1_5556/error.txt").decode("utf-8")
            self.assertNotIn("testuser", err)
            self.assertIn("<user-home>", err)
            self.assertIn("<user>", err)
            self.assertIn("127.0.0.1:5556", z.read("devices.txt").decode("utf-8"))
            from version import VERSION; self.assertIn(VERSION, z.read("summary.txt").decode("utf-8"))

    def test_wsl_failure_noted(self):
        import diag
        out = os.path.join(tempfile.mkdtemp(), "d.zip")
        diag.build(out, adb=None, wsl_run=lambda s: (3, b""), evidence_root=tempfile.mkdtemp(), log=lambda t: None)
        with zipfile.ZipFile(out) as z:
            self.assertIn("没有看护日志", z.read("summary.txt").decode("utf-8"))


class TestAmctlVersion(unittest.TestCase):
    def test_version(self):
        import amctl
        from version import VERSION
        self.assertRegex(VERSION, r"^0\.\d+\.\d+$")
        self.assertEqual(amctl.main(["version"]), 0)


if __name__ == "__main__":
    unittest.main()
