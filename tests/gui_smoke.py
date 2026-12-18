"""界面冒烟测试（第 6 版改为 Qt，不需要显示器）：QT_QPA_PLATFORM=offscreen python tests/gui_smoke.py
用假 adb 开 3 台设备，依次做：一边动一边松手的拖动、停住再松手的拖动、连滚 3 格、模拟一台失联，
检查 3 台收到的操作完全一样（msync 时间戳也一样），拖动起步经过了 TouchShaper 的对齐。
加了 90 秒的看门狗，任何情况下都会退出。"""
import os, sys, tempfile, time, threading
_wd = threading.Timer(90, lambda: (print("gui_smoke: 90 秒还没结束，强制退出", flush=True), os._exit(3))); _wd.daemon = True; _wd.start()
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJ + "/sync")
d = tempfile.mkdtemp()
w = os.path.join(d, "adb")
open(w, "w").write(f'#!/bin/sh\nexec "{sys.executable}" -I "{PROJ}/tests/fake_adb.py" "$@"\n')
os.chmod(w, 0o755)
open(os.path.join(d, "scrcpy-server"), "wb").close()
SER = ["127.0.0.1:5556", "127.0.0.1:5557", "127.0.0.1:5558"]
os.environ.update(FAKE_ADB_DIR=d, FAKE_DEVICES=",".join(SER), FAKE_VERSION="5.1")
os.environ["FAKE_RESAMPLING_127_0_0_1_5558"] = "1"   # 第三台故意没关重采样，检查有提示
from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
import sync_app, scrcpy_proto as P
qapp = QtWidgets.QApplication(sys.argv[:1])
args = sync_app.parse_args(["--scrcpy-dir", d, "--adb", w, "--server", os.path.join(d, "scrcpy-server"),
                            "--version", "5.1", "--trace"] + sys.argv[1:])
b, pv, size, mon, pf, main_serial = sync_app.build(args)
print("warnings:", args.warnings)
os.environ["FAKE_BROWSERS"] = "com.androidmulti.browser"   # 第 7 版：假装每台都装了内置浏览器
app = sync_app.App(b, pv, size, args.height, args.wheel, mon, pf, main_serial, args.release,
                   args.takeover_ms, args.warnings, args.url_opener)
# 第 7 版：一控多窗口里“多台一起打开网址”
app.open_url("example.com")
SENT = []
_orig_touch = b.touch
def _rec_touch(action, fx, fy, *a, **k):
    SENT.append((time.perf_counter(), action, round(fy, 4)))
    return _orig_touch(action, fx, fy, *a, **k)
b.touch = _rec_touch
app.shaper.next = b.touch
after = app.after
H = app.ch
def ny(y):
    return (100 / app.cw, y / H)

def drive():
    print("hint hidden after first frame:", app._hint_hidden, "frames:", pv.frame_count if pv else None)
    # 0) 真正的鼠标点击：检查画面控件把事件交给了 App
    QTest.mouseClick(app.canvas, QtCore.Qt.MouseButton.LeftButton, pos=QtCore.QPoint(50, 50))
    # 1) 一边动一边松手，鼠标事件一批批到达（每 40 毫秒来 4 个）
    SENT.clear()
    app.on_down(ny(100))
    ys = list(range(110, 400, 10))
    def burst(k):
        for y in ys[k:k + 4]:
            app.on_move(ny(y))
        if k + 4 < len(ys):
            after(40, lambda: burst(k + 4))
        else:
            app.on_up(ny(400))
            after(400, report1)
    burst(0)
def report1():
    moves = [t for t, a, _ in SENT if a == P.ACTION_MOVE]
    gaps = [round((t2 - t1) * 1000) for t1, t2 in zip(moves, moves[1:])]
    print("drag 1 move gaps ms:", gaps)
    print("drag 1 first move y:", next(y for _, a, y in SENT if a == P.ACTION_MOVE), "takeovers:", app.shaper.takeovers)
    drag_stop()
def drag_stop():
    # 2) 拖到一半停住 300 毫秒再松手：应先停稳再抬起
    app.on_down(ny(500))
    for y in range(490, 300, -10):
        app.on_move(ny(y))
    after(300, lambda: app.on_up(ny(310)))
    after(1200, wheel)
def wheel():
    # 3) 连滚 3 格，每格间隔 0.3 秒：应是一次连续拖动（只按下一次）
    for k in range(3):
        after(k * 300, lambda: app.wheel_notch((0.3, 0.5), -1))
    after(3000, dead)
def dead():
    global w_before
    w_before = app.win.width()
    s3 = b.slots[2]
    s3.state, s3.reason = "dead", "控制连接已断开，这是一段很长很长的原因文字用来测试窗口会不会变宽"
    after(1500, shot)
def shot():
    print("window width before/after dead:", w_before, app.win.width(), "stat:", repr(app.stat.text()))
    print("state label:", app.state_labels[SER[2]].text(), "| tip:", app.state_labels[SER[2]].toolTip()[:20])
    try:
        app.win.grab().save(os.path.join(os.path.dirname(os.path.abspath(__file__)), "gui_shot.png"))
        print("screenshot saved")
    except Exception as e:
        print("截图失败：", e)
    b.slots[2].state = "ok"
    after(200, app.close)
    after(400, qapp.quit)
after(2500, drive)
qapp.exec()
time.sleep(0.5)
import msync_proto as M
_am = [os.path.join(d, s.replace(":", "_") + ".am.txt") for s in SER]
print("url opened on all devices:", all(os.path.exists(p) and "https://example.com" in open(p).read() for p in _am),
      "| label:", app.url_state.text())
if args.backend != "msync":
    # 第 7 版（报告 6.3）：scrcpy / adb 方式不会产生 msync 记录，改为检查 scrcpy 控制通道收到的数据
    sizes = {}
    for s in SER:
        path = os.path.join(d, s.replace(":", "_") + ".bin")
        sizes[s] = os.path.getsize(path) if os.path.exists(path) else 0
    print("scrcpy control bytes per device:", sizes)
    print("control data identical on all devices:",
          len(set(open(os.path.join(d, s.replace(":", "_") + ".bin"), "rb").read() for s in SER
                  if sizes[s])) == 1 and all(sizes.values()))
    print("preview frames", pv.frame_count if pv else None, pv.error if pv else None)
    sys.stdout.flush()
    os._exit(0 if all(sizes.values()) else 1)
ALL_T = []
for s in SER:
    tag = s.replace(":", "_")
    data = open(os.path.join(d, tag + ".msync.bin"), "rb").read()
    msgs = [m for m in M.decode_messages(data) if m[0] == M.MSG_TOUCH]
    acts = [m[1] for m in msgs]
    ys = [m[3] for m in msgs]
    ALL_T.append([(m[1], m[2], m[3], m[-1]) for m in msgs])
    downs = [i for i, a in enumerate(acts) if a == 0]
    ups = [i for i, a in enumerate(acts) if a == 1]
    print(s, "gestures", len(downs), "ups", len(ups), "trace arg:", open(os.path.join(d, tag + ".msync.args")).read().split()[1][-30:])
    for g, (i, j) in enumerate(zip(downs, ups)):
        print(f"   gesture {g+1}: y {ys[i]} -> {ys[j]}  moves {acts[i:j].count(2)}  last ys {ys[max(i,j-3):j+1]}")
print("preview frames", pv.frame_count if pv else None, pv.error if pv else None)
print("msync messages identical on all devices:", all(t == ALL_T[0] for t in ALL_T), "count", len(ALL_T[0]))
sys.stdout.flush()
os._exit(0)
