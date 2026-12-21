"""第 7 版的测试：浏览器（安装包解析、安装顺序、多台同时打开）、测偏差工具的“到底”判断、
amctl 的脚本路径、内核按校验值比较、msync 退出前等记录写完。

在 Windows 上也能跑：python -m unittest discover -s tests -p "test_*.py"
"""
import os
import subprocess
import sys
import tempfile
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="am-test-")  # 第 8 版：失败留档写到临时目录
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for sub in ("sync", "automation", "manager", "tools"):
    sys.path.insert(0, os.path.join(ROOT, sub))
sys.path.insert(0, HERE)

import browser as BR  # noqa: E402
BR.DEFAULT_VERIFY = 1.0   # 第 9 版：测试里打开后只盯 1 秒
BR.RECHECK_DELAY = 0.2

FX = os.path.join(HERE, "fixtures")
SER = ["127.0.0.1:5556", "127.0.0.1:5557", "127.0.0.1:5558"]


class TestUrl(unittest.TestCase):
    def test_normalize(self):
        n = BR.normalize_url
        self.assertEqual(n("example.com"), "https://example.com")
        self.assertEqual(n(" http://a.b/x?y=1 "), "http://a.b/x?y=1")
        self.assertEqual(n("localhost:8080/x"), "https://localhost:8080/x")
        for bad in ("", "ftp://x.y", "javascript:alert(1)", "file:///sdcard/a", "hello world", "intent://x"):
            with self.assertRaises(ValueError, msg=bad):
                n(bad)

    def test_open_cmd_quotes(self):
        cmd = BR.open_url_cmd("https://a.b/x?y=1&z='2'", "com.android.chrome")
        self.assertIn("-p com.android.chrome", cmd)
        self.assertIn("com.android.browser.application_id", cmd)
        self.assertIn("'https://a.b/x?y=1&z='\"'\"'2'\"'\"''", cmd)   # shlex 引号，网址里的 & 不会被 shell 执行
        self.assertNotIn("application_id", BR.open_url_cmd("example.com", BR.BUILTIN_PKG))


class TestApkInfo(unittest.TestCase):
    def test_builtin_browser_apk(self):
        info = BR.apk_info(BR.BUILTIN_APK)
        self.assertEqual(info["package"], BR.BUILTIN_PKG)
        self.assertEqual(info["abis"], [])            # 纯 Java，任何 CPU 架构都能装
        self.assertGreaterEqual(info["version_code"], 7)

    def test_fixtures(self):
        lib = BR.apk_info(os.path.join(FX, "trichrome-lib.apk"))
        self.assertEqual(lib["static_library"], "com.google.android.trichromelibrary")
        base = BR.apk_info(os.path.join(FX, "chrome-base.apk"))
        self.assertEqual(base["package"], "com.android.chrome")
        self.assertEqual(base["uses_static_library"], ["com.google.android.trichromelibrary"])
        self.assertEqual(base["abis"], ["x86_64"])
        split = BR.apk_info(os.path.join(FX, "chrome-split-zh.apk"))
        self.assertEqual(split["split"], "config.zh")

    def test_not_apk(self):
        p = os.path.join(tempfile.mkdtemp(), "x.apk")
        with open(p, "wb") as f:
            f.write(b"not a zip")
        with self.assertRaises(Exception):
            BR.apk_info(p)


class TestPlan(unittest.TestCase):
    def test_library_first_and_splits_grouped(self):
        files = [os.path.join(FX, n) for n in ("chrome-split-zh.apk", "chrome-base.apk", "trichrome-lib.apk")]
        plan = BR.plan_install(files)
        self.assertEqual([g["package"] for g in plan],
                         ["com.google.android.trichromelibrary_123", "com.android.chrome"])
        chrome = plan[1]
        self.assertTrue(chrome["files"][0].endswith("chrome-base.apk"))     # 主包在前
        self.assertEqual(len(chrome["files"]), 2)
        self.assertNotIn("missing_library", chrome)

    def test_missing_library_warned(self):
        plan = BR.plan_install([os.path.join(FX, "chrome-base.apk")])
        self.assertEqual(plan[0]["missing_library"], "com.google.android.trichromelibrary")
        self.assertTrue(any("Trichrome" in line for line in BR.describe_plan(plan)))

    def test_bundle_zip_and_folder(self):
        import zipfile
        tmp = tempfile.mkdtemp()
        z = os.path.join(tmp, "chrome.apks")
        with zipfile.ZipFile(z, "w") as f:
            f.write(os.path.join(FX, "chrome-base.apk"), "splits/base.apk")
            f.write(os.path.join(FX, "chrome-split-zh.apk"), "splits/zh.apk")
            f.write(os.path.join(FX, "trichrome-lib.apk"), "lib.apk")
            f.writestr("toc.pb", b"x")
        plan = BR.plan_install([z])
        self.assertEqual(len(plan), 2)
        self.assertEqual(len(plan[1]["files"]), 2)
        with self.assertRaises(ValueError):
            BR.plan_install([os.path.join(FX, "chrome-split-zh.apk")])       # 只有分包
        with self.assertRaises(ValueError):
            BR.plan_install([os.path.join(tmp, "nope.apk")])
        with self.assertRaises(ValueError):
            BR.plan_install([os.path.join(FX, "README.txt")])

    def test_abi_problem(self):
        g = BR.plan_install([os.path.join(FX, "arm-only.apk")])[0]
        self.assertIn("arm64-v8a", BR.abi_problem(g, ["x86_64", "x86"]))
        self.assertIsNone(BR.abi_problem(g, ["x86_64", "arm64-v8a"]))
        self.assertIsNone(BR.abi_problem(BR.builtin_plan()[0], ["x86_64"]))


class FakeAdbCase(unittest.TestCase):
    def setUp(self):
        from test_v5 import make_fake_adb
        import devices as D
        self.dir = tempfile.mkdtemp()
        self._old = {k: os.environ.get(k) for k in ("FAKE_ADB_DIR", "FAKE_DEVICES", "FAKE_BROWSERS",
                                                    "FAKE_SCROLL_MAX", "FAKE_ABILIST")}
        os.environ["FAKE_ADB_DIR"] = self.dir
        os.environ["FAKE_DEVICES"] = ",".join(SER)
        for k in ("FAKE_BROWSERS", "FAKE_SCROLL_MAX", "FAKE_ABILIST"):
            os.environ.pop(k, None)
        self.adb = D.Adb(make_fake_adb(self.dir))

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def read(self, serial, kind):
        p = os.path.join(self.dir, f"{serial.replace(':', '_')}.{kind}")
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return f.read().split("\n")[:-1]


class TestBrowserOnDevices(FakeAdbCase):
    def test_no_browser_then_builtin(self):
        res = BR.open_on_all(self.adb, SER, "example.com", log=lambda t: None)
        self.assertTrue(all(pkg is None and "没有浏览器" in err for pkg, err in res.values()))
        out = BR.install_all(self.adb, SER, BR.builtin_plan(), log=lambda t: None)
        self.assertTrue(all(r == [(BR.BUILTIN_PKG, None)] for r in out.values()), out)
        res = BR.open_on_all(self.adb, SER, "example.com", log=lambda t: None)
        self.assertTrue(all(pkg == BR.BUILTIN_PKG and err is None for pkg, err in res.values()), res)
        times = [float(self.read(s, "am.txt")[0].split()[0]) for s in SER]
        self.assertLess(max(times) - min(times), 1.0)          # 几台几乎同时发出
        self.assertTrue(all(self.read(s, "am.txt")[0].endswith("https://example.com") for s in SER))

    def test_chrome_preferred_and_library_order(self):
        files = [os.path.join(FX, n) for n in ("chrome-base.apk", "chrome-split-zh.apk", "trichrome-lib.apk")]
        out = BR.install_all(self.adb, SER[:2], BR.plan_install(files), log=lambda t: None)
        for s in SER[:2]:
            self.assertTrue(all(why is None for _, why in out[s]), out[s])
            installs = self.read(s, "installs.txt")
            self.assertEqual(installs[0], "trichrome-lib.apk")
            self.assertEqual(installs[1], "chrome-base.apk chrome-split-zh.apk")
        BR.install_all(self.adb, SER[:2], BR.builtin_plan(), log=lambda t: None)
        survey = BR.survey(self.adb, SER)
        self.assertEqual(survey[SER[0]]["browsers"], ["com.android.chrome", BR.BUILTIN_PKG])
        self.assertIn("com.android.webview", survey[SER[0]]["webview"])
        res = BR.open_on_all(self.adb, SER, "https://a.b/", log=lambda t: None)
        self.assertEqual(res[SER[0]][0], "com.android.chrome")
        self.assertIsNone(res[SER[2]][0])                     # 第三台什么都没装：报原因，不影响前两台
        res = BR.open_on_all(self.adb, SER[:2], "a.b", wanted=BR.BUILTIN_PKG, log=lambda t: None)
        self.assertTrue(all(p == BR.BUILTIN_PKG for p, _ in res.values()))
        res = BR.open_on_all(self.adb, SER[:1], "a.b", wanted="org.mozilla.firefox", log=lambda t: None)
        self.assertIn("没装 Firefox", res[SER[0]][1])

    def test_install_errors_explained(self):
        out = BR.install_all(self.adb, SER[:1], BR.plan_install([os.path.join(FX, "chrome-base.apk")]),
                             log=lambda t: None)
        self.assertIn("Trichrome", out[SER[0]][0][1])
        out = BR.install_all(self.adb, SER[:1], BR.plan_install([os.path.join(FX, "arm-only.apk")]),
                             log=lambda t: None)
        self.assertIn("arm64-v8a", out[SER[0]][0][1])
        self.assertEqual(self.read(SER[0], "installs.txt"), [])   # 架构不对的根本没推送


class TestBenchListEnd(FakeAdbCase):
    def test_judge(self):
        from sync_bench import judge
        self.assertEqual(judge({"a": 0.0, "b": 0.0, "c": 1.0})[0], False)
        self.assertEqual(judge({"a": 128.0, "b": 128.0, "c": 128.0}), (True, ""))
        ok, note = judge({"a": 300.0, "b": 300.0, "c": 2.0})
        self.assertTrue(ok)
        self.assertIn("几乎没动", note)
        self.assertEqual(judge({"a": 47.0, "b": 79.0, "c": 79.0}), (True, ""))   # 第 5 版方式的真实偏差不算可疑
        self.assertEqual(judge({"a": None}), (True, ""))

    def test_short_list_stops_without_fake_zero(self):
        import csv
        import sync_bench
        os.environ["FAKE_SCROLL_MAX"] = "500"
        out = os.path.join(self.dir, "bench.csv")
        d = self.dir
        rc = sync_bench.main(["--scrcpy-dir", d, "--adb", self.adb.exe, "--server", os.path.join(d, "x"),
                              "--version", "5.1", "--takeover", "150,0", "--gestures", "wheel3", "--repeats", "4",
                              "--settle", "0.2", "--out", out])
        self.assertEqual(rc, 3)
        with open(out, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertTrue(rows)
        bad = [r for r in rows if r["有效"].startswith("否")]
        self.assertGreaterEqual(len(bad), 2)
        self.assertTrue(all(r["偏差px"] == "" for r in bad))            # 没动的不再记成 0
        self.assertTrue(all(r["组合"].endswith("预览关") and "150ms" in r["组合"] for r in rows))  # 第二种组合没跑


class TestAmctlPaths(unittest.TestCase):
    def test_resolve_script(self):
        import amctl
        want = os.path.join(ROOT, "automation", "scripts", "example_settings.py")
        self.assertEqual(os.path.normcase(amctl.resolve_script("automation\\scripts\\example_settings.py")),
                         os.path.normcase(want))
        top = os.path.basename(ROOT)
        self.assertTrue(os.path.exists(amctl.resolve_script(f"{top}/automation/scripts/example_browser.py")))
        self.assertEqual(amctl.resolve_script("nope.py"), "nope.py")


class TestKernelHash(unittest.TestCase):
    def setUp(self):
        from test_v6 import FakeWin
        import envsetup as E
        self.E = E
        self.tmp = tempfile.mkdtemp()
        self._env = os.environ.get("APPDATA")
        os.environ["APPDATA"] = os.path.join(self.tmp, "appdata")
        self.root = os.path.join(self.tmp, "install")
        os.makedirs(os.path.join(self.root, "kernel"))
        with open(os.path.join(self.root, "kernel", "bzImage-redroid"), "wb") as f:
            f.write(b"NEW KERNEL")
        self.kdir = os.path.join(self.tmp, "wsl-kernel")
        os.makedirs(self.kdir)
        with open(os.path.join(self.kdir, "bzImage-redroid"), "wb") as f:
            f.write(b"OLD KERNEL FROM V5")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        with open(os.path.join(self.home, ".wslconfig"), "w") as f:
            f.write("[wsl2]\nkernel=" + os.path.join(self.kdir, "bzImage-redroid").replace("\\", "\\\\") + "\n")
        self.fake = FakeWin()
        self.fake.wsl_ok = True
        self.fake.kernel = "6.18.58.1-microsoft-standard-WSL2-redroid+"

    def tearDown(self):
        if self._env is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._env

    def env(self, answer):
        asks = []
        e = self.E.EnvSetup(runner=self.fake, log=lambda t: None, ask=lambda q: asks.append(q) or answer,
                            install_root=self.root, home=self.home, kernel_dir=self.kdir, is_windows=True)
        return e, asks

    def test_old_redroid_kernel_detected_and_replaced(self):
        e, asks = self.env(True)
        e.check_kernel()
        s = e.by_key["kernel"]
        self.assertEqual(s.state, self.E.TODO)
        self.assertIn("不是同一份", s.detail)
        e.setup_kernel()
        self.assertEqual(s.state, self.E.OK, s.detail)
        self.assertIn("ANDROID_NET", asks[0])                  # 问的时候提醒可能是自己编的
        with open(os.path.join(self.kdir, "bzImage-redroid"), "rb") as f:
            self.assertEqual(f.read(), b"NEW KERNEL")
        self.assertTrue(any(n.startswith("bzImage-redroid.bak-") for n in os.listdir(self.kdir)))
        e.check_kernel()
        self.assertIn("同一份", s.detail)

    def test_keep_own_kernel(self):
        e, asks = self.env(False)
        e.check_kernel()
        e.setup_kernel()
        s = e.by_key["kernel"]
        self.assertEqual(s.state, self.E.OK)
        e2, asks2 = self.env(False)
        e2.check_kernel()
        self.assertEqual(e2.by_key["kernel"].state, self.E.OK)
        self.assertIn("保留", e2.by_key["kernel"].detail)
        with open(os.path.join(self.kdir, "bzImage-redroid"), "rb") as f:
            self.assertEqual(f.read(), b"OLD KERNEL FROM V5")


class TestMsyncCloseGrace(unittest.TestCase):
    def test_waits_for_trace(self):
        import devices as D
        tmp = tempfile.mkdtemp()
        done = os.path.join(tmp, "done")
        # 模拟 msync：连接断开后还要 0.5 秒才写完记录并退出
        code = f"import time; time.sleep(0.5); open({done!r}, 'w').write('ok')"

        class L:
            proc = subprocess.Popen([sys.executable, "-c", code])
            port = None
            stop = D.ServerLauncher.stop
        c = D.MsyncControl.__new__(D.MsyncControl)
        c.sock, c.trace, c.launcher = None, "/data/local/tmp/t.txt", L()
        t0 = time.monotonic()
        c.close()
        self.assertTrue(os.path.exists(done))
        self.assertLess(time.monotonic() - t0, 2.5)
        L.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
        c.trace = None
        t0 = time.monotonic()
        c.close()                                          # 不记录时照旧立刻结束
        self.assertLess(time.monotonic() - t0, 1.0)
        L.proc.wait(5)


class TestBrowserScript(unittest.TestCase):
    def test_imports_and_aliases(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "example_browser", os.path.join(ROOT, "automation", "scripts", "example_browser.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertEqual(m.ALIASES["builtin"], BR.BUILTIN_PKG)
        self.assertIn("接受并继续", m.CHROME_FRE_TEXTS)


if __name__ == "__main__":
    unittest.main()
