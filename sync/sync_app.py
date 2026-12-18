"""一控多原型：在左边的画面上点击、拖动、滚轮，所有勾选的实例同时执行。

运行（Windows，PowerShell）：
    pip install -r requirements.txt
    python sync_app.py --scrcpy-dir C:\\tools\\scrcpy-win64-v5.1

操作：
    左键点击 / 拖动   = 所有实例同时点击 / 滑动（鼠标停下再松手时，先停稳再抬起，各实例停在同一位置）
    滚轮             = 所有实例按住手指慢速拖动，每格 10% 屏幕高度；连续滚几格是一次连续拖动
    右键             = 所有实例按返回键

第 6 版：界面从 Tk 改成和管理界面同一套的 PySide6（安装包自带的 Python 没有 Tk，也少装一样东西）；
拖动和滚轮经过 TouchShaper，消除列表“接管拖动”时各台不一样带来的 16、32 像素偏差。
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import scrcpy_proto as P  # noqa: E402
from gestures import (MotionHistory, SteadyRelease, TouchShaper, WheelDragger,  # noqa: E402
                      TAKEOVER_HOLD_MS, WHEEL_TAKEOVER_EXTRA)
from devices import (MSYNC_JAR, Adb, AdbInputControl, Broadcaster, DeviceSlot, HealthMonitor,  # noqa: E402
                     MsyncControl, ScrcpyControl, find_scrcpy, log, pick_default_serials,
                     default_scrcpy_dir, read_resampling, resampling_off, trace_remote_path)

MOVE_INTERVAL = 0.016  # 拖动时按固定节拍每 16 毫秒发一次移动（60 次/秒，和真手机触摸屏差不多）

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="安卓多实例一控多原型")
    ap.add_argument("--scrcpy-dir", default=default_scrcpy_dir(),
                    help="scrcpy 解压目录（里面要有 adb.exe、scrcpy.exe、scrcpy-server）")
    ap.add_argument("--adb", help="adb 路径（默认用 scrcpy 目录里的）")
    ap.add_argument("--server", help="scrcpy-server 文件路径（默认用 scrcpy 目录里的）")
    ap.add_argument("--version", help="scrcpy 版本号，必须和 scrcpy-server 一致（默认自动读取）")
    ap.add_argument("--serials", help="只控制这些设备，逗号分隔，例如 127.0.0.1:5556,127.0.0.1:5557")
    ap.add_argument("--main", help="预览哪台设备的画面（默认第一台）")
    ap.add_argument("--backend", choices=["msync", "scrcpy", "adb"], default="msync",
                    help="msync=自己的注入服务，按电脑的发送时间统一注入，各台最一致（默认，第 5 版）；"
                         "scrcpy=第 4 版的方式，留作对比和备用；adb=用 input 命令，慢但兼容性好")
    ap.add_argument("--buffer-ms", type=int, default=50,
                    help="msync 的缓冲时间（毫秒，默认 50）。设备越忙可以设得越大，代价是操作晚这么久才生效")
    ap.add_argument("--preview", choices=["video", "screencap", "none"], default="video")
    ap.add_argument("--max-size", type=int, default=480, help="预览画面最长边（默认 480，省主控实例的 CPU）")
    ap.add_argument("--bit-rate", default="1M", help="预览码率（默认 1M）")
    ap.add_argument("--max-fps", type=int, default=15, help="预览帧率上限（默认 15）")
    ap.add_argument("--include-emulators", action="store_true",
                    help="不指定 --serials 时也使用 emulator-* 设备（默认去掉，避免同一实例出现两次）")
    ap.add_argument("--height", type=int, default=640, help="窗口里画面的高度（像素）")
    ap.add_argument("--wheel", choices=["swipe", "scroll"], default="swipe",
                    help="swipe=滚轮变成固定距离的拖动，各实例结果一致（默认）；scroll=安卓原生滚轮事件")
    ap.add_argument("--release", choices=["auto", "steady", "natural"], default="auto",
                    help="松手方式。auto=鼠标停下后松手时先停稳再抬起，各实例停在同一位置；"
                         "甩动松手仍保留惯性（默认）。steady=总是停稳再抬起。natural=立即抬起")
    ap.add_argument("--health-interval", type=float, default=3.0, help="健康检查间隔（秒）")
    ap.add_argument("--takeover-ms", type=int, default=TAKEOVER_HOLD_MS,
                    help="第 6 版：拖动开始时先攒一段距离一次发出，再停这么多毫秒，让各台列表在同一位置接管拖动"
                         f"（默认 {TAKEOVER_HOLD_MS}；设成 0 关闭，回到第 5 版的做法，用来对比）")
    ap.add_argument("--trace", action="store_true",
                    help="第 6 版：让 msync 在每台设备上记录每个事件的计划时刻和实际注入时刻"
                         "（/data/local/tmp/msync-trace-*.txt，用 tools/sync_bench.py 取回分析）")
    return ap.parse_args(argv)


def fit_canvas(dev_w, dev_h, height):
    """按设备宽高比算出画面区域大小。"""
    return max(1, round(height * dev_w / dev_h)), height


def _qt():
    """延迟导入 PySide6：只跑 build() 或命令行帮助时不需要它。"""
    from PySide6 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def make_after():
    """返回 after(ms, fn)：在界面线程里 ms 毫秒后调用 fn。用精确计时器，
    Windows 上默认计时器会有 15 毫秒左右的误差，会把 16 毫秒的节拍打乱。"""
    QtCore, _, _ = _qt()
    live = set()   # 计时器触发前要保留引用，否则会被回收

    def after(ms, fn):
        t = QtCore.QTimer()
        t.setSingleShot(True)
        t.setTimerType(QtCore.Qt.TimerType.PreciseTimer)

        def fire():
            live.discard(t)
            fn()
        t.timeout.connect(fire)
        live.add(t)
        t.start(max(0, int(ms)))
    return after


def pil_to_qimage(img):
    _, QtGui, _ = _qt()
    if img.mode != "RGB":
        img = img.convert("RGB")
    w, h = img.size
    data = img.tobytes()
    return QtGui.QImage(data, w, h, 3 * w, QtGui.QImage.Format.Format_RGB888).copy()


def _make_canvas_class():
    QtCore, QtGui, QtWidgets = _qt()

    class Canvas(QtWidgets.QWidget):
        """左边的画面区域：显示主控实例的画面，把鼠标操作交给 App。"""

        def __init__(self, app, w, h):
            super().__init__()
            self.app = app
            self.image = None
            self.hint = "在这里点击或拖动\n所有勾选的实例会同时执行"
            self.setFixedSize(w, h)
            self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.setMouseTracking(False)

        def paintEvent(self, _e):
            p = QtGui.QPainter(self)
            p.fillRect(self.rect(), QtGui.QColor("#222"))
            if self.image is not None:
                p.drawImage(self.rect(), self.image)
            elif self.hint:
                p.setPen(QtGui.QColor("#aaa"))
                p.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, self.hint)
            p.end()

        def _norm(self, e):
            pt = e.position()
            return (min(max(pt.x() / self.width(), 0.0), 1.0),
                    min(max(pt.y() / self.height(), 0.0), 1.0))

        def mousePressEvent(self, e):
            if e.button() == QtCore.Qt.MouseButton.LeftButton:
                self.app.on_down(self._norm(e))
            elif e.button() == QtCore.Qt.MouseButton.RightButton:
                self.app.b.key(P.KEYCODE_BACK)

        def mouseMoveEvent(self, e):
            if e.buttons() & QtCore.Qt.MouseButton.LeftButton:
                self.app.on_move(self._norm(e))

        def mouseReleaseEvent(self, e):
            if e.button() == QtCore.Qt.MouseButton.LeftButton:
                self.app.on_up(self._norm(e))

        def wheelEvent(self, e):
            dy = e.angleDelta().y()
            if dy:
                pt = e.position()
                pos = (min(max(pt.x() / self.width(), 0.0), 1.0), min(max(pt.y() / self.height(), 0.0), 1.0))
                self.app.wheel_notch(pos, 1 if dy > 0 else -1)
            e.accept()

    return Canvas


class App:
    """一控多窗口。鼠标处理用归一化坐标 (0~1)，测试可以直接调用 on_down / on_move / on_up。"""

    def __init__(self, broadcaster, preview, main_size, height, wheel_mode="swipe",
                 monitor=None, preview_factory=None, main_serial=None, release_mode="auto",
                 takeover_ms=TAKEOVER_HOLD_MS, warnings=(), url_opener=None):
        QtCore, QtGui, QtWidgets = _qt()
        self.b = broadcaster
        self.url_opener = url_opener      # 第 7 版：fn(serials, url) -> 结果文字，在后台线程里调用
        self._url_result = None
        self.preview = preview
        self.preview_factory = preview_factory
        self.main_serial = main_serial
        self.monitor = monitor
        self.height = height
        self.wheel_mode = wheel_mode
        self.release_mode = release_mode
        self.cw, self.ch = fit_canvas(main_size[0], main_size[1], height)
        self.after = make_after()
        self._pending_move = None
        self._shown_frames = 0
        self._decoded0 = 0
        self._fps_t0 = time.monotonic()
        self._landscape = None
        self._dragging = False
        self._preview_retry_at = 0.0
        self._closed = False
        # 第 6 版：用户拖动和滚轮都先经过 TouchShaper，再发给所有实例
        self.shaper = TouchShaper(self.after, self.b.touch, size=lambda: (self.cw, self.ch),
                                  hold_ms=max(0, int(takeover_ms)))
        extra = WHEEL_TAKEOVER_EXTRA if self.shaper.enabled else 0.0
        self.wheel = WheelDragger(self.after, self.shaper.touch, takeover_extra=extra)
        self.release = SteadyRelease(self.after, self.shaper.touch)
        self.history = MotionHistory()

        self.win = QtWidgets.QWidget()
        self.win.setWindowTitle("一控多原型")
        self.win.closeEvent = self._on_close_event
        lay = QtWidgets.QHBoxLayout(self.win)
        lay.setContentsMargins(0, 0, 0, 0)
        Canvas = _make_canvas_class()
        self.canvas = Canvas(self, self.cw, self.ch)
        lay.addWidget(self.canvas, 0, QtCore.Qt.AlignmentFlag.AlignTop)

        side = QtWidgets.QWidget()
        side.setFixedWidth(260)  # 右侧固定宽度：状态文字变短变长时窗口不跟着变
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(8, 8, 8, 8)
        sl.addWidget(QtWidgets.QLabel("同步到这些实例："))
        self.checks = {}
        self.state_labels = {}
        for s in self.b.slots:
            row = QtWidgets.QHBoxLayout()
            cb = QtWidgets.QCheckBox(s.serial)
            cb.setChecked(True)
            cb.toggled.connect(self._sync_enabled)
            self.checks[s.serial] = cb
            lab = QtWidgets.QLabel("正常")
            lab.setFixedWidth(72)  # 固定宽度：失联时窗口不会变宽；完整原因放在鼠标悬停提示里
            lab.setStyleSheet("color:#2a7a2a")
            self.state_labels[s.serial] = lab
            row.addWidget(cb)
            row.addWidget(lab)
            row.addStretch(1)
            sl.addLayout(row)
        sl.addWidget(self._sep())
        for text, key in (("返回", P.KEYCODE_BACK), ("主页", P.KEYCODE_HOME), ("最近任务", P.KEYCODE_APP_SWITCH)):
            btn = QtWidgets.QPushButton(text)
            btn.clicked.connect(lambda _=False, k=key: self.b.key(k))
            sl.addWidget(btn)
        sl.addWidget(self._sep())
        demo = QtWidgets.QPushButton("测试：同时下拉通知栏")
        demo.clicked.connect(self.demo_swipe)
        sl.addWidget(demo)
        if url_opener:
            # 第 7 版：所有勾选的实例同时用浏览器打开同一个网址
            sl.addWidget(self._sep())
            self.url_edit = QtWidgets.QLineEdit()
            self.url_edit.setPlaceholderText("网址，例如 example.com")
            self.url_edit.returnPressed.connect(self.open_url)
            sl.addWidget(self.url_edit)
            self.url_btn = QtWidgets.QPushButton("多台一起打开网址")
            self.url_btn.clicked.connect(self.open_url)
            sl.addWidget(self.url_btn)
            self.url_state = QtWidgets.QLabel("")
            self.url_state.setWordWrap(True)
            sl.addWidget(self.url_state)
            self._url_poll = QtCore.QTimer()
            self._url_poll.setInterval(300)
            self._url_poll.timeout.connect(self._check_url_result)
        self.warn = QtWidgets.QLabel("\n".join(warnings))
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet("color:#b07000")
        self.warn.setVisible(bool(warnings))
        sl.addWidget(self.warn)
        self.stat = QtWidgets.QLabel("")
        self.stat.setWordWrap(True)
        self.stat.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
        sl.addWidget(self.stat)
        sl.addStretch(1)
        lay.addWidget(side, 0, QtCore.Qt.AlignmentFlag.AlignTop)

        # 拖动节拍：每 16 毫秒发一次最新位置（精确计时器）
        self.drag_timer = QtCore.QTimer()
        self.drag_timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self.drag_timer.setInterval(max(1, int(MOVE_INTERVAL * 1000)))
        self.drag_timer.timeout.connect(self._drag_tick)
        # 画面刷新
        self.tick_timer = QtCore.QTimer()
        self.tick_timer.setInterval(10)
        self.tick_timer.timeout.connect(self._tick)
        self.tick_timer.start()
        self.win.show()

    @staticmethod
    def _sep():
        _, _, QtWidgets = _qt()
        f = QtWidgets.QFrame()
        f.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        f.setFrameShadow(QtWidgets.QFrame.Shadow.Sunken)
        return f

    def _hide_hint(self):
        if self.canvas.hint:
            self.canvas.hint = ""
            self.canvas.update()

    @property
    def _hint_hidden(self):
        return not self.canvas.hint

    def _sync_enabled(self, *_):
        for serial, cb in self.checks.items():
            self.b.enabled[serial] = cb.isChecked()

    # ---- 鼠标 ----
    def on_down(self, pos):
        if self.wheel.busy and not self.wheel.try_finish():  # 滚轮还在拖动中，这次按下先忽略
            return
        self.release.finish_now()  # 上一次松手还在停稳中：先抬起，保证按下抬起成对
        self._dragging = True
        self._hide_hint()
        self.history.clear()
        self.history.add(*pos)
        self.shaper.touch(P.ACTION_DOWN, *pos)
        self._pending_move = None
        self.drag_timer.start()

    def on_move(self, pos):
        if not self._dragging:
            return
        self.history.add(*pos)
        self._pending_move = pos  # 只记下最新位置，由固定节拍统一发出

    def _drag_tick(self):
        """拖动期间每 16 毫秒发一次最新位置（第 4 版起），鼠标事件一批批到达也不影响节拍。"""
        if not self._dragging:
            self.drag_timer.stop()
            return
        if self._pending_move is not None:
            pos, self._pending_move = self._pending_move, None
            self.shaper.touch(P.ACTION_MOVE, *pos)

    def on_up(self, pos):
        if not self._dragging:
            return
        self._dragging = False
        self.drag_timer.stop()
        if self._pending_move or pos != self.history.last():
            self.history.add(*pos)
            self.shaper.touch(P.ACTION_MOVE, *pos)  # 松手前把最后一个位置补发出去
        self._pending_move = None
        steady = self.history.was_drag() and (
            self.release_mode == "steady"
            or (self.release_mode == "auto" and not self.history.moved_recently(*pos)))
        if steady:
            self.release.start(*pos)  # 停稳再抬起：各实例算出的松手速度都是 0，停在同一位置
        else:
            self.shaper.touch(P.ACTION_UP, *pos)

    def wheel_notch(self, pos, direction):
        if self._dragging:
            return
        if self.release.busy or self.shaper.busy():  # 上一次拖动还没结束：稍后再处理这一格，不丢
            self.after(60, lambda: self.wheel_notch(pos, direction))
            return
        fx, fy = pos
        if self.wheel_mode == "scroll":
            self.b.scroll(fx, fy, vscroll=direction)
            return
        self._hide_hint()
        self.wheel.notch(fx, fy, direction)

    def open_url(self, url=None):
        """第 7 版：在所有勾选且在线的实例里同时打开网址（每台用自己装的浏览器）。"""
        import threading
        if not self.url_opener:
            return
        url = url if isinstance(url, str) else self.url_edit.text()
        serials = [s.serial for s in self.b.targets()]
        if not serials:
            self.url_state.setText("没有在线的实例")
            return
        self.url_btn.setEnabled(False)
        self.url_state.setText(f"正在 {len(serials)} 台里打开……")
        self._url_result = None

        def work():
            try:
                self._url_result = self.url_opener(serials, url)
            except Exception as e:
                self._url_result = f"没打开：{e}"
        threading.Thread(target=work, daemon=True).start()
        self._url_poll.start()

    def _check_url_result(self):
        if self._url_result is None:
            return
        self._url_poll.stop()
        self.url_state.setText(self._url_result)
        self.url_btn.setEnabled(True)

    def demo_swipe(self):
        """所有实例同时从顶部往下滑，打开通知栏，用来肉眼看是否同步。"""
        steps = 12
        self.b.touch(P.ACTION_DOWN, 0.5, 0.005)
        for i in range(1, steps + 1):
            self.after(i * 16, lambda i=i: self.b.touch(P.ACTION_MOVE, 0.5, 0.005 + 0.6 * i / steps))
        self.after((steps + 1) * 16, lambda: self.b.touch(P.ACTION_UP, 0.5, 0.605))

    # ---- 画面刷新 ----
    def _tick(self):
        pv = self.preview
        if pv is not None:
            if pv.video_size:
                landscape = pv.video_size[0] > pv.video_size[1]
                if landscape != self._landscape:
                    self._landscape = landscape
                    self.b.set_landscape(landscape)
                    self.cw, self.ch = fit_canvas(pv.video_size[0], pv.video_size[1], self.height)
                    self.canvas.setFixedSize(self.cw, self.ch)
                    self.win.adjustSize()
            pv.target_size = (self.cw, self.ch)   # 缩放放到预览线程里做，主线程只负责显示
            img = pv.latest
            if img is not None:
                pv.latest = None
                self._show(img)
        now = time.monotonic()
        if now - self._fps_t0 >= 1.0:
            self._update_stats(now)

    def _update_stats(self, now):
        pv = self.preview
        dt = now - self._fps_t0
        shown = self._shown_frames / dt
        if pv is not None:
            self._decoded0 = pv.frame_count
        self._shown_frames = 0
        self._fps_t0 = now

        bad = 0
        for s in self.b.slots:
            lab = self.state_labels[s.serial]
            if s.state == DeviceSlot.OK and s.ready():
                lab.setText("正常"); lab.setStyleSheet("color:#2a7a2a"); lab.setToolTip("")
            elif s.state == DeviceSlot.OK:
                lab.setText("刚连上"); lab.setStyleSheet("color:#b07000")
                lab.setToolTip("刚重新连上，1 秒后开始同步")
            else:
                bad += 1
                lab.setText("失联重连中"); lab.setStyleSheet("color:#c03030")
                lab.setToolTip(f"失联，正在自动重连。原因：{s.reason}")
        err = ""
        if pv is not None and pv.error:
            err = f"\n预览中断：{pv.error}"[:80]
            self._maybe_restart_preview(now)
        inj = ""
        st = self.b.injection_stats()
        if st:
            late = sum(v.get("late", 0) for v in st.values())
            worst = max((v.get("max_late_ms", 0) for v in st.values()), default=0)
            inj = f"\n注入：晚到 {late} 次，最晚 {worst} ms（不影响各台一致）"
        shaped = ""
        if self.shaper.enabled:
            shaped = f"\n拖动起步对齐：已处理 {self.shaper.takeovers} 次"
        self.stat.setText(f"正在同步：{len(self.b.targets())}/{len(self.b.slots)} 台"
                          + (f"\n{bad} 台失联，不会收到操作" if bad else "") + "\n"
                          f"预览帧率：{shown:.0f} fps（画面不动时为 0）\n"
                          f"最近一次广播耗时：{self.b.last_send_ms:.2f} ms{inj}{shaped}{err}")

    def _maybe_restart_preview(self, now):
        """主控实例重连后，预览也重新打开。"""
        if not self.preview_factory or now < self._preview_retry_at:
            return
        slot = next((s for s in self.b.slots if s.serial == self.main_serial), None)
        if slot is None or slot.state != DeviceSlot.OK:
            return
        self._preview_retry_at = now + 5
        try:
            self.preview.stop()
            self.preview = self.preview_factory()
            self._decoded0 = 0
            log("[预览] 已重新打开")
        except Exception as e:
            log("[预览] 重新打开失败：", e)

    def _show(self, img):
        self.canvas.image = pil_to_qimage(img)
        self.canvas.hint = ""  # 第 3 版报告：提示文字叠在画面上。有画面以后就不再显示提示
        self.canvas.update()
        self._shown_frames += 1

    def _on_close_event(self, e):
        self.close()
        e.accept()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.tick_timer.stop()
        self.drag_timer.stop()
        self.wheel.cancel()
        self.release.finish_now()
        self.shaper._flush_up()
        if self.monitor is not None:
            self.monitor.stop()
        if self.preview is not None:
            self.preview.stop()
        self.b.close()
        self.win.close()


def check_resampling(adb, serials):
    """第 6 版：返回没有关闭触摸重采样的设备列表（提示用，不影响运行）。"""
    on = []
    for s in serials:
        v = read_resampling(adb, s)
        if not resampling_off(v):
            on.append(s)
    return on


def build(args):
    """连接所有设备，返回 (broadcaster, preview, 主设备尺寸, monitor, preview_factory, 主设备序列号)。"""
    adb_path, server, version = find_scrcpy(args.scrcpy_dir)
    adb = Adb(args.adb or adb_path)
    server = args.server or server
    version = args.version or version

    if args.serials:
        serials = args.serials.split(",")
    else:
        found = adb.devices()
        serials = pick_default_serials(found, getattr(args, "include_emulators", False))
        skipped = [x for x in found if x not in serials]
        if skipped:
            log("跳过重复的模拟器设备（要用请加 --include-emulators）：", ", ".join(skipped))
    if not serials:
        raise SystemExit("没有找到已连接的设备。先运行 windows\\connect_adb.bat，再用 adb devices 确认。")
    log("设备：", ", ".join(serials))

    if args.backend == "msync" and not os.path.exists(MSYNC_JAR):
        raise SystemExit(f"找不到注入服务 {MSYNC_JAR}，请确认压缩包完整解压，或改用 --backend scrcpy")
    if args.backend == "scrcpy" or args.preview == "video":
        if not os.path.exists(server):
            raise SystemExit(f"找不到 scrcpy-server：{server}。请用 --scrcpy-dir 指向 scrcpy 解压目录。")
        if not version:
            raise SystemExit("读不到 scrcpy 版本号，请加参数 --version 5.1（改成你下载的版本）")
        log(f"scrcpy-server 版本 {version}：{server}")

    def make_factory(s):
        if args.backend == "msync":
            trace = trace_remote_path(s) if getattr(args, "trace", False) else None
            return lambda: MsyncControl(adb, s, buffer_ms=args.buffer_ms, trace=trace).start()
        if args.backend == "scrcpy":
            return lambda: ScrcpyControl(adb, s, server, version).start()
        return lambda: AdbInputControl(adb, s).start()

    slots = []
    for s in serials:
        f = make_factory(s)
        try:
            slots.append(DeviceSlot(s, f, f()))
        except Exception as e:
            log(f"[{s}] 连接失败，跳过：{e}")
    if not slots:
        raise SystemExit("所有设备都连接失败。")

    # 第 6 版：触摸重采样会让“这一帧取到的手指位置”跟各台的帧节拍有关，新建实例时默认关掉。
    # 这里只检查并提示，不影响运行。
    args.warnings = []
    on = check_resampling(adb, [s.serial for s in slots])
    if on:
        log("这些实例没有关闭触摸重采样（ro.input.resampling），偏差可能偏大：", ", ".join(on))
        args.warnings.append(f"{len(on)} 台实例没关闭触摸重采样，偏差可能偏大。"
                             "用第 6 版脚本重建实例即可关闭（见说明文档）。")
    if getattr(args, "trace", False) and args.backend == "msync":
        log("已开启注入记录：每台设备的 /data/local/tmp/msync-trace-*.txt")

    main_slot = next((s for s in slots if s.serial == args.main), slots[0])
    preview_factory = None
    if args.preview == "video":
        try:
            from preview import VideoPreview, H264Decoder
            H264Decoder()  # 先确认 PyAV 可用
            preview_factory = lambda: VideoPreview(adb, main_slot.serial, server, version,  # noqa: E731
                                                   args.max_size, args.bit_rate, args.max_fps).start()
        except ImportError:
            log("没有安装 PyAV（pip install av），改用截图预览")
            args.preview = "screencap"
    if args.preview == "screencap":
        from preview import ScreencapPreview
        preview_factory = lambda: ScreencapPreview(adb, main_slot.serial).start()  # noqa: E731
    preview = None
    if preview_factory:
        try:
            preview = preview_factory()
        except Exception as e:
            log("预览启动失败：", e)

    b = Broadcaster(slots)
    args.url_opener = make_url_opener(adb)
    monitor = HealthMonitor(adb, slots, interval=args.health_interval)
    monitor.start()
    return b, preview, main_slot.size, monitor, preview_factory, main_slot.serial


def make_url_opener(adb):
    """第 7 版：返回 fn(serials, url)，几台同时打开网址，返回给界面看的一句话。"""
    def opener(serials, url):
        import browser as BR
        res = BR.open_on_all(adb, serials, url, "auto", log=lambda t: log(t))
        bad = {s: e for s, (_, e) in res.items() if e}
        if not bad:
            return f"{len(res)} 台都已打开"
        first = next(iter(bad.values()))
        return f"{len(res) - len(bad)} 台已打开，{len(bad)} 台没打开：{first}"
    return opener


def main(argv=None):
    args = parse_args(argv)
    QtCore, QtGui, QtWidgets = _qt()
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    try:  # 第 8 版：标准按钮显示中文
        tr = QtCore.QTranslator(qapp)
        if tr.load("qtbase_zh_CN", QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.TranslationsPath)):
            qapp.installTranslator(tr)
    except Exception:
        pass
    try:
        b, preview, main_size, monitor, preview_factory, main_serial = build(args)
    except SystemExit as e:
        QtWidgets.QMessageBox.critical(None, "一控多原型", str(e))
        raise
    app = App(b, preview, main_size, args.height, args.wheel, monitor, preview_factory, main_serial,
              args.release, args.takeover_ms, getattr(args, "warnings", ()),
              getattr(args, "url_opener", None))
    qapp.aboutToQuit.connect(app.close)
    qapp.exec()


if __name__ == "__main__":
    main()
