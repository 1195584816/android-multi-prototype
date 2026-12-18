"""单元测试 + 用假 adb 的端到端测试（Linux / macOS 上运行；不需要真设备）。
运行：python -m unittest discover -s tests -v   （在 android-multi-prototype 目录下）
"""
import os
import shutil
import stat
import struct
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sync"))

import scrcpy_proto as P  # noqa: E402
import devices as D  # noqa: E402


class ProtoTest(unittest.TestCase):
    def test_touch_layout(self):
        b = P.encode_touch(P.ACTION_DOWN, 100, 200, 720, 1280)
        self.assertEqual(len(b), 32)
        t, a, pid, x, y, w, h, pr, ab, bt = struct.unpack(">BBQiiHHHII", b)
        self.assertEqual((t, a, x, y, w, h, pr, ab, bt), (2, 0, 100, 200, 720, 1280, 0xFFFF, 0, 0))
        self.assertEqual(pid, 0xFFFFFFFFFFFFFFFE)
        up = P.encode_touch(P.ACTION_UP, 1, 2, 720, 1280)
        self.assertEqual(struct.unpack(">H", up[22:24])[0], 0)

    def test_key_and_scroll(self):
        self.assertEqual(P.encode_keycode(0, 4), bytes([0, 0, 0, 0, 0, 4]) + bytes(8))
        self.assertEqual(len(P.encode_key_press(3)), 28)
        s = P.encode_scroll(1, 2, 720, 1280, 0, 16)
        self.assertEqual(len(s), 21)
        self.assertEqual(struct.unpack(">hh", s[13:17]), (0, 0x7FFF))
        self.assertEqual(struct.unpack(">h", P.encode_scroll(0, 0, 1, 1, 0, -16)[15:17])[0], -0x8000)

    def test_fixed_point(self):
        self.assertEqual(P.float_to_u16fp(0.5), 0x8000)
        self.assertEqual(P.float_to_i16fp(-0.5), -0x4000)

    def test_header(self):
        self.assertEqual(P.parse_header12(struct.pack(">III", 0x80000000, 360, 640)), ("session", 360, 640))
        k = P.parse_header12(struct.pack(">QI", (1 << 61) | 1234, 99))
        self.assertEqual(k, ("packet", 1234, 99, False, True))
        c = P.parse_header12(struct.pack(">QI", 1 << 62, 20))
        self.assertTrue(c[3])

    def test_norm(self):
        self.assertEqual(P.norm_to_pixel(0, 0, 720, 1280), (0, 0))
        self.assertEqual(P.norm_to_pixel(1, 1, 720, 1280), (719, 1279))
        self.assertEqual(P.norm_to_pixel(0.5, 0.5, 1080, 1920), (540, 960))
        self.assertEqual(P.norm_to_pixel(-1, 2, 720, 1280), (0, 1279))


class ParseTest(unittest.TestCase):
    def test_devices(self):
        out = "List of devices attached\n127.0.0.1:5556\tdevice\n127.0.0.1:5557\toffline\nemulator-5554\tdevice\n\n"
        self.assertEqual(D.parse_adb_devices(out), ["127.0.0.1:5556", "emulator-5554"])

    def test_wm_size(self):
        self.assertEqual(D.parse_wm_size("Physical size: 720x1280\n"), (720, 1280))
        self.assertEqual(D.parse_wm_size("Physical size: 1080x1920\nOverride size: 720x1280\r\n"), (720, 1280))

    def test_version(self):
        self.assertEqual(D.scrcpy_version_from_output("scrcpy 5.1 <https://github.com/Genymobile/scrcpy>"), "5.1")
        self.assertEqual(D.scrcpy_version_from_output("scrcpy 3.3.1 <x>"), "3.3.1")

    def test_bitrate(self):
        from preview import parse_bitrate
        self.assertEqual(parse_bitrate("2M"), 2_000_000)
        self.assertEqual(parse_bitrate("800K"), 800_000)


class FakeSched:
    """假的定时器：after(ms, fn) 记下来，run() 按时间顺序执行，时间是虚拟的。"""

    def __init__(self):
        self.t = 0.0
        self.q = []
        self.n = 0
        self.events = []  # (时间毫秒, 动作, x, y)

    def after(self, ms, fn):
        self.n += 1
        self.q.append((self.t + ms / 1000, self.n, fn))

    def now(self):
        return self.t

    def touch(self, action, fx, fy):
        self.events.append((round(self.t * 1000), action, round(fx, 4), round(fy, 4)))

    def run(self, until=None):
        while self.q:
            self.q.sort()
            if until is not None and self.q[0][0] > until:
                break
            self.t, _, fn = self.q.pop(0)
            fn()
        if until is not None:
            self.t = max(self.t, until)


class GestureTest(unittest.TestCase):
    def setUp(self):
        import gestures as G
        self.G = G
        self.s = FakeSched()
        self.w = G.WheelDragger(self.s.after, self.s.touch, now=self.s.now)

    def check_pairs(self, ev):
        acts = [e[1] for e in ev]
        self.assertEqual(acts.count(P.ACTION_DOWN), acts.count(P.ACTION_UP))
        depth = 0
        for a in acts:
            depth += {P.ACTION_DOWN: 1, P.ACTION_UP: -1}.get(a, 0)
            self.assertIn(depth, (0, 1))

    def still_before_up(self, ev):
        """每次抬起前，手指至少静止了 STILL_MS（期间只有原地移动）。"""
        for i, e in enumerate(ev):
            if e[1] != P.ACTION_UP:
                continue
            j = i - 1
            while ev[j][1] == P.ACTION_MOVE and ev[j][2:] == e[2:]:
                j -= 1
            moving_end = ev[j + 1][0] if ev[j][1] == P.ACTION_MOVE else ev[j][0]
            self.assertGreaterEqual(e[0] - moving_end, 2 * self.G.STILL_MS - 1)
            self.assertGreaterEqual(e[0] - ev[i - 1][0], self.G.STILL_MS - 1)

    def test_single_notch(self):
        self.w.notch(0.5, 0.5, -1)
        self.s.run()
        ev = self.s.events
        self.assertEqual(ev[0][1], P.ACTION_DOWN)
        self.assertEqual(ev[-1][1], P.ACTION_UP)
        self.assertAlmostEqual(ev[0][3] - ev[-1][3], self.G.WHEEL_STEP, places=4)
        self.check_pairs(ev)
        self.still_before_up(ev)
        self.assertFalse(self.w.busy)

    def test_three_notches_one_gesture(self):
        """间隔 0.9 秒连滚 3 格（报告里的情况）和快速连滚 3 格，都只按下一次，总共拖 30%。"""
        for gap in (0.05, 0.9):
            self.setUp()
            for k in range(3):
                self.s.run(until=k * gap)
                self.w.notch(0.5, 0.5, -1)
            self.s.run()
            ev = self.s.events
            self.check_pairs(ev)
            self.still_before_up(ev)
            total = sum(d[3] - u[3] for d, u in zip([e for e in ev if e[1] == 0], [e for e in ev if e[1] == 1]))
            self.assertAlmostEqual(total, 3 * self.G.WHEEL_STEP, places=4)
            self.assertEqual([e[1] for e in ev].count(P.ACTION_DOWN), 1)

    def test_many_notches_regrab(self):
        """一次滚 12 格超过一屏：到边上停稳松手，从另一头按下接着拖，总距离不变。"""
        for _ in range(12):
            self.w.notch(0.5, 0.5, -1)
        self.s.run()
        ev = self.s.events
        self.check_pairs(ev)
        self.still_before_up(ev)
        downs = [e for e in ev if e[1] == 0]
        ups = [e for e in ev if e[1] == 1]
        self.assertGreater(len(downs), 1)
        self.assertAlmostEqual(sum(d[3] - u[3] for d, u in zip(downs, ups)), 12 * self.G.WHEEL_STEP, places=4)
        for e in ev:
            self.assertTrue(self.G.Y_MIN - 1e-6 <= e[3] <= self.G.Y_MAX + 1e-6)

    def test_click_after_wheel(self):
        """滚完马上点击：拖动中忽略；静止够久后先抬起，点击才能正常按下。"""
        self.w.notch(0.5, 0.5, -1)
        self.s.run(until=0.05)
        self.assertFalse(self.w.try_finish())             # 还在拖
        self.s.run(until=0.5)
        self.assertTrue(self.w.try_finish())              # 已经静止了
        self.assertEqual(self.s.events[-1][1], P.ACTION_UP)
        self.s.run()
        self.check_pairs(self.s.events)

    def test_reverse_direction(self):
        self.w.notch(0.5, 0.5, -1)
        self.w.notch(0.5, 0.5, 1)
        self.s.run()
        self.check_pairs(self.s.events)

    def test_steady_release_and_finish_now(self):
        r = self.G.SteadyRelease(self.s.after, self.s.touch)
        r.start(0.3, 0.4)
        self.assertTrue(r.busy)
        r.finish_now()
        self.s.run()
        self.assertEqual([e[1] for e in self.s.events], [P.ACTION_UP])   # 只抬起一次

    def test_motion_history(self):
        h = self.G.MotionHistory(now=self.s.now)
        h.add(0.5, 0.5)
        self.assertFalse(h.was_drag())                     # 点击
        for i in range(10):
            self.s.t = 0.01 * i
            h.add(0.5, 0.5 + 0.02 * i)
        self.assertTrue(h.was_drag())
        self.assertTrue(h.moved_recently(0.5, 0.68))       # 一边动一边松手：保留惯性
        self.s.t = 0.5
        self.assertFalse(h.moved_recently(0.5, 0.68))      # 停了一会儿再松手：先停稳


class EndToEndTest(unittest.TestCase):
    """用假 adb 模拟 3 台设备，验证连接、广播、关闭的整个流程。"""

    SERIALS = ["127.0.0.1:5556", "127.0.0.1:5557", "127.0.0.1:5558"]

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        wrapper = os.path.join(self.dir, "adb")
        with open(wrapper, "w") as f:
            f.write(f'#!/bin/sh\nexec "{sys.executable}" -I "{os.path.join(HERE, "fake_adb.py")}" "$@"\n')
        os.chmod(wrapper, os.stat(wrapper).st_mode | stat.S_IEXEC)
        os.environ.update(FAKE_ADB_DIR=self.dir, FAKE_DEVICES=",".join(self.SERIALS), FAKE_VERSION="5.1")
        self.server = os.path.join(self.dir, "scrcpy-server")
        open(self.server, "wb").close()
        self.adb = D.Adb(wrapper)
        D.ServerLauncher._pushed.clear()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def recv_file(self, serial):
        return os.path.join(self.dir, serial.replace(":", "_") + ".bin")

    def wait_bytes(self, serial, n, timeout=5):
        t0 = time.time()
        while time.time() - t0 < timeout:
            p = self.recv_file(serial)
            if os.path.exists(p) and os.path.getsize(p) >= n:
                return open(p, "rb").read()
            time.sleep(0.05)
        self.fail(f"{serial} 只收到 {os.path.getsize(self.recv_file(serial)) if os.path.exists(self.recv_file(serial)) else 0} 字节")

    def test_broadcast_to_three(self):
        self.assertEqual(self.adb.devices(), self.SERIALS)
        slots = [self.make_slot(s) for s in self.SERIALS]
        ctls = [s.ctl for s in slots]
        b = D.Broadcaster(slots)
        b.touch(P.ACTION_DOWN, 0.5, 0.5)
        b.touch(P.ACTION_MOVE, 0.5, 0.8)
        b.touch(P.ACTION_UP, 0.5, 0.8)
        b.key(P.KEYCODE_BACK)
        b.enabled[self.SERIALS[2]] = False      # 取消勾选第三台
        b.touch(P.ACTION_DOWN, 0, 0)
        expected = (P.encode_touch(0, 360, 640, 720, 1280) + P.encode_touch(2, 360, 1023, 720, 1280)
                    + P.encode_touch(1, 360, 1023, 720, 1280) + P.encode_key_press(4))
        for s in self.SERIALS[:2]:
            self.assertEqual(self.wait_bytes(s, len(expected) + 32), expected + P.encode_touch(0, 0, 0, 720, 1280))
        self.assertEqual(self.wait_bytes(self.SERIALS[2], len(expected)), expected)
        self.assertLess(b.last_send_ms, 50)
        b.set_landscape(True)
        self.assertEqual(ctls[0].size, (1280, 720))
        b.close()

    def make_slot(self, serial):
        f = lambda: D.ScrcpyControl(self.adb, serial, self.server, "5.1").start()  # noqa: E731
        return D.DeviceSlot(serial, f, f())

    def test_probe(self):
        self.assertEqual(D.probe_device(self.adb, self.SERIALS[0]), (True, "正常"))
        open(os.path.join(self.dir, "127.0.0.1_5556.dead"), "w").close()
        ok, why = D.probe_device(self.adb, self.SERIALS[0])
        self.assertFalse(ok)
        self.assertIn("system_server", why)

    def test_dead_instance_marked_and_reconnected(self):
        """模拟第三台 system_server 崩溃：应标记失联、不再收到操作；恢复后自动重连并继续同步。"""
        slots = [self.make_slot(s) for s in self.SERIALS]
        b = D.Broadcaster(slots)
        mon = D.HealthMonitor(self.adb, slots, interval=0.3)
        mon.start()
        try:
            dead = os.path.join(self.dir, "127.0.0.1_5558.dead")
            open(dead, "w").close()
            t0 = time.time()
            while slots[2].state == D.DeviceSlot.OK and time.time() - t0 < 10:
                time.sleep(0.05)
            self.assertEqual(slots[2].state, D.DeviceSlot.DEAD)
            self.assertEqual([s.serial for s in b.targets()], self.SERIALS[:2])
            size_before = os.path.getsize(self.recv_file(self.SERIALS[2])) if os.path.exists(
                self.recv_file(self.SERIALS[2])) else 0
            b.key(P.KEYCODE_HOME)  # 失联的实例不应该收到
            os.remove(dead)
            t0 = time.time()
            while slots[2].state != D.DeviceSlot.OK and time.time() - t0 < 15:
                time.sleep(0.05)
            self.assertEqual(slots[2].state, D.DeviceSlot.OK)
            self.assertIn("127.0.0.1:5558", open(os.path.join(self.dir, "connects.txt")).read())
            self.assertEqual(len(b.targets()), 2)   # 刚连上，先等 1 秒再同步
            t0 = time.time()
            while len(b.targets()) < 3 and time.time() - t0 < 5:
                time.sleep(0.05)
            b.key(P.KEYCODE_BACK)
            data = self.wait_bytes(self.SERIALS[2], size_before + 28)
            self.assertEqual(data[size_before:], P.encode_key_press(P.KEYCODE_BACK))
            self.assertEqual(len(b.targets()), 3)
        finally:
            mon.stop()
            b.close()

    def test_silent_failure_detected_by_probe(self):
        """控制连接没断、但 system_server 已经不在了：靠 adb 探测连续两次失败判定失联。"""
        slots = [self.make_slot(self.SERIALS[0])]
        mon = D.HealthMonitor(self.adb, slots, interval=0.3)
        hung = os.path.join(self.dir, "127.0.0.1_5556.hung")
        open(hung, "w").close()
        mon.start()
        try:
            t0 = time.time()
            while slots[0].state == D.DeviceSlot.OK and time.time() - t0 < 10:
                time.sleep(0.05)
            self.assertEqual(slots[0].state, D.DeviceSlot.DEAD)
            self.assertIn("system_server", slots[0].reason)
            os.remove(hung)
            t0 = time.time()
            while slots[0].state != D.DeviceSlot.OK and time.time() - t0 < 15:
                time.sleep(0.05)
            self.assertEqual(slots[0].state, D.DeviceSlot.OK)
        finally:
            mon.stop()
            slots[0].ctl.close()

    def test_gesture_not_sent_to_late_joiner(self):
        slots = [self.make_slot(s) for s in self.SERIALS[:2]]
        slots[1].state = D.DeviceSlot.DEAD
        b = D.Broadcaster(slots)
        b.touch(P.ACTION_DOWN, 0.5, 0.5)
        slots[1].state = D.DeviceSlot.OK   # 手势中途恢复
        b.touch(P.ACTION_MOVE, 0.5, 0.6)
        b.touch(P.ACTION_UP, 0.5, 0.6)
        b.key(P.KEYCODE_BACK)              # 手势结束后正常收到
        self.assertEqual(self.wait_bytes(self.SERIALS[1], 28), P.encode_key_press(P.KEYCODE_BACK))
        self.assertEqual(len(self.wait_bytes(self.SERIALS[0], 3 * 32 + 28)), 3 * 32 + 28)
        b.close()

    def test_version_mismatch_reported(self):
        os.environ["FAKE_VERSION"] = "9.9"
        with self.assertRaises(RuntimeError) as cm:
            D.ScrcpyControl(self.adb, self.SERIALS[0], self.server, "5.1").start()
        self.assertIn("版本", str(cm.exception))

    def test_adb_input_fallback(self):
        c = D.AdbInputControl(self.adb, self.SERIALS[0])
        c.touch(P.ACTION_DOWN, 0.5, 0.5)
        c.touch(P.ACTION_UP, 0.5, 0.5)
        c.touch(P.ACTION_DOWN, 0.5, 0.9)
        c.touch(P.ACTION_UP, 0.5, 0.1)
        c.key(P.KEYCODE_HOME)
        c.close()
        time.sleep(0.5)
        lines = open(os.path.join(self.dir, "127.0.0.1_5556.shell.txt")).read().splitlines()
        self.assertEqual(lines[0], "input tap 360 640")
        self.assertTrue(lines[1].startswith("input swipe 360 1151 360 128 "))
        self.assertEqual(lines[2], "input keyevent 3")

    def test_video_preview(self):
        try:
            import av  # noqa: F401
        except ImportError:
            self.skipTest("没有安装 PyAV")
        from preview import VideoPreview
        pv = VideoPreview(self.adb, self.SERIALS[0], self.server, "5.1", max_size=640).start()
        t0 = time.time()
        while pv.frame_count < 20 and time.time() - t0 < 10:
            time.sleep(0.05)
        pv.stop()
        self.assertIsNone(pv.error)
        self.assertEqual(pv.video_size, (360, 640))
        self.assertGreaterEqual(pv.frame_count, 20)

    def test_screencap_preview(self):
        from preview import ScreencapPreview
        pv = ScreencapPreview(self.adb, self.SERIALS[0], interval=0.05).start()
        t0 = time.time()
        while pv.frame_count < 2 and time.time() - t0 < 10:
            time.sleep(0.05)
        pv.stop()
        self.assertEqual(pv.video_size, (720, 1280))


if __name__ == "__main__":
    unittest.main()
