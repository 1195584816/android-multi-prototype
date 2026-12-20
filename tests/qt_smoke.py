"""管理界面冒烟测试（不用显示器）：
  QT_QPA_PLATFORM=offscreen python tests/qt_smoke.py
用假 adb、假 docker、假 uiautomator2 设备，把管理界面的主要按钮都走一遍。"""
import os
import sys
import tempfile
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="am-test-")  # 第 8 版：失败留档写到临时目录
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJ, "tests"))
sys.path.insert(0, os.path.join(PROJ, "manager"))

d = tempfile.mkdtemp()
w = os.path.join(d, "adb")
open(w, "w").write(f'#!/bin/sh\nexec "{sys.executable}" -I "{PROJ}/tests/fake_adb.py" "$@"\n')
os.chmod(w, 0o755)
SER = ["127.0.0.1:5556", "127.0.0.1:5557"]
os.environ.update(FAKE_ADB_DIR=d, FAKE_DEVICES=",".join(SER + ["emulator-5556"]), FAKE_VERSION="5.1")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import manager_app as M  # noqa: E402
from instances import InstanceManager  # noqa: E402
from devices import Adb  # noqa: E402
from test_v4 import FakeExec, FakeU2  # noqa: E402
import runner as R  # noqa: E402

app = QApplication([])
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("通过 " if ok else "失败 ") + name + (f"：{detail}" if detail else ""), flush=True)


def wait_until(cond, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


launched = []
ex = FakeExec()
args = M.parse_args(["--scrcpy-dir", d, "--adb", w, "--thumb-interval", "0.5", "--no-wsl"])
win = M.MainWindow(args, manager=InstanceManager(exec_fn=ex, use_wsl=False), adb=Adb(w),
                   connect=lambda s: FakeU2(s), popen=launched.append)
win.show()

# 1) 刷新：3 个实例（第 3 个已停止），只有 2 台进画面
check("读出实例列表", wait_until(lambda: win.table.rowCount() == 3),
      [win.table.item(r, 2).text() for r in range(win.table.rowCount())])


def no_elided(table):
    """第 4 版报告 6.3：每一格的列宽都放得下文字，不会出现省略号。"""
    fm = table.fontMetrics()
    bad = []
    for r in range(table.rowCount()):
        for c in range(table.columnCount()):
            it = table.item(r, c)
            if it and it.text() and fm.horizontalAdvance(it.text()) + 8 > table.columnWidth(c):
                bad.append((it.text(), table.columnWidth(c)))
    return bad


bad = no_elided(win.table)
check("实例表格的列宽放得下文字", not bad, str(bad or [win.table.columnWidth(c) for c in range(4)]))
check("只有运行中的实例进画面", sorted(win.thumb_labels) == SER, str(sorted(win.thumb_labels)))
check("缩略图收到画面", wait_until(lambda: all(not l.pixmap().isNull() for l in win.thumb_labels.values())))

# 2) 取消勾选第 2 台
win.table.item(1, 0).setCheckState(Qt.Unchecked)
check("取消勾选后画面里少一台", list(win.thumb_labels) == SER[:1], str(list(win.thumb_labels)))
win.table.item(1, 0).setCheckState(Qt.Checked)

# 3) 一控多：打开窗口的命令
win.preview_combo.setCurrentText("none")
win.main_combo.setCurrentText(SER[1])
win.open_sync()
cmd = launched[-1]
check("一控多命令带上勾选的设备和选项",
      cmd[cmd.index("--serials") + 1] == ",".join(SER) and cmd[cmd.index("--main") + 1] == SER[1]
      and cmd[cmd.index("--preview") + 1] == "none" and any(c.endswith("sync_app.py") for c in cmd[1:6])
      and cmd[cmd.index("--backend") + 1] == "msync" and cmd[cmd.index("--buffer-ms") + 1] == "50", " ".join(cmd[2:]))
win.thumb_labels[SER[0]].mouseDoubleClickEvent(None)
check("双击缩略图打开 scrcpy", launched[-1][1:3] == ["-s", SER[0]], " ".join(launched[-1][1:3]))

# 4) 停止、重启所选，连接 adb
win.table.item(1, 0).setCheckState(Qt.Unchecked)
win.stop_selected()
wait_until(lambda: win.busy == 0 and ["docker", "stop", "redroid-1"] in ex.calls)
check("停止所选只停勾选的运行中实例", ["docker", "stop", "redroid-1"] in ex.calls)
win.table.item(1, 0).setCheckState(Qt.Checked)
wait_until(lambda: win.busy == 0)
win.restart_selected()
check("重启所选", wait_until(lambda: ["docker", "restart", "redroid-1", "redroid-2"] in ex.calls))
wait_until(lambda: win.busy == 0)
win.connect_adb()
wait_until(lambda: win.busy == 0 and os.path.exists(os.path.join(d, "connects.txt")))
time.sleep(0.3)
conn = open(os.path.join(d, "connects.txt")).read().split()
check("连接 adb 只连运行中的实例", conn == SER, str(conn))

# 5) 跑示例脚本
wait_until(lambda: win.busy == 0)
win.tabs.setCurrentIndex(2)
win.run_script()
ok = wait_until(lambda: win.btn_run.isEnabled(), 20)
statuses = [win.run_table.item(r, 1).text() for r in range(win.run_table.rowCount())]
check("示例脚本在每台都完成", ok and statuses == [R.DONE] * 2, str(statuses))
bad = no_elided(win.run_table)
check("脚本结果表格的列宽放得下文字", not bad, str(bad or [win.run_table.columnWidth(c) for c in range(4)]))
log = win.log.toPlainText()
check("日志里有每台的输出", all(f"[{s}] 回到桌面" in log for s in SER))

# 6) 停止长脚本
p = os.path.join(d, "long.py")
open(p, "w").write("def run(d, ctx):\n    while True:\n        ctx.sleep(1)\n")
win.script_path.setText(p)
win.run_script()
wait_until(lambda: all(win.run_table.item(r, 1).text() == R.RUNNING for r in range(2)), 10)
win.stop_script()
check("点停止后脚本很快结束", wait_until(lambda: win.btn_run.isEnabled(), 5))

# 7) 启动实例按钮
win.count.setValue(2)
win.start_instances()
check("启动实例调用 start_instances.sh",
      wait_until(lambda: any(c[:1] == ["bash"] and c[-1] == "2" and c[1].endswith("start_instances.sh")
                             for c in ex.calls)))
wait_until(lambda: win.busy == 0)

win.tabs.setCurrentIndex(0)
wait_until(lambda: False, 1.2)
shot = os.path.join(PROJ, "tests", "qt_shot.png")
win.grab().save(shot)
for i in (1, 2, 3):  # 另几个标签页也存一张图，方便看排版
    win.tabs.setCurrentIndex(i)
    wait_until(lambda: False, 0.3)
    win.grab().save(shot.replace(".png", f"_{i}.png"))

# 第 7 版（报告 6.5）：切换每个标签页，主窗口宽度不变
w0 = win.width()
widths = []
for i in range(win.tabs.count()):
    win.tabs.setCurrentIndex(i)
    wait_until(lambda: False, 0.2)
    widths.append(win.width())
check("切换标签页时主窗口宽度不变", all(x == w0 for x in widths), f"{w0} -> {widths}")

# 第 7 版：浏览器页。装内置浏览器，再在所选实例里同时打开网址
win.tabs.setCurrentIndex([win.tabs.tabText(i) for i in range(win.tabs.count())].index("浏览器"))
targets = win.selected_serials()
win.install_builtin_browser()
wait_until(lambda: win.busy == 0, 30)


def _lines(serial, kind):
    p = os.path.join(d, serial.replace(":", "_") + "." + kind)
    return open(p).read().split() if os.path.exists(p) else []


check("浏览器页：所选实例都装上内置浏览器",
      bool(targets) and all("am-browser.apk" in _lines(t, "installs.txt") for t in targets), str(targets))
wait_until(lambda: win.busy == 0 and win.browser_table.rowCount() == len(targets), 15)
check("浏览器页：表格显示每台装了内置浏览器",
      all("内置浏览器" in win.browser_table.item(r, 1).text() for r in range(win.browser_table.rowCount())),
      str([win.browser_table.item(r, 1).text() for r in range(win.browser_table.rowCount())]))
win.url_edit.setText("example.com/page")
win.open_url_all()
wait_until(lambda: all(_lines(t, "am.txt") for t in targets), 15)
wait_until(lambda: win.busy == 0, 15)
check("浏览器页：几台同时打开同一网址",
      all("https://example.com/page" in _lines(t, "am.txt") for t in targets) and win.url_edit.text() ==
      "https://example.com/page", win.status.text())

# 第 8 版（报告 6.2）：确认框按钮是“是 / 否”
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402
seen = []


def _answer():
    box = next((w for w in app.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()), None)
    if box is None:
        QTimer.singleShot(50, _answer)
        return
    seen.extend(b.text() for b in box.buttons())
    yes = next(b for b in box.buttons() if b.text() == "是")
    yes.click()


QTimer.singleShot(50, _answer)
ans = M.ask_yes_no(win, "环境设置", "要换成安装包自带的内核吗？")
check("确认框按钮是中文“是 / 否”，点“是”返回是", ans is True and sorted(seen) == ["否", "是"], str(seen))

# 第 8 版：导出诊断包
diag_out = os.path.join(d, "diag.zip")
win.export_diag(diag_out)
wait_until(lambda: win.busy == 0 and os.path.exists(diag_out), 60)
import zipfile  # noqa: E402
ok = os.path.exists(diag_out) and {"summary.txt", "devices.txt"} <= set(zipfile.ZipFile(diag_out).namelist())
check("环境页导出诊断包", ok, win.env_log.toPlainText()[-120:])
check("窗口标题带版本号", __import__("version").VERSION in win.windowTitle(), win.windowTitle())

# 8) 没有 Docker 时退回 adb 设备
ex2 = FakeExec(fail={"docker"})
win2 = M.MainWindow(args, manager=InstanceManager(exec_fn=ex2, use_wsl=False), adb=Adb(w),
                    connect=lambda s: FakeU2(s), popen=launched.append, start_thumbs=False)
check("读不到 Docker 时显示 adb 设备（去掉重复的 emulator）",
      wait_until(lambda: win2.table.rowCount() == 2)
      and [win2.table.item(r, 0).text() for r in range(2)] == SER
      and "读不到 Docker" in win2.status.text(), win2.status.text())

win.close()
win2.close()
print(f"\n共 {len(results)} 项，通过 {sum(results)} 项")
sys.exit(0 if all(results) else 1)
