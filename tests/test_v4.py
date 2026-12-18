"""第 4 版新增部分的测试：设备过滤、实例管理命令、自动化脚本层。
运行：在项目根目录 python -m unittest discover -s tests
不需要真实设备：实例管理用假的命令执行函数，uiautomator2 用假的设备对象。"""
import os
import sys
import tempfile
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="am-test-")  # 第 8 版：失败留档写到临时目录
import textwrap
import threading
import time
import unittest

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("sync", "automation", "manager"):
    sys.path.insert(0, os.path.join(PROJ, sub))

from devices import pick_default_serials  # noqa: E402
import instances as I  # noqa: E402
import runner as R  # noqa: E402


class PickSerialsTest(unittest.TestCase):
    def test_drops_emulator_duplicates(self):
        found = ["127.0.0.1:5556", "127.0.0.1:5557", "127.0.0.1:5558", "emulator-5556"]
        self.assertEqual(pick_default_serials(found), found[:3])

    def test_keeps_emulators_when_asked_or_alone(self):
        self.assertEqual(pick_default_serials(["emulator-5554"]), ["emulator-5554"])
        self.assertEqual(pick_default_serials(["127.0.0.1:5556", "emulator-5556"], True),
                         ["127.0.0.1:5556", "emulator-5556"])


PS_OUT = ("redroid-2\trunning\t0.0.0.0:5557->5555/tcp, [::]:5557->5555/tcp\n"
          "redroid-1\trunning\t0.0.0.0:5556->5555/tcp\n"
          "redroid-3\texited\t\n"
          "some-other\trunning\t0.0.0.0:80->80/tcp\n")


class FakeExec:
    def __init__(self, boot=None, fail=None):
        self.calls = []
        self.boot = boot or {}
        self.fail = fail or set()

    def __call__(self, cmd, timeout=600):
        self.calls.append(cmd)
        core = cmd[cmd.index("-e") + 1:] if cmd[:1] == ["wsl"] else cmd
        if core[:1] == ["env"]:
            core = [c for c in core[1:] if "=" not in c or c.startswith("/")]
        if core[0] in self.fail:
            return 1, "", f"{core[0]}: command not found"
        if core[:1] == ["wslpath"]:
            return 0, "/mnt/d/proj/wsl/start_instances.sh\n", ""
        if core[:2] == ["docker", "ps"]:
            return 0, PS_OUT, ""
        if core[:2] == ["docker", "exec"]:
            return 0, self.boot.get(core[2], "1") + "\n", ""
        return 0, "ok\n", ""


class InstancesTest(unittest.TestCase):
    def test_parse_ps_sorted_and_ports(self):
        items = I.parse_ps(PS_OUT)
        self.assertEqual([i.name for i in items], ["redroid-1", "redroid-2", "redroid-3"])
        self.assertEqual([i.port for i in items], [5556, 5557, None])
        self.assertEqual(items[1].serial, "127.0.0.1:5557")

    def test_list_fills_stopped_port_and_boot_state(self):
        ex = FakeExec(boot={"redroid-2": "0"})
        m = I.InstanceManager(exec_fn=ex, use_wsl=False)
        items = m.list()
        self.assertEqual(items[2].port, 5558)            # 停止的实例按规则推算端口
        self.assertEqual([i.booted for i in items], [True, False, None])
        self.assertFalse(any(c[:2] == ["docker", "exec"] and c[2] == "redroid-3" for c in ex.calls))

    def test_windows_commands_go_through_wsl(self):
        ex = FakeExec()
        m = I.InstanceManager(exec_fn=ex, use_wsl=True, project_dir=r"D:\proj", distro="Ubuntu")
        m.start(3, env={"MAIN_CPUS": 3})
        m.stop(["redroid-1", "redroid-2"])
        self.assertEqual(ex.calls[0][:5], ["wsl", "-d", "Ubuntu", "-e", "wslpath"])
        self.assertEqual(ex.calls[1], ["wsl", "-d", "Ubuntu", "-e", "env", "MAIN_CPUS=3", "bash",
                                       "/mnt/d/proj/wsl/start_instances.sh", "3"])
        self.assertEqual(ex.calls[2], ["wsl", "-d", "Ubuntu", "-e", "docker", "stop", "redroid-1", "redroid-2"])

    def test_wslpath_fallback(self):
        ex = FakeExec(fail={"wslpath"})
        m = I.InstanceManager(exec_fn=ex, use_wsl=True, project_dir=r"C:\Users\nos\proj", distro="")
        self.assertEqual(m.script_path("start_instances.sh"), "/mnt/c/Users/nos/proj/wsl/start_instances.sh")

    def test_error_message_surfaces(self):
        m = I.InstanceManager(exec_fn=FakeExec(fail={"docker"}), use_wsl=False)
        with self.assertRaises(RuntimeError) as cm:
            m.list()
        self.assertIn("command not found", str(cm.exception))


class FakeSel:
    def __init__(self, dev, sel):
        self.dev, self.sel = dev, sel

    @property
    def exists(self):
        return self.sel.get("text") in self.dev.texts

    def click(self, timeout=None):
        self.dev.calls.append(("click", self.sel))


class FakeU2:
    """uiautomator2 设备的替身，只实现示例脚本用到的方法。"""

    def __init__(self, serial, texts=("About phone",), fail_on=None):
        self.serial = serial
        self.calls = []
        self.texts = set(texts)
        self.fail_on = fail_on

    def _rec(self, *a):
        if self.fail_on and a[0] == self.fail_on:
            raise RuntimeError(f"{a[0]} 失败（模拟）")
        self.calls.append(a)

    def window_size(self):
        return (720, 1280)

    @property
    def info(self):
        return {"currentPackageName": "com.android.settings"}

    def app_start(self, pkg):
        self._rec("app_start", pkg)

    def swipe_ext(self, direction, scale=0.9):
        self._rec("swipe_ext", direction)

    def press(self, key):
        self._rec("press", key)

    def __call__(self, **sel):
        return FakeSel(self, sel)


def write_script(body):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "s.py")
    with open(p, "w", encoding="utf-8") as f:
        f.write(textwrap.dedent(body))
    return p


class RunnerTest(unittest.TestCase):
    SER = ["127.0.0.1:5556", "127.0.0.1:5557", "127.0.0.1:5558"]

    def run_example(self, name, params=None, **kw):
        devs = {}

        def connect(s):
            devs[s] = FakeU2(s, **kw)
            return devs[s]
        logs = []
        r = R.ScriptRunner(os.path.join(PROJ, "automation", "scripts", name), self.SER, params=params,
                           connect=connect, on_log=lambda s, t: logs.append((s, t)), stagger=0.01).start()
        self.assertTrue(r.wait(20))
        return r, devs, logs

    def test_example_settings_runs_on_every_device(self):
        r, devs, logs = self.run_example("example_settings.py")
        self.assertEqual({x.status for x in r.runs.values()}, {R.DONE})
        for s in self.SER:
            self.assertEqual(devs[s].calls[0], ("app_start", "com.android.settings"))
            self.assertIn(("click", {"text": "About phone"}), devs[s].calls)
            self.assertEqual(devs[s].calls[-1], ("press", "home"))
        self.assertTrue(any("回到桌面" in t for _, t in logs))

    def test_example_feed_params_and_per_device_waits(self):
        r, devs, logs = self.run_example("example_feed_swipe.py",
                                         {"package": "com.example.app", "times": "2", "min_wait": "0.1",
                                          "max_wait": "0.9"})
        self.assertEqual({x.status for x in r.runs.values()}, {R.DONE})
        for s in self.SER:
            self.assertEqual(devs[s].calls[0], ("app_start", "com.example.app"))
            self.assertEqual(sum(1 for c in devs[s].calls if c[0] == "swipe_ext"), 2)
        waits = {t.split("停留")[1] for _, t in logs if "第 1/2 次" in t}
        self.assertGreater(len(waits), 1)  # 各台停留时间不同

    def test_one_device_failing_does_not_stop_others(self):
        p = write_script('''
            def run(d, ctx):
                if ctx.index == 1:
                    raise ValueError("找不到按钮")
                ctx.sleep(0.05)
        ''')
        r = R.ScriptRunner(p, self.SER, connect=lambda s: object(), stagger=0).start()
        r.wait(10)
        self.assertEqual([r.runs[s].status for s in self.SER], [R.DONE, R.FAILED, R.DONE])
        self.assertIn("找不到按钮", r.runs[self.SER[1]].error)

    def test_connect_failure_is_per_device(self):
        def connect(s):
            if s.endswith("5557"):
                raise ConnectionError("连不上")
            return object()
        p = write_script("def run(d, ctx):\n    pass\n")
        r = R.ScriptRunner(p, self.SER, connect=connect, stagger=0).start()
        r.wait(10)
        self.assertEqual(r.runs[self.SER[1]].status, R.FAILED)
        self.assertEqual(r.runs[self.SER[0]].status, R.DONE)

    def test_stop_ends_sleeping_scripts_quickly(self):
        p = write_script('''
            def run(d, ctx):
                while True:
                    ctx.sleep(5)
        ''')
        r = R.ScriptRunner(p, self.SER, connect=lambda s: object(), stagger=0).start()
        time.sleep(0.2)
        t0 = time.monotonic()
        r.stop()
        self.assertTrue(r.wait(3))
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual({x.status for x in r.runs.values()}, {R.STOPPED})

    def test_parallel_limit_and_repeat(self):
        lock = threading.Lock()
        state = {"now": 0, "max": 0}

        def body(d, ctx):
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.05)
            with lock:
                state["now"] -= 1
        r = R.ScriptRunner(body, self.SER + ["127.0.0.1:5559"], parallel=2, repeat=3,
                           connect=lambda s: object(), stagger=0).start()
        r.wait(10)
        self.assertEqual(state["max"], 2)
        self.assertEqual({x.rounds_done for x in r.runs.values()}, {3})

    def test_script_without_run_is_rejected(self):
        p = write_script("x = 1\n")
        with self.assertRaises(ValueError):
            R.ScriptRunner(p, self.SER)

    def test_cli(self):
        import run_script
        devs = []
        p = write_script("def run(d, ctx):\n    ctx.log('参数', ctx.params.get('k'))\n")
        code = run_script.main([p, "--serials", ",".join(self.SER), "--adb", "adb", "--param", "k=v",
                                "--repeat", "2"], connect=lambda s: devs.append(s) or object())
        self.assertEqual(code, 0)
        self.assertEqual(sorted(devs), self.SER)


if __name__ == "__main__":
    unittest.main()
