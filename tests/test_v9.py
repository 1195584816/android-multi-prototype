"""第 9 版的测试：浏览器崩溃不再算“完成”、打开网址后确认在前台、WSL 提示过滤、
Houdini 镜像的启动参数、按设置文件带上镜像、看护按时钟采样、amctl config。

在 Windows 上也能跑：python -m unittest discover -s tests -p "test_*.py"（要 bash 的几项会自动跳过）
"""
import importlib.util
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
BR.DEFAULT_VERIFY = 1.5
BR.RECHECK_DELAY = 0.3   # 第 10 版：测试里复查只等 0.3 秒
from test_v7 import FakeAdbCase, SER  # noqa: E402

CHROME = "com.android.chrome"
NEED_BASH = unittest.skipIf(sys.platform == "win32" or not shutil.which("bash"), "要在 Linux/WSL 的 bash 里跑")


def load_example():
    spec = importlib.util.spec_from_file_location(
        "example_browser", os.path.join(ROOT, "automation", "scripts", "example_browser.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestParseState(unittest.TestCase):
    def test_parse(self):
        out = ("4321\n---\n  topResumedActivity=ActivityRecord{1a u0 com.android.chrome/org.chromium.chrome."
               "browser.ChromeTabbedActivity t12}\n---\n  mCurrentFocus=Window{9 u0 com.android.chrome/x}\n")
        st = BR.parse_state(out, CHROME)
        self.assertEqual((st["alive"], st["top"], st["crash"]), (True, CHROME, ""))
        self.assertIsNone(BR.explain_state(st, CHROME))

    def test_crash_and_gone(self):
        st = BR.parse_state("\n---\n  topResumedActivity=ActivityRecord{1 u0 com.androidmulti.browser/.Main t3}\n"
                            "---\n  mCurrentFocus=Window{2 u0 com.androidmulti.browser/x}", CHROME)
        self.assertFalse(st["alive"])
        self.assertIn("进程退出", BR.explain_state(st, CHROME))
        st = BR.parse_state("1\n---\n x\n---\n  mCurrentFocus=Window{3 u0 Application Error: com.android.chrome}",
                            CHROME)
        self.assertEqual(st["crash"], "崩溃")
        st = BR.parse_state("1\n---\n x\n---\n  mCurrentFocus=Window{3 u0 Application Not Responding: x}", CHROME)
        self.assertEqual(st["crash"], "无响应")
        st = BR.parse_state("1\n---\n  mResumedActivity: ActivityRecord{1 u0 com.example/.A t1}\n---\n", CHROME)
        self.assertIn("前台不是", BR.explain_state(st, CHROME))


class TestOpenVerify(FakeAdbCase):
    def tearDown(self):
        for k in ("FAKE_CRASH_PKGS", "FAKE_DIALOG", "FAKE_BROWSERS"):
            os.environ.pop(k, None)
        super().tearDown()

    def test_open_ok_confirms_foreground(self):
        BR.install_all(self.adb, SER[:2], BR.builtin_plan(), log=lambda t: None)
        logs = []
        res = BR.open_on_all(self.adb, SER[:2], "example.com", log=logs.append)
        self.assertTrue(all(e is None for _, e in res.values()), res)
        self.assertTrue(all("已确认稳定运行" in t for t in logs if t.startswith("[")))

    def test_chrome_crash_reported(self):
        """第 8 版报告 6.1：Chrome 159 打开后崩溃，以前仍显示“已打开”。"""
        os.environ["FAKE_BROWSERS"] = CHROME
        os.environ["FAKE_CRASH_PKGS"] = CHROME
        t0 = time.monotonic()
        res = BR.open_on_all(self.adb, SER, "example.com", wanted=CHROME, log=lambda t: None)
        self.assertTrue(all(e and "进程退出" in e for _, e in res.values()), res)
        self.assertTrue(all("兼容" in e for _, e in res.values()))
        self.assertLess(time.monotonic() - t0, 10)

    def test_crash_dialog(self):
        os.environ["FAKE_BROWSERS"] = CHROME
        os.environ["FAKE_DIALOG"] = "Application Error: com.android.chrome"
        res = BR.open_on_all(self.adb, SER[:1], "example.com", wanted=CHROME, log=lambda t: None)
        self.assertIn("崩溃了", res[SER[0]][1])


class FakeSel:
    def __init__(self, d, sel):
        self.d, self.sel = d, sel

    @property
    def exists(self):
        return self.sel.get("description") == "页面状态" and self.d.builtin_done

    def get_text(self):
        return "完成"


class FakeD:
    """example_browser.py 用到的 uiautomator2 方法：shell 走假 adb，界面元素按需要假装。"""

    def __init__(self, adb, serial, builtin_done=True):
        self.adb, self.serial, self.builtin_done = adb, serial, builtin_done
        self.swipes = 0

    def shell(self, cmd):
        if isinstance(cmd, list):
            cmd = " ".join(cmd)
        if cmd.startswith("logcat"):
            return "12-20 00:00:00.000 F/chromium: fake crash log\n"
        return subprocess.run([self.adb.exe, "-s", self.serial, "shell", cmd], capture_output=True,
                              text=True).stdout

    def push(self, src, dst):
        pass

    def window_size(self):
        return (720, 1280)

    def swipe(self, *a):
        self.swipes += 1

    def dump_hierarchy(self):          # 第 10 版：示例脚本每轮只读一次整屏界面
        done = '<node text="完成" content-desc="页面状态" bounds="[0,0][10,10]"/>' if self.builtin_done else ""
        return f'<?xml version="1.0"?><hierarchy>{done}</hierarchy>'

    def __call__(self, **sel):
        return FakeSel(self, sel)


class TestExampleBrowserCrash(FakeAdbCase):
    def tearDown(self):
        for k in ("FAKE_CRASH_PKGS", "FAKE_BROWSERS"):
            os.environ.pop(k, None)
        super().tearDown()

    def run_example(self, params, crash=False):
        import runner as R
        if crash:
            os.environ["FAKE_CRASH_PKGS"] = CHROME
        os.environ["FAKE_BROWSERS"] = CHROME
        ev = tempfile.mkdtemp()
        script = os.path.join(ROOT, "automation", "scripts", "example_browser.py")
        r = R.ScriptRunner(script, SER[:2], connect=lambda s: FakeD(self.adb, s), stagger=0, params=params,
                           evidence_dir=ev)
        r.start().wait(60)
        return r, ev

    def test_chrome_crash_is_failure(self):
        import runner as R
        t0 = time.monotonic()
        r, ev = self.run_example({"url": "example.com", "browser": "chrome", "scrolls": "1", "wait": "10"},
                                 crash=True)
        for s in SER[:2]:
            self.assertEqual(r.runs[s].status, R.FAILED, r.runs[s].error)
            self.assertIn("进程退出", r.runs[s].error)
            self.assertEqual(r.runs[s].rounds_done, 0)
        self.assertLess(time.monotonic() - t0, 9)       # 不会再先等 8 秒
        folder = os.path.join(ev, os.listdir(ev)[0])        # 留了现场
        sub = os.path.join(folder, os.listdir(folder)[0])
        self.assertIn("logcat.txt", os.listdir(sub))
        self.assertIn("进程退出", open(os.path.join(sub, "error.txt"), encoding="utf-8").read())

    def test_builtin_ok(self):
        import runner as R
        BR.install_all(self.adb, SER[:2], BR.builtin_plan(), log=lambda t: None)
        r, ev = self.run_example({"url": "example.com", "browser": "builtin", "scrolls": "1", "wait": "10"})
        for s in SER[:2]:
            self.assertEqual(r.runs[s].status, R.DONE, r.runs[s].error)
        self.assertEqual(os.listdir(ev), [])

    def test_check_browser_tolerates_brief_switch(self):
        m = load_example()
        os.environ["FAKE_BROWSERS"] = CHROME
        BR.open_url(self.adb, SER[0], "example.com", CHROME)
        d = FakeD(self.adb, SER[0])
        state = {}
        self.assertEqual(m.check_browser(d, CHROME, state)["top"], CHROME)
        self.assertTrue(state["seen_alive"])


class TestWslNotice(unittest.TestCase):
    def test_strip(self):
        import instances as I
        t = "wsl: 检测到 localhost 代理配置，但未镜像到 WSL。NAT 模式下的 WSL 不支持 localhost 代理。\n6.18-redroid+\n"
        self.assertEqual(I.strip_wsl_notices(t), "6.18-redroid+\n")
        self.assertEqual(I._decode(t.encode("utf-8")), "6.18-redroid+\n")
        self.assertEqual(I._decode(t.encode("utf-16-le")), "6.18-redroid+\n")
        self.assertIn("没有安装", I.strip_wsl_notices("wsl: 没有安装发行版\n"))   # 真正的错误保留


class TestInstanceEnv(unittest.TestCase):
    def setUp(self):
        self.old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = tempfile.mkdtemp()

    def tearDown(self):
        if self.old is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self.old

    def test_env_from_config_and_amctl(self):
        import amctl
        import devices as D
        self.assertEqual(D.instance_env(), {})
        self.assertEqual(amctl.main(["config", "image", "my/houdini:12"]), 0)
        self.assertEqual(amctl.main(["config", "arm_bridge", "houdini"]), 0)
        self.assertEqual(amctl.main(["config", "arm_bridge", "magic"]), 2)
        self.assertEqual(amctl.main(["config", "image", "bad;rm -rf"]), 2)
        self.assertEqual(D.instance_env(), {"IMAGE": "my/houdini:12", "ARM_BRIDGE": "houdini"})
        from instances import InstanceManager
        from test_v4 import FakeExec
        ex = FakeExec()
        InstanceManager(exec_fn=ex, use_wsl=False).start(3)
        cmd = next(c for c in ex.calls if "start_instances.sh" in " ".join(c))
        self.assertEqual(cmd[:3], ["env", "IMAGE=my/houdini:12", "ARM_BRIDGE=houdini"])
        self.assertEqual(amctl.main(["config", "arm_bridge", "-"]), 0)
        self.assertEqual(D.instance_env(), {"IMAGE": "my/houdini:12"})


FAKE_DOCKER_RUN = r'''#!/bin/bash
S="${FAKE_STATE:?}"
case "$1" in
  image) exit 0;;
  ps) exit 0;;
  inspect) echo "${FAKE_OLD_IMAGE:-}";;
  run) shift; printf '%s\n' "$@" >> "$S/run-args"; echo cid;;
  start) echo "$2" >> "$S/started";;
  exec)
    case "$*" in
      *sys.boot_completed*) echo 1;;
      *libhoudini.so*) exit "${FAKE_NO_HOUDINI:-0}";;
    esac;;
  stats) echo stats;;
  pull) echo "$2" >> "$S/pulled";;
esac
'''


@NEED_BASH
class TestStartInstancesHoudini(unittest.TestCase):
    def run_script(self, env_extra, n="1"):
        tmp = tempfile.mkdtemp()
        wsl = os.path.join(tmp, "wsl")
        shutil.copytree(os.path.join(ROOT, "wsl"), wsl)
        with open(os.path.join(wsl, "check_kernel.sh"), "w") as f:
            f.write("exit 0\n")
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "docker"), "w") as f:
            f.write(FAKE_DOCKER_RUN)
        os.chmod(os.path.join(bindir, "docker"), 0o755)
        state = os.path.join(tmp, "state")
        os.makedirs(state)
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], FAKE_STATE=state, **env_extra)
        r = subprocess.run(["bash", os.path.join(wsl, "start_instances.sh"), n], env=env, capture_output=True,
                           text=True, timeout=60)
        args = open(os.path.join(state, "run-args")).read().split("\n") if os.path.exists(
            os.path.join(state, "run-args")) else []
        return r, args

    def test_houdini_props(self):
        r, args = self.run_script({"ARM_BRIDGE": "houdini", "IMAGE": "my/houdini:12"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for p in ("persist.sys.nativebridge=1", "ro.dalvik.vm.native.bridge=libhoudini.so",
                  "ro.enable.native.bridge.exec=1", "ro.product.cpu.abilist32=x86,armeabi-v7a,armeabi",
                  "ro.input.resampling=0"):
            self.assertIn(p, args)
        self.assertIn("redroid-houdini-data-1:/data", args)
        self.assertIn("my/houdini:12", args)

    def test_houdini_needs_image(self):
        r, args = self.run_script({"ARM_BRIDGE": "houdini"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("自己准备", r.stdout)
        self.assertEqual(args, [])

    def test_warn_when_no_houdini_inside(self):
        r, _ = self.run_script({"ARM_BRIDGE": "houdini", "IMAGE": "my/x:1", "FAKE_NO_HOUDINI": "1"})
        self.assertIn("找不到 /system/lib/libhoudini.so", r.stdout)

    def test_default_unchanged(self):
        r, args = self.run_script({})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("persist.sys.nativebridge=1", args)
        self.assertIn("redroid-data-1:/data", args)


@NEED_BASH
class TestWatchdogClock(unittest.TestCase):
    def test_metrics_every_interval_seconds(self):
        tmp = tempfile.mkdtemp()
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        shutil.copy(os.path.join(HERE, "fake_docker.sh"), os.path.join(bindir, "docker"))
        os.chmod(os.path.join(bindir, "docker"), 0o755)
        state = os.path.join(tmp, "state")
        os.makedirs(state)
        logs = os.path.join(tmp, "logs")
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"], FAKE_DOCKER_STATE=state,
                   INTERVAL="1", MAX_ROUNDS="7", GFX_EVERY="0", METRICS_INTERVAL="2", LOG_DIR=logs)
        env.pop("METRICS_EVERY", None)
        t0 = time.monotonic()
        subprocess.run(["bash", os.path.join(ROOT, "wsl", "watchdog.sh")], env=env, capture_output=True, timeout=60)
        took = time.monotonic() - t0
        with open(os.path.join(logs, "metrics-redroid-1.csv"), encoding="utf-8") as f:
            rows = f.read().splitlines()[1:]
        self.assertLess(took, 9)                           # 7 轮、每轮 1 秒，扣掉了检查用的时间
        self.assertTrue(3 <= len(rows) <= 5, rows)         # 约每 2 秒一行
        import datetime
        ts = [datetime.datetime.strptime(r.split(",")[0], "%Y-%m-%d_%H:%M:%S") for r in rows]
        gaps = [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
        self.assertTrue(all(1 <= g <= 3 for g in gaps), gaps)


class TestInstallerScript(unittest.TestCase):
    def test_old_dir_check_present(self):
        with open(os.path.join(ROOT, "packaging", "installer.nsi"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn("MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckOldInstall", s)
        self.assertIn("不要运行旧目录里的 uninstall.exe", s)


if __name__ == "__main__":
    unittest.main()
