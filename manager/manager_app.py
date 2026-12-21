"""多开管理界面（PySide6）：启停实例、网格看画面、打开一控多、批量跑脚本。

运行（Windows，项目根目录下）：
  pip install -r requirements.txt
  python manager\\manager_app.py --scrcpy-dir C:\\tools\\scrcpy-win64-v5.1

界面分三块：
  左边  实例列表：勾选要操作的实例；启动、停止、重启、连接 adb
  右边  三个标签页：
        画面    所有勾选实例的缩略图，每隔几秒截一次图；双击某台打开它的 scrcpy 窗口单独操作
        一控多  选主控实例和选项，打开一控多窗口（就是 sync/sync_app.py）
        脚本    选脚本，在勾选的实例上同时运行，每台一个线程，看每台的状态和日志
        浏览器  第 7 版：给所选实例装浏览器，在多台里同时打开同一网址
        环境    第 6 版：检查和一键设置运行环境
"""
import argparse
import os
import shlex
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(PROJECT, "sync"))
sys.path.insert(0, os.path.join(PROJECT, "automation"))

from PySide6.QtCore import QObject, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QImage, QPixmap  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout,  # noqa: E402
                               QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget, QDoubleSpinBox)

from devices import Adb, check_screencap, default_scrcpy_dir, find_scrcpy, pick_default_serials  # noqa: E402
from instances import Instance, InstanceManager  # noqa: E402
from runner import ScriptRunner, DONE, FAILED, NEEDS_USER, RUNNING, STOPPED  # noqa: E402

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
THUMB_W = 180
STATE_TEXT = {"running": "运行中", "exited": "已停止", "created": "已创建", "restarting": "重启中",
              "paused": "已暂停", "dead": "异常", "adb": "adb 设备"}


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="安卓多开管理界面")
    ap.add_argument("--scrcpy-dir", default=default_scrcpy_dir(),
                    help="scrcpy 目录。默认依次找：环境变量 SCRCPY_DIR、首次设置里选的目录、安装目录里的 scrcpy、"
                         "C:\\tools 下最新的 scrcpy-win64-*")
    ap.add_argument("--adb", help="adb 路径，默认用 scrcpy 目录里的")
    ap.add_argument("--count", type=int, default=3, help="默认实例数（界面里可改）")
    ap.add_argument("--thumb-interval", type=float, default=2.0, help="缩略图刷新间隔秒数（默认 2）")
    ap.add_argument("--no-wsl", action="store_true", help="不经过 wsl，直接执行 docker（在 Linux 上用）")
    ap.add_argument("--setup", action="store_true", help="打开后直接到“环境”页检查（安装程序和重启后用）")
    return ap.parse_args(argv)



# 脚本页的示例：标题、文件名、默认参数
EXAMPLES = [
    ("检查环境：打开设置，找到“关于手机”", "example_settings.py", ""),
    ("刷信息流：打开应用，随机停留后上滑", "example_feed_swipe.py", "package=com.android.settings\ntimes=5"),
    ("音乐：安装 QQ音乐，搜同一首歌一起播放", "example_music.py",
     "package=com.tencent.qqmusic\napk=\nsong=晴天 周杰伦\nlisten=30"),
    ("浏览器：几台一起打开同一网址，再一起翻页", "example_browser.py",
     "url=example.com\nbrowser=auto\ninstall=1\nscrolls=3"),
]

def ask_yes_no(parent, title, text):
    """第 8 版（报告 6.2）：确认框的按钮固定写“是 / 否”，和说明文字一致（不随系统语言变成 Yes/No）。"""
    box = QMessageBox(QMessageBox.Question, title, text, parent=parent)
    yes = box.addButton("是", QMessageBox.YesRole)
    box.addButton("否", QMessageBox.NoRole)
    box.setDefaultButton(yes)
    box.exec()
    return box.clickedButton() is yes


def install_translations(app):
    """第 8 版：加载 Qt 自带的中文翻译，文件对话框、右键菜单等标准按钮也显示中文。找不到时照常运行。"""
    try:
        from PySide6.QtCore import QLibraryInfo, QTranslator
        path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        tr = QTranslator(app)
        if tr.load("qtbase_zh_CN", path):
            app.installTranslator(tr)
            return True
    except Exception:
        pass
    return False


def fit_columns(table, min_widths, pad=28):
    """第 4 版报告 6.3：Windows 上 ResizeToContents 算出的宽度偏窄，文字显示成省略号。
    改成：先按内容算宽度，再加上留白，并且不低于每列的最小宽度；最后一列拉伸占满剩余空间。
    每个格子的完整文字也放进鼠标提示里。"""
    hh = table.horizontalHeader()
    table.setTextElideMode(Qt.ElideNone)
    table.resizeColumnsToContents()
    last = table.columnCount() - 1
    for c in range(table.columnCount()):
        if c == last and hh.stretchLastSection():
            continue
        w = max(table.columnWidth(c) + pad, min_widths[c] if c < len(min_widths) else 0)
        table.setColumnWidth(c, w)
    for r in range(table.rowCount()):
        for c in range(table.columnCount()):
            it = table.item(r, c)
            if it is not None and it.text():
                it.setToolTip(it.text())

class Bridge(QObject):
    """工作线程把结果交回界面线程。"""
    task_done = Signal(object, object, object)   # 回调, 结果, 错误
    thumb = Signal(str, object)                   # 序列号, QImage 或错误文字
    script_log = Signal(str, str)
    env_step = Signal(object)                     # 第 6 版：环境页某一步的状态变了
    env_log = Signal(str)
    env_done = Signal(object)
    env_ask = Signal(str)
    script_status = Signal(str, str, str)
    browser_log = Signal(str)                     # 第 7 版：浏览器页日志


class Thumbs(threading.Thread):
    """定时给每台截一次图，缩小后交给界面。截图会占实例一点 CPU，所以默认 2 秒一次。"""

    def __init__(self, adb, bridge, interval):
        super().__init__(daemon=True)
        self.adb = adb
        self.bridge = bridge
        self.interval = interval
        self.serials = []
        self.enabled = True
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.is_set():
            t0 = time.monotonic()
            if self.enabled:
                for s in list(self.serials):
                    if self._stop.is_set():
                        return
                    try:
                        png = subprocess.run([self.adb.exe, "-s", s, "exec-out", "screencap", "-p"],
                                             capture_output=True, timeout=10, creationflags=_NO_WINDOW).stdout
                        problem = check_screencap(png)
                        if problem:
                            raise RuntimeError(problem)
                        img = QImage.fromData(png, "PNG")
                        if img.isNull():
                            raise RuntimeError("没拿到画面")
                        self.bridge.thumb.emit(s, img.scaledToWidth(THUMB_W, Qt.SmoothTransformation))
                    except Exception as e:
                        self.bridge.thumb.emit(s, str(e)[:80])
            self._stop.wait(max(0.2, self.interval - (time.monotonic() - t0)))


class ThumbLabel(QLabel):
    def __init__(self, serial, on_open):
        super().__init__()
        self.serial = serial
        self.on_open = on_open
        self.setFixedSize(THUMB_W, int(THUMB_W * 16 / 9))
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background:#222;color:#aaa;")
        self.setText("等待画面")
        self.setToolTip("双击：打开这台的 scrcpy 窗口单独操作")

    def mouseDoubleClickEvent(self, e):
        self.on_open(self.serial)


class MainWindow(QMainWindow):
    def __init__(self, args, manager=None, adb=None, connect=None, popen=None, start_thumbs=True):
        super().__init__()
        self.args = args
        adb_path, self.server, self.version = find_scrcpy(args.scrcpy_dir)
        self.adb = adb or Adb(args.adb or adb_path)
        os.environ.setdefault("ADBUTILS_ADB_PATH", self.adb.exe)  # uiautomator2 用同一个 adb
        self.mgr = manager or InstanceManager(use_wsl=False if args.no_wsl else None)
        self.connect = connect
        self.popen = popen or (lambda cmd: subprocess.Popen(cmd))
        self.bridge = Bridge()
        self.bridge.task_done.connect(self._on_task_done)
        self.bridge.thumb.connect(self._on_thumb)
        self.bridge.script_log.connect(self._on_script_log)
        self.bridge.script_status.connect(self._on_script_status)
        self.bridge.env_step.connect(self._on_env_step)
        self.bridge.env_log.connect(lambda t: self.env_log.appendPlainText(t))
        self.bridge.env_done.connect(self._on_env_done)
        self.bridge.env_ask.connect(self._on_env_ask)
        self.bridge.browser_log.connect(lambda t: self.browser_log.appendPlainText(t))
        self._env_answer = (threading.Event(), [False])
        self._env_thread = None
        self.instances = []
        self.checked = {}
        self.runner = None
        self.busy = 0
        self.thumb_labels = {}
        self.thumb_texts = {}
        self._gfx_warned = set()

        from version import VERSION
        self.setWindowTitle(f"安卓多开管理 {VERSION}")
        split = QSplitter()
        split.addWidget(self._build_left())
        split.addWidget(self._build_tabs())
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.resize(1100, 720)

        self.thumbs = Thumbs(self.adb, self.bridge, args.thumb_interval)
        if start_thumbs:
            self.thumbs.start()
        self.refresh()
        # 每 10 秒自动刷新一次实例状态（开机中的实例开机后会自动出现在画面和脚本里）
        self._auto = QTimer(self)
        self._auto.timeout.connect(lambda: self.busy == 0 and self.refresh())
        self._auto.start(10000)

    # ================= 左边：实例 =================
    def _build_left(self):
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel("实例数"))
        self.count = QSpinBox()
        self.count.setRange(1, 8)
        self.count.setValue(self.args.count)
        self.count.setToolTip("16 GB 内存建议 3 台，最多 4 台")
        row.addWidget(self.count)
        self.btn_start = QPushButton("启动实例")
        self.btn_start.setToolTip("运行 wsl/start_instances.sh：没有的会新建，已停止的会启动")
        self.btn_start.clicked.connect(self.start_instances)
        row.addWidget(self.btn_start)
        v.addLayout(row)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["实例", "adb 地址", "状态", "安卓"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._on_item_changed)
        v.addWidget(self.table)

        grid = QGridLayout()
        buttons = (("停止所选", self.stop_selected), ("重启所选", self.restart_selected),
                   ("连接 adb", self.connect_adb), ("刷新", self.refresh),
                   ("常用应用……", self.manage_apps), ("WebGL1 兼容模式……", self.toggle_webgl))
        self.op_buttons = []
        for i, (text, fn) in enumerate(buttons):
            b = QPushButton(text)
            b.clicked.connect(fn)
            grid.addWidget(b, i // 2, i % 2)
            self.op_buttons.append(b)
        v.addLayout(grid)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        w.setMinimumWidth(430)
        return w

    def selected(self, running_only=True):
        return [i for i in self.instances if self.checked.get(i.name, True) and (i.running or not running_only)]

    def selected_serials(self):
        return [i.serial for i in self.selected() if i.serial and i.booted is not False]

    def _fill_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.instances))
        for r, inst in enumerate(self.instances):
            name = QTableWidgetItem(inst.name)
            name.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            name.setCheckState(Qt.Checked if self.checked.get(inst.name, True) else Qt.Unchecked)
            self.table.setItem(r, 0, name)
            self.table.setItem(r, 1, QTableWidgetItem(inst.serial or ""))
            self.table.setItem(r, 2, QTableWidgetItem(STATE_TEXT.get(inst.state, inst.state)))
            boot = "" if not inst.running else ("已开机" if inst.booted else "开机中")
            if inst.state == "adb":
                boot = "在线"
            self.table.setItem(r, 3, QTableWidgetItem(boot))
        fit_columns(self.table, [110, 130, 70, 70])
        self.table.blockSignals(False)
        self._sync_device_views()

    def _on_item_changed(self, item):
        if item.column() == 0:
            self.checked[item.text()] = item.checkState() == Qt.Checked
            self._sync_device_views()

    # ---- 后台执行，界面不卡 ----
    def _bg(self, label, fn, done=None):
        self.busy += 1
        self._set_busy(f"{label}……")

        def work():
            try:
                res, err = fn(), None
            except Exception as e:
                res, err = None, e
            self.bridge.task_done.emit((label, done), res, err)
        threading.Thread(target=work, daemon=True).start()

    def _on_task_done(self, key, res, err):
        label, done = key
        self.busy -= 1
        if err is not None:
            self._set_busy(f"{label}失败：{str(err)[-300:]}")
        else:
            self._set_busy(f"{label}完成")
        if done:
            done(res, err)

    def _set_busy(self, text):
        self.status.setText(text)
        on = self.busy == 0
        self.btn_start.setEnabled(on)
        for b in self.op_buttons:
            b.setEnabled(on)

    # ---- 操作 ----
    def refresh(self):
        def fn():
            try:
                return self.mgr.list(), None
            except Exception as e:
                # docker 查不到（比如实例是别的方式开的）：退回到 adb devices 里的设备
                devs = pick_default_serials(self.adb.devices())
                return [Instance(s, "adb", None, True, serial=s) for s in devs], e

        def done(res, err):
            if res is None:
                return
            items, docker_err = res
            self.instances = items
            self._fill_table()
            if docker_err is not None:
                self.status.setText(f"读不到 Docker 实例（{str(docker_err)[-120:]}），改为显示 adb 里的设备")
            if getattr(self, "_apps_after_start", False):
                self._apps_after_start = False
                self.install_presets(auto=True)
        self._bg("刷新", fn, done)

    def start_instances(self):
        n = self.count.value()
        self._bg(f"启动 {n} 个实例（第一次要下载镜像，可能需要几分钟）",
                 lambda: self.mgr.start(n), lambda r, e: (self._after_start(r, e)))

    def _after_start(self, res, err):
        if err is None:
            # 第 10 版（报告 5.3）：连上以后自动补装常用应用
            import apps as A
            self._apps_after_start = bool(A.preset_files()[0])
            self.connect_adb()
        else:
            self.refresh()

    # ---- 第 10 版：常用应用（报告 5.3） ----
    def _running_serials(self):
        return [i.serial for i in self.instances if i.running and i.serial]

    def manage_apps(self):
        import apps as A
        files, missing = A.preset_files()
        if files or missing:
            names = "\n".join(os.path.basename(f) for f in files) or "（没有）"
            gone = ("\n\n找不到的文件：\n" + "\n".join(missing)) if missing else ""
            if not ask_yes_no(self, "常用应用", f"现在的常用应用：\n{names}{gone}\n\n要重新选安装包吗？"
                              "（选“否”就把现在这些装到左边勾选的实例里）"):
                self.install_presets()
                return
        picked, _ = QFileDialog.getOpenFileNames(
            self, "选常用应用的安装包（可多选，例如 Chrome 137 的 APK 和 QQ音乐的 APK）", "",
            "安卓安装包 (*.apk *.apks *.xapk *.apkm *.zip)")
        if not picked:
            return
        try:
            plan = self.BR.plan_install(picked)
        except Exception as e:
            QMessageBox.warning(self, "常用应用", str(e))
            return
        A.save_presets(picked)
        lines = self.BR.describe_plan(plan)
        if ask_yes_no(self, "常用应用", "已记下，以后每次点“启动实例”都会自动补装：\n" + "\n".join(lines)
                      + "\n\n现在就装到左边勾选的实例里吗？"):
            self.install_presets()

    def install_presets(self, auto=False):
        import apps as A
        files, missing = A.preset_files()
        serials = self._running_serials() if auto else self.selected_serials()
        if not files or not serials:
            if not auto:
                QMessageBox.information(self, "常用应用", "没有可装的安装包，或左边没有勾选已开机的实例")
            return
        for f in missing:
            self._blog(f"常用应用找不到：{f}")

        def done(res, err):
            if err is not None or not res:
                return
            for line in A.summarize(res):
                self._blog(line)
            bad = sum(1 for r in res.values() if isinstance(r, Exception)) + sum(
                1 for r in res.values() if not isinstance(r, Exception) for _, e in r if e not in (None, "已装过"))
            self._set_busy("常用应用都装好了，图标在桌面上" if not bad
                           else f"常用应用有 {bad} 处没装上，原因见“浏览器”页日志")
        self._bg(f"给 {len(serials)} 台补装常用应用（几台同时装，进度见“浏览器”页日志）",
                 lambda: A.ensure_apps(self.adb, serials, files, self._blog), done)

    def toggle_webgl(self):
        import apps as A
        from devices import load_config, save_config
        serials = self.selected_serials()
        on_now = str(load_config().get("webgl_compat", "1")) != "0"
        turn_on = ask_yes_no(
            self, "WebGL1 兼容模式",
            f"现在是{'打开' if on_now else '关闭'}的。打开后，实例里的系统 WebView 不再屏蔽 WebGL1，"
            "应用里的 H5 小游戏（例如 QQ音乐直播间的小游戏）能加载。\n\n"
            "选“是”打开，选“否”关闭。会改左边勾选的、正在运行的实例，以后启动实例也照这个设置。"
            "已经打开的应用要关掉重开才生效。")
        save_config(webgl_compat="1" if turn_on else "0")
        if serials:
            self._bg("WebGL1 兼容模式" + ("打开" if turn_on else "关闭"),
                     lambda: A.set_webgl(self.adb, serials, turn_on, self._blog))

    def stop_selected(self):
        names = [i.name for i in self.selected() if i.state != "adb"]
        if not names:
            return
        self._bg("停止 " + "、".join(names), lambda: self.mgr.stop(names), lambda r, e: self.refresh())

    def restart_selected(self):
        names = [i.name for i in self.selected() if i.state != "adb"]
        if not names:
            return
        self._bg("重启 " + "、".join(names), lambda: self.mgr.restart(names), lambda r, e: self.refresh())

    def connect_adb(self):
        serials = [i.serial for i in self.instances if i.state == "running" and i.serial]

        def fn():
            out = []
            for s in serials:
                try:
                    out.append(self.adb.run("connect", s, timeout=10).strip())
                except Exception as e:
                    out.append(f"{s}: {e}")
            return out
        self._bg("连接 adb", fn, lambda r, e: self.refresh())

    # ================= 右边：标签页 =================
    def _build_tabs(self):
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_grid_tab(), "画面")
        self.tabs.addTab(self._build_sync_tab(), "一控多")
        self.tabs.addTab(self._build_script_tab(), "脚本")
        self.tabs.addTab(self._build_browser_tab(), "浏览器")
        self.tabs.addTab(self._build_env_tab(), "环境")
        # 第 7 版（报告 6.5）：按最宽的一页定好最小宽度，切换标签页时主窗口不再变宽
        widest = 0
        for i in range(self.tabs.count()):
            page = self.tabs.widget(i)
            page.ensurePolished()
            if page.layout():
                page.layout().activate()
            widest = max(widest, page.minimumSizeHint().width())
        self.tabs.setMinimumWidth(widest + 8)
        return self.tabs

    # ---- 浏览器（第 7 版）----
    def _build_browser_tab(self):
        import browser as BR
        self.BR = BR
        w = QWidget()
        v = QVBoxLayout(w)
        tip = QLabel("在勾选的实例里同时打开同一个网址。可以一键装“内置浏览器”（基于系统 WebView，也就是 Chromium "
                     "内核）；想用 Google Chrome 要你自己准备 x86_64 的单个 APK 安装包（Chrome 不允许随软件分发；"
                     "最新版 159 在实例上会崩溃，137 实测可用）。打开后程序会盯 12 秒（Houdini 镜像 18 秒）再复查一次，浏览器稳定运行才算打开，崩溃会报出来。"
                     "Chrome 第一次打开要你自己点“Continue / 接受并继续”，可以在一控多窗口里点一次，几台一起完成；"
                     "顶部的“No internet connection”提示可以忽略。")
        tip.setWordWrap(True)
        v.addWidget(tip)
        row = QHBoxLayout()
        row.addWidget(QLabel("网址"))
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("例如 example.com")
        self.url_edit.returnPressed.connect(self.open_url_all)
        row.addWidget(self.url_edit, 1)
        row.addWidget(QLabel("用"))
        self.browser_combo = QComboBox()
        self.browser_combo.addItem("自动（有 Chrome 用 Chrome）", "auto")
        for pkg, name in BR.KNOWN:
            self.browser_combo.addItem(name, pkg)
        row.addWidget(self.browser_combo)
        self.btn_open_url = QPushButton("在所选实例里打开")
        self.btn_open_url.clicked.connect(self.open_url_all)
        row.addWidget(self.btn_open_url)
        v.addLayout(row)
        row2 = QHBoxLayout()
        self.btn_builtin = QPushButton("装内置浏览器")
        self.btn_builtin.clicked.connect(self.install_builtin_browser)
        self.btn_apk = QPushButton("装浏览器安装包……")
        self.btn_apk.setToolTip("可以多选：例如 Chrome 的 apk 和 Trichrome Library 的 apk 一起选；"
                                "也支持 .apks、.xapk 和装着分包的文件夹")
        self.btn_apk.clicked.connect(self.install_browser_apks)
        self.btn_survey = QPushButton("检查各台浏览器")
        self.btn_survey.clicked.connect(self.survey_browsers)
        for b in (self.btn_builtin, self.btn_apk, self.btn_survey):
            row2.addWidget(b)
        row2.addStretch(1)
        v.addLayout(row2)
        self.browser_table = QTableWidget(0, 3)
        self.browser_table.setHorizontalHeaderLabels(["设备", "装了的浏览器", "系统 WebView"])
        self.browser_table.verticalHeader().setVisible(False)
        self.browser_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.browser_table.setMaximumHeight(150)
        v.addWidget(self.browser_table)
        self.browser_log = QPlainTextEdit()
        self.browser_log.setReadOnly(True)
        self.browser_log.setMaximumBlockCount(3000)
        v.addWidget(self.browser_log, 1)
        self.op_buttons += [self.btn_open_url, self.btn_builtin, self.btn_apk, self.btn_survey]
        return w

    def _blog(self, text):
        self.bridge.browser_log.emit(time.strftime("%H:%M:%S ") + text)

    def _browser_targets(self):
        serials = self.selected_serials()
        if not serials:
            QMessageBox.information(self, "浏览器", "左边没有勾选已开机的实例")
        return serials

    def open_url_all(self):
        serials = self._browser_targets()
        if not serials:
            return
        try:
            url = self.BR.normalize_url(self.url_edit.text())
        except ValueError as e:
            QMessageBox.warning(self, "网址", str(e))
            return
        self.url_edit.setText(url)
        wanted = self.browser_combo.currentData()
        self._bg("打开网址", lambda: self.BR.open_on_all(self.adb, serials, url, wanted, self._blog),
                 self._after_open_url)

    def _after_open_url(self, res, err):
        if err is None and res:
            bad = [s for s, (_, e) in res.items() if e]
            if bad:
                self._set_busy(f"{len(res) - len(bad)} 台已打开，{len(bad)} 台没打开（原因见浏览器页日志）")
            else:
                self._set_busy(f"{len(res)} 台都已打开")
            self.survey_browsers()

    def install_builtin_browser(self):
        serials = self._browser_targets()
        if serials:
            self._install_plan(serials, self.BR.builtin_plan)

    def install_browser_apks(self):
        serials = self._browser_targets()
        if not serials:
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选浏览器安装包（可多选）", "",
                                                "安卓安装包 (*.apk *.apks *.xapk *.apkm *.zip)")
        if not files:
            return
        try:
            plan = self.BR.plan_install(files)
        except Exception as e:
            QMessageBox.warning(self, "安装包", str(e))
            return
        lines = self.BR.describe_plan(plan)
        if not ask_yes_no(self, "安装浏览器", f"要在 {len(serials)} 台上安装：\n" + "\n".join(lines) + "\n\n继续吗？"):
            return
        self._install_plan(serials, lambda: plan)

    def _install_plan(self, serials, make_plan):
        def fn():
            plan = make_plan()
            for line in self.BR.describe_plan(plan):
                self._blog(line)
            return self.BR.install_all(self.adb, serials, plan, self._blog)

        def done(res, err):
            if err is not None or not res:
                return
            bad = 0
            for s, r in res.items():
                if isinstance(r, Exception):
                    bad += 1
                    self._blog(f"[{s}] 安装出错：{r}")
                    continue
                for pkg, why in r:
                    if why:
                        bad += 1
                        self._blog(f"[{s}] {self.BR.display_name(pkg)} 没装上：{why}")
            self._set_busy("浏览器安装完成" if not bad else f"浏览器安装有 {bad} 处没成功，原因见浏览器页日志")
            self.survey_browsers()
        self._bg("安装浏览器", fn, done)

    def survey_browsers(self):
        serials = self.selected_serials()
        if not serials:
            return
        self._bg("检查浏览器", lambda: self.BR.survey(self.adb, serials), self._fill_browser_table)

    def _fill_browser_table(self, res, err):
        if err is not None or res is None:
            return
        self.browser_table.setRowCount(len(res))
        for r, (s, info) in enumerate(res.items()):
            self.browser_table.setItem(r, 0, QTableWidgetItem(s))
            if isinstance(info, Exception):
                self.browser_table.setItem(r, 1, QTableWidgetItem(f"查不到：{info}"))
                self.browser_table.setItem(r, 2, QTableWidgetItem(""))
                continue
            names = "、".join(self.BR.display_name(p) for p in info["browsers"]) or "没有"
            self.browser_table.setItem(r, 1, QTableWidgetItem(names))
            self.browser_table.setItem(r, 2, QTableWidgetItem(info["webview"] or "读不到"))
        fit_columns(self.browser_table, [130, 160, 160])

    # ---- 环境（第 6 版：首次设置）----
    def _build_env_tab(self):
        import envsetup as E
        self.E = E
        w = QWidget()
        v = QVBoxLayout(w)
        tip = QLabel("第一次使用时在这里一键设置运行环境。打开电脑的虚拟化功能（BIOS）只能你自己做；"
                     "安装 WSL 会弹出“是否允许更改”的窗口，装完要重启一次电脑，重启后回到这里接着点“一键设置”。")
        tip.setWordWrap(True)
        v.addWidget(tip)
        self.env_table = QTableWidget(0, 3)
        self.env_table.setHorizontalHeaderLabels(["步骤", "状态", "说明"])
        self.env_table.verticalHeader().setVisible(False)
        self.env_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.env_table.setWordWrap(True)
        v.addWidget(self.env_table, 1)
        row = QHBoxLayout()
        self.btn_env_check = QPushButton("重新检查")
        self.btn_env_check.clicked.connect(lambda: self.run_env(False))
        self.btn_env_run = QPushButton("一键设置")
        self.btn_env_run.clicked.connect(lambda: self.run_env(True))
        btn_dir = QPushButton("选 scrcpy 目录")
        btn_dir.clicked.connect(self.pick_scrcpy_dir)
        # 第 8 版：一键导出诊断包，出问题时发这一个文件就行
        self.btn_diag = QPushButton("导出诊断包")
        self.btn_diag.setToolTip("把环境检查结果、设备信息、看护日志和脚本失败留档打成一个 zip，用户名会被替换掉")
        self.btn_diag.clicked.connect(self.export_diag)
        for b in (self.btn_env_check, self.btn_env_run, btn_dir, self.btn_diag):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.env_log = QPlainTextEdit()
        self.env_log.setReadOnly(True)
        self.env_log.setMaximumHeight(160)
        v.addWidget(self.env_log)
        self.env = E.EnvSetup(log=lambda t: self.bridge.env_log.emit(t), ask=self._env_ask_blocking,
                              count=self.args.count)
        for s in self.env.steps:
            self._on_env_step(s)
        return w

    def _env_ask_blocking(self, question):
        """工作线程里调用：让界面线程弹窗确认，等结果。"""
        ev, ans = self._env_answer
        ev.clear()
        self.bridge.env_ask.emit(question)
        ev.wait()
        return ans[0]

    def _on_env_ask(self, question):
        ev, ans = self._env_answer
        ans[0] = ask_yes_no(self, "环境设置", question)
        ev.set()

    def _on_env_step(self, step):
        rows = {s.key: i for i, s in enumerate(self.env.steps)} if hasattr(self, "env") else {}
        if self.env_table.rowCount() < len(rows):
            self.env_table.setRowCount(len(rows))
        r = rows.get(step.key)
        if r is None:
            return
        for c, text in enumerate((step.title, self.E.STATE_TEXT[step.state], step.detail)):
            self.env_table.setItem(r, c, QTableWidgetItem(text))
        color = {self.E.OK: Qt.darkGreen, self.E.FAIL: Qt.red, self.E.REBOOT: Qt.darkYellow,
                 self.E.USER: Qt.darkYellow}.get(step.state)
        if color is not None:
            self.env_table.item(r, 1).setForeground(color)
        self.env_table.resizeRowsToContents()

    def run_env(self, do_setup):
        if self._env_thread and self._env_thread.is_alive():
            return
        self.btn_env_run.setEnabled(False)
        self.btn_env_check.setEnabled(False)
        self.env.cfg = self.E.load_config()

        def work():
            try:
                if do_setup:
                    ok = self.env.run_all(on_step=self.bridge.env_step.emit)
                else:
                    self.env.check_all(on_step=self.bridge.env_step.emit)
                    ok = all(s.state == self.E.OK for s in self.env.steps if s.key != "scrcpy")
            except Exception as e:
                self.bridge.env_log.emit(f"出错：{e}")
                ok = False
            self.bridge.env_done.emit(ok)
        self._env_thread = threading.Thread(target=work, daemon=True)
        self._env_thread.start()

    def _on_env_done(self, ok):
        self.btn_env_run.setEnabled(True)
        self.btn_env_check.setEnabled(True)
        if ok:
            self.env_log.appendPlainText("环境已就绪。")
            new = self.E.default_scrcpy_dir()
            if new != self.args.scrcpy_dir:
                self.args.scrcpy_dir = new
            self.refresh()
        reboot = any(s.state == self.E.REBOOT for s in self.env.steps)
        if reboot:
            QMessageBox.information(self, "环境设置", "WSL 已安装，需要重启电脑。重启后打开本程序，到“环境”页再点“一键设置”。")

    def export_diag(self, out_path=None):
        import diag
        from devices import load_config
        out = out_path or diag.default_out_path()
        cfg = load_config()
        wsl = diag.wsl_runner(cfg.get("wsl_distro", ""), cfg.get("wsl_user", "root")) \
            if sys.platform == "win32" else None
        env = self.E.EnvSetup(log=lambda t: None)

        def done(res, err):
            if err is None:
                self.env_log.appendPlainText(f"诊断包已生成：{res}")
                if sys.platform == "win32":
                    subprocess.Popen(["explorer", "/select,", res])
            else:
                self.env_log.appendPlainText(f"诊断包没生成：{err}")
        self._bg("导出诊断包", lambda: diag.build(out, env=env, adb=self.adb, wsl_run=wsl,
                                                  log=lambda t: None), done)

    def pick_scrcpy_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选 scrcpy 的解压目录（里面有 scrcpy.exe 和 scrcpy-server）")
        if not d:
            return
        try:
            self.env.set_scrcpy_dir(d)
        except ValueError as e:
            QMessageBox.warning(self, "scrcpy", str(e))
            return
        self.args.scrcpy_dir = d
        self._on_env_step(self.env.by_key["scrcpy"])
        self.env_log.appendPlainText(f"已记住 scrcpy 目录：{d}（重新打开本程序后生效）")

    # ---- 画面 ----
    def _build_grid_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        self.thumb_on = QCheckBox("自动刷新画面")
        self.thumb_on.setChecked(True)
        self.thumb_on.toggled.connect(lambda on: setattr(self.thumbs, "enabled", on))
        row.addWidget(self.thumb_on)
        row.addWidget(QLabel("间隔（秒）"))
        self.thumb_interval = QDoubleSpinBox()
        self.thumb_interval.setRange(0.5, 30)
        self.thumb_interval.setValue(self.args.thumb_interval)
        self.thumb_interval.valueChanged.connect(lambda x: setattr(self.thumbs, "interval", x))
        row.addWidget(self.thumb_interval)
        row.addStretch(1)
        row.addWidget(QLabel("双击画面可单独操作那一台"))
        v.addLayout(row)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.grid_host)
        v.addWidget(scroll)
        return w

    def _sync_device_views(self):
        serials = self.selected_serials()
        self.thumbs.serials = serials
        for s in list(self.thumb_labels):
            if s not in serials:
                box = self.thumb_labels.pop(s).parentWidget()
                self.thumb_texts.pop(s, None)
                box.setParent(None)
        cols = 4
        for idx, s in enumerate(serials):
            if s not in self.thumb_labels:
                box = QWidget()
                bv = QVBoxLayout(box)
                bv.setContentsMargins(2, 2, 2, 2)
                lab = ThumbLabel(s, self.open_scrcpy)
                cap = QLabel(s)
                cap.setAlignment(Qt.AlignCenter)
                cap.setWordWrap(True)
                cap.setMaximumWidth(THUMB_W + 20)
                bv.addWidget(lab)
                bv.addWidget(cap)
                self.thumb_labels[s] = lab
                self.thumb_texts[s] = cap
            box = self.thumb_labels[s].parentWidget()
            self.grid.addWidget(box, idx // cols, idx % cols)
        # 一控多和脚本页的设备列表也跟着更新
        self.main_combo.blockSignals(True)
        cur = self.main_combo.currentText()
        self.main_combo.clear()
        self.main_combo.addItems(serials)
        if cur in serials:
            self.main_combo.setCurrentText(cur)
        self.main_combo.blockSignals(False)
        self.sync_info.setText(f"将同步 {len(serials)} 台：" + ("、".join(serials) if serials else "（没有可用实例）"))
        self.script_targets.setText(f"将在 {len(serials)} 台上运行")

    def _on_thumb(self, serial, img):
        lab = self.thumb_labels.get(serial)
        if lab is None:
            return
        if isinstance(img, QImage):
            lab.setPixmap(QPixmap.fromImage(img))
            self.thumb_texts[serial].setText(serial)
            self._gfx_warned.discard(serial)
        else:
            lab.setPixmap(QPixmap())
            lab.setText("画面异常" if "重启" in img else "没有画面")
            self.thumb_texts[serial].setText(f"{serial}\n{img}")
            if "重启" in img and serial not in self._gfx_warned:
                self._gfx_warned.add(serial)
                self.status.setText(f"{serial}：{img}")

    def open_scrcpy(self, serial):
        exe = os.path.join(self.args.scrcpy_dir, "scrcpy.exe" if sys.platform == "win32" else "scrcpy")
        cmd = [exe, "-s", serial, "--max-size", "540", "--video-bit-rate", "1M", "--max-fps", "20",
               "--video-codec", "h264", "--no-audio", "--window-title", serial]
        self._launch(cmd, "scrcpy")

    def _launch(self, cmd, what):
        try:
            self.popen(cmd)
            self.status.setText(f"已打开{what}：" + " ".join(shlex.quote(c) for c in cmd[1:4]) + " ……")
            self.last_launch = cmd
        except Exception as e:
            QMessageBox.warning(self, "打开失败", f"打开{what}失败：{e}")

    # ---- 一控多 ----
    def _build_sync_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        box = QGroupBox("一个鼠标同时操作所有勾选的实例")
        f = QFormLayout(box)
        self.main_combo = QComboBox()
        self.main_combo.setToolTip("一控多窗口里显示这台的画面。它要给预览编码，比别的忙一点")
        f.addRow("主控实例", self.main_combo)
        self.preview_combo = QComboBox()
        self.preview_combo.addItems(["video", "screencap", "none"])
        self.preview_combo.setToolTip("video 流畅；screencap 慢但省资源；none 不显示画面，各台最一致")
        f.addRow("预览方式", self.preview_combo)
        self.wheel_combo = QComboBox()
        self.wheel_combo.addItems(["swipe", "scroll"])
        self.wheel_combo.setToolTip("swipe：滚轮模拟手指拖动（各台一致）；scroll：发滚轮事件")
        f.addRow("滚轮", self.wheel_combo)
        self.release_combo = QComboBox()
        self.release_combo.addItems(["auto", "steady", "natural"])
        self.release_combo.setToolTip("auto：停住再松手时先停稳；steady：总是停稳；natural：直接松手，保留惯性")
        f.addRow("松手", self.release_combo)
        self.backend_combo = QComboBox()
        self.backend_combo.addItems(["msync", "scrcpy", "adb"])
        self.backend_combo.setToolTip("msync：第 5 版的注入服务，按电脑的发送时间统一注入，各台最一致（推荐）；"
                                      "scrcpy：第 4 版的方式，用来对比；adb：最慢，兼容性最好")
        f.addRow("发送方式", self.backend_combo)
        self.buffer_spin = QSpinBox()
        self.buffer_spin.setRange(0, 500)
        self.buffer_spin.setValue(50)
        self.buffer_spin.setSuffix(" 毫秒")
        self.buffer_spin.setToolTip("只对 msync 有效。操作统一晚这么久生效，换来各台节奏一致。实例很忙时可以加到 100")
        f.addRow("缓冲", self.buffer_spin)
        v.addWidget(box)
        self.sync_info = QLabel("")
        self.sync_info.setWordWrap(True)
        v.addWidget(self.sync_info)
        b = QPushButton("打开一控多窗口")
        b.clicked.connect(self.open_sync)
        v.addWidget(b)
        b2 = QPushButton("每台单独打开 scrcpy 窗口（不同步）")
        b2.clicked.connect(lambda: [self.open_scrcpy(s) for s in self.selected_serials()])
        v.addWidget(b2)
        tip = QLabel("一控多窗口是单独的程序，关掉它不影响这里。切换同步的实例：在左边勾选后重新打开。")
        tip.setWordWrap(True)
        v.addWidget(tip)
        v.addStretch(1)
        return w

    def sync_command(self):
        serials = self.selected_serials()
        if not serials:
            return None
        main = self.main_combo.currentText() or serials[0]
        cmd = [sys.executable, *subprocess._args_from_interpreter_flags(),  # 安装版带 -E -s -X utf8
               os.path.join(PROJECT, "sync", "sync_app.py"),
               "--scrcpy-dir", self.args.scrcpy_dir, "--adb", self.adb.exe,
               "--serials", ",".join(serials), "--main", main,
               "--preview", self.preview_combo.currentText(),
               "--wheel", self.wheel_combo.currentText(),
               "--release", self.release_combo.currentText(),
               "--backend", self.backend_combo.currentText()]
        if self.backend_combo.currentText() == "msync":
            cmd += ["--buffer-ms", str(self.buffer_spin.value())]
        return cmd

    def open_sync(self):
        cmd = self.sync_command()
        if not cmd:
            QMessageBox.information(self, "一控多", "没有勾选运行中、已开机的实例。")
            return
        self._launch(cmd, "一控多窗口")

    # ---- 脚本 ----
    def _pick_example(self, i):
        _, name, params = EXAMPLES[i]
        self.script_path.setText(os.path.join(PROJECT, "automation", "scripts", name))
        self.params.setPlainText(params)

    def _build_script_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        self.script_path = QLineEdit(os.path.join(PROJECT, "automation", "scripts", "example_settings.py"))
        row.addWidget(QLabel("脚本"))
        row.addWidget(self.script_path, 1)
        pick = QPushButton("选择……")
        pick.clicked.connect(self._pick_script)
        row.addWidget(pick)
        v.addLayout(row)
        row0 = QHBoxLayout()
        row0.addWidget(QLabel("示例"))
        self.example_combo = QComboBox()
        for title, _, _ in EXAMPLES:
            self.example_combo.addItem(title)
        self.example_combo.setToolTip("选一个示例会填好脚本路径和参数，参数可以再改")
        self.example_combo.activated.connect(self._pick_example)
        row0.addWidget(self.example_combo, 1)
        v.addLayout(row0)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("同时运行"))
        self.parallel = QSpinBox()
        self.parallel.setRange(0, 8)
        self.parallel.setValue(0)
        self.parallel.setSpecialValueText("全部")
        row2.addWidget(self.parallel)
        row2.addWidget(QLabel("台，每台跑"))
        self.repeat = QSpinBox()
        self.repeat.setRange(1, 9999)
        row2.addWidget(self.repeat)
        row2.addWidget(QLabel("轮"))
        # 第 6 版（报告 6.3）：按时间跑，可选到点立即停
        row2.addWidget(QLabel("或按时间"))
        self.minutes = QSpinBox()
        self.minutes.setRange(0, 24 * 60)
        self.minutes.setSpecialValueText("不用")
        self.minutes.setSuffix(" 分钟")
        self.minutes.setToolTip("大于 0 时一直重复到这么多分钟（稳定性测试用），不看轮数")
        row2.addWidget(self.minutes)
        self.hard_stop = QCheckBox("到点立即停")
        self.hard_stop.setToolTip("不勾：到点后跑完当前这一轮再停，实际用时会多一轮左右。\n"
                                  "勾上：到点后在脚本下一次等待时停下，当前这一步会做完，算完成。")
        row2.addWidget(self.hard_stop)
        row2.addStretch(1)
        self.script_targets = QLabel("")
        row2.addWidget(self.script_targets)
        v.addLayout(row2)
        self.params = QPlainTextEdit()
        self.params.setPlaceholderText("脚本参数，每行一个，例如：\npackage=com.android.settings\ntimes=5")
        self.params.setMaximumHeight(70)
        v.addWidget(self.params)
        row3 = QHBoxLayout()
        self.btn_run = QPushButton("开始运行")
        self.btn_run.clicked.connect(self.run_script)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_script)
        row3.addWidget(self.btn_run)
        row3.addWidget(self.btn_stop)
        # 第 8 版：出错或“需要你操作”时自动保存截图、界面结构和系统日志，这里打开那个文件夹
        self.btn_evidence = QPushButton("打开现场留档")
        self.btn_evidence.setToolTip("某台出错或“需要你操作”时，程序会自动保存那台的截图、界面结构和系统日志")
        self.btn_evidence.clicked.connect(self.open_evidence)
        row3.addWidget(self.btn_evidence)
        row3.addStretch(1)
        v.addLayout(row3)
        self.run_table = QTableWidget(0, 4)
        self.run_table.setHorizontalHeaderLabels(["设备", "状态", "完成轮数", "错误"])
        self.run_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.run_table.horizontalHeader().setStretchLastSection(True)
        self.run_table.verticalHeader().setVisible(False)
        self.run_table.setMaximumHeight(160)
        v.addWidget(self.run_table)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        v.addWidget(self.log, 1)
        return w

    def evidence_folder(self):
        from runner import default_evidence_root
        folder = getattr(self.runner, "_run_folder", None) if self.runner else None
        if folder and os.path.isdir(folder):
            return folder
        return default_evidence_root()

    def open_evidence(self):
        folder = self.evidence_folder()
        os.makedirs(folder, exist_ok=True)
        self.log.appendPlainText(f"现场留档在：{folder}")
        if sys.platform == "win32":
            os.startfile(folder)  # noqa: S606  用资源管理器打开

    def _pick_script(self):
        p, _ = QFileDialog.getOpenFileName(self, "选择脚本", os.path.dirname(self.script_path.text()),
                                           "Python 脚本 (*.py)")
        if p:
            self.script_path.setText(p)

    def run_script(self):
        serials = self.selected_serials()
        if not serials:
            QMessageBox.information(self, "脚本", "没有勾选运行中、已开机的实例。")
            return
        params = {}
        for line in self.params.toPlainText().splitlines():
            if "=" in line:
                k, val = line.split("=", 1)
                params[k.strip()] = val.strip()
        try:
            self.runner = ScriptRunner(self.script_path.text(), serials, parallel=self.parallel.value(),
                                       repeat=self.repeat.value(), params=params, connect=self.connect,
                                       minutes=self.minutes.value(), hard_stop=self.hard_stop.isChecked(),
                                       on_log=lambda s, t: self.bridge.script_log.emit(s, t),
                                       on_status=lambda s, r: self.bridge.script_status.emit(
                                           s, r.status, f"{r.rounds_done}\t{r.error}"))
        except Exception as e:
            QMessageBox.warning(self, "脚本", f"载入脚本失败：{e}")
            return
        self.run_rows = {}
        self.run_table.setRowCount(len(serials))
        for r, s in enumerate(serials):
            self.run_rows[s] = r
            for c, text in enumerate((s, "等待中", "0", "")):
                self.run_table.setItem(r, c, QTableWidgetItem(text))
        fit_columns(self.run_table, [130, 90, 70, 120])
        self.log.appendPlainText(f"==== {time.strftime('%H:%M:%S')} 开始运行 "
                                 f"{os.path.basename(self.script_path.text())}，共 {len(serials)} 台")
        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.runner.start()
        self._watch = QTimer(self)
        self._watch.timeout.connect(self._check_finished)
        self._watch.start(300)

    def stop_script(self):
        if self.runner:
            self.runner.stop()
            self.log.appendPlainText("正在停止……")

    def _check_finished(self):
        if self.runner and not self.runner.running:
            self._watch.stop()
            self.btn_run.setEnabled(True)
            self.btn_stop.setEnabled(False)
            s = "，".join(f"{k} {v} 台" for k, v in self.runner.summary().items())
            self.log.appendPlainText(f"==== {time.strftime('%H:%M:%S')} 结束：{s}")

    def _on_script_log(self, serial, text):
        self.log.appendPlainText(f"{time.strftime('%H:%M:%S')} [{serial}] {text}")

    def _on_script_status(self, serial, status, extra):
        r = self.run_rows.get(serial)
        if r is None:
            return
        rounds, err = extra.split("\t", 1)
        self.run_table.setItem(r, 1, QTableWidgetItem(status))
        self.run_table.setItem(r, 2, QTableWidgetItem(rounds))
        self.run_table.setItem(r, 3, QTableWidgetItem(err))
        color = {DONE: Qt.darkGreen, FAILED: Qt.red, RUNNING: Qt.darkBlue, STOPPED: Qt.darkGray,
                 NEEDS_USER: Qt.darkYellow}.get(status)
        if color is not None:
            self.run_table.item(r, 1).setForeground(color)
        fit_columns(self.run_table, [130, 90, 70, 120])

    def closeEvent(self, e):
        self.thumbs.stop()
        if self.runner:
            self.runner.stop()
        super().closeEvent(e)


def main(argv=None):
    args = parse_args(argv)
    app = QApplication(sys.argv[:1])
    install_translations(app)
    w = MainWindow(args)
    w.show()
    import envsetup
    if args.setup or (sys.platform == "win32" and not envsetup.setup_done()):
        # 第一次打开（或安装程序、重启后带 --setup）：直接到环境页并检查
        w.tabs.setCurrentIndex(w.tabs.count() - 1)
        QTimer.singleShot(300, lambda: w.run_env(False))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
