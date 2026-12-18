"""自动化脚本层：每台实例一个线程，同时跑同一个脚本。

脚本是一个普通的 .py 文件，里面写一个函数：

    def run(d, ctx):
        d.app_start("com.android.settings")
        ctx.sleep(2)
        ctx.log("打开了设置")

  d    uiautomator2 的设备对象（uiautomator2.connect(序列号) 的结果），用法见 uiautomator2 文档
  ctx  本次运行的信息和工具：
       ctx.serial   这台的序列号，例如 127.0.0.1:5556
       ctx.index    第几台（从 0 开始），ctx.total 一共几台
       ctx.round    第几轮（从 0 开始，--repeat 大于 1 时有用）
       ctx.params   启动时传进来的参数（字典）
       ctx.log(...) 写一行日志，会带上设备名
       ctx.sleep(秒) 等待；点了"停止"会立刻结束脚本，所以脚本里请用它代替 time.sleep
       ctx.check()  检查是否已点"停止"，长循环里可以调用
       ctx.stopped  是否已点"停止"
       ctx.wait_all("名字", 超时秒) 等所有还在跑的设备都走到这一步再一起往下（第 5 版，用来同时开始播放）
       raise NeedsUser("说明")  这台需要你手动处理（登录、同意协议等），状态显示“需要你操作”，不算出错

本模块不依赖界面，命令行（run_script.py）和管理界面（manager）都用它。
"""
import importlib.util
import os
import threading
import time
import traceback

WAITING, CONNECTING, RUNNING, DONE, FAILED, STOPPED, NEEDS_USER = (
    "等待中", "连接中", "运行中", "完成", "出错", "已停止", "需要你操作")
FINISHED = (DONE, FAILED, STOPPED, NEEDS_USER)


class Stopped(Exception):
    """点了停止。脚本不用自己处理。"""


class TimeUp(Exception):
    """第 6 版：按时间跑并选了“到点立即停”时，到点后脚本下一次调用 ctx.sleep / ctx.check 就停下，算完成。"""


class NeedsUser(Exception):
    """这一步要你自己来（比如登录账号、同意隐私协议），脚本停在这里，状态显示“需要你操作”。"""


def load_script(path):
    """载入脚本文件，返回其中的 run 函数。"""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"找不到脚本：{path}")
    name = "user_script_" + os.path.splitext(os.path.basename(path))[0].replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, "run", None)
    if not callable(fn):
        raise ValueError(f"脚本 {os.path.basename(path)} 里没有 run(d, ctx) 函数")
    return fn


def default_connect(serial):
    import uiautomator2  # 只在真正运行时才需要
    return uiautomator2.connect(serial)


def default_evidence_root():
    """第 8 版：失败留档的默认位置：Windows 上是 %LOCALAPPDATA%\\AndroidMulti\\runs。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "AndroidMulti", "runs")


class Ctx:
    def __init__(self, runner, serial, index, total, params):
        self._runner = runner
        self.serial = serial
        self.index = index
        self.total = total
        self.params = dict(params or {})
        self.round = 0

    @property
    def stopped(self):
        return self._runner.stop_event.is_set()

    @property
    def time_left(self):
        """按时间跑时还剩多少秒（没有按时间跑时为 None）。脚本可以用它决定要不要开始一个长步骤。"""
        end = self._runner.deadline
        return None if end is None else max(0.0, end - time.monotonic())

    def _time_up(self):
        r = self._runner
        return r.hard_stop and r.deadline is not None and time.monotonic() >= r.deadline

    def check(self):
        if self.stopped:
            raise Stopped()
        if self._time_up():
            raise TimeUp()

    def sleep(self, seconds):
        seconds = max(0.0, float(seconds))
        r = self._runner
        if r.hard_stop and r.deadline is not None:
            left = r.deadline - time.monotonic()
            if left < seconds:
                if r.stop_event.wait(max(0.0, left)):
                    raise Stopped()
                raise TimeUp()
        if r.stop_event.wait(seconds):
            raise Stopped()

    def log(self, *args):
        self._runner._log(self.serial, " ".join(str(a) for a in args))

    def wait_all(self, name, timeout=120):
        """等所有还在运行的设备都到达同一个点。返回 True 表示大家都到了，False 表示等超时了（照样继续）。"""
        return self._runner._wait_all(self, name, timeout)


class DeviceRun:
    """一台设备这次运行的状态，界面直接读这些字段。"""

    def __init__(self, serial):
        self.serial = serial
        self.status = WAITING
        self.error = ""
        self.rounds_done = 0
        self.started_at = None
        self.ended_at = None


class ScriptRunner:
    """同时在多台设备上跑一个脚本。

    parallel  最多同时跑几台（0 表示不限）。16 GB 内存的电脑开 3 到 4 台比较稳。
    repeat    每台跑几轮。
    connect   连接函数，默认 uiautomator2.connect，测试时可以换成假的。
    on_log(serial, text) / on_status(serial, DeviceRun) 回调，在工作线程里调用。
    """

    def __init__(self, script, serials, parallel=0, repeat=1, params=None, connect=None,
                 on_log=None, on_status=None, stagger=0.5, minutes=0, hard_stop=False, evidence_dir=None):
        self.run_fn = load_script(script) if isinstance(script, str) else script
        self.serials = list(serials)
        self.parallel = parallel or len(self.serials) or 1
        self.repeat = max(1, int(repeat))
        self.params = params or {}
        self.connect = connect or default_connect
        self.on_log = on_log
        self.on_status = on_status
        self.stagger = stagger  # 各台错开启动的间隔，避免同一瞬间全部连接
        self.minutes = float(minutes or 0)  # 大于 0 时按时间跑：一直重复到这么多分钟（稳定性测试用），忽略 repeat
        # 第 6 版（报告 6.3）：默认到点后跑完当前这一轮才停（1 分钟可能跑 71 秒）。
        # hard_stop=True 时到点就在脚本下一次 ctx.sleep / ctx.check 处停下，算完成
        self.hard_stop = bool(hard_stop)
        self.deadline = None
        # 第 8 版：某台出错或“需要你操作”时，把那台的截图、界面结构、系统日志存到这里（每次运行一个文件夹）。
        # None 表示用默认位置，False 表示不保存。
        self.evidence_dir = evidence_dir
        self.script_name = os.path.basename(script) if isinstance(script, str) else getattr(script, "__name__", "")
        self.stop_event = threading.Event()
        self.runs = {s: DeviceRun(s) for s in self.serials}
        self._sem = threading.Semaphore(self.parallel)
        self._threads = []
        self._lock = threading.Lock()
        self._cond = threading.Condition()
        self._arrived = {}

    # ---- 对外 ----
    def start(self):
        if self.minutes > 0:
            # 所有设备共用一个截止时间（从点开始算，包括错开启动和连接的时间）
            self.deadline = time.monotonic() + self.minutes * 60
        for i, s in enumerate(self.serials):
            t = threading.Thread(target=self._worker, args=(i, s), name=f"script-{s}", daemon=True)
            self._threads.append(t)
            t.start()
        return self

    def stop(self):
        self.stop_event.set()

    def wait(self, timeout=None):
        end = None if timeout is None else time.monotonic() + timeout
        for t in self._threads:
            t.join(None if end is None else max(0.0, end - time.monotonic()))
        return not self.running

    @property
    def running(self):
        return any(t.is_alive() for t in self._threads)

    def summary(self):
        counts = {}
        for r in self.runs.values():
            counts[r.status] = counts.get(r.status, 0) + 1
        return counts

    # ---- 内部 ----
    def _wait_all(self, ctx, name, timeout):
        end = time.monotonic() + timeout
        with self._cond:
            self._arrived.setdefault(name, set()).add(ctx.serial)
            self._cond.notify_all()
            while True:
                active = {s for s, r in self.runs.items() if r.status not in FINISHED}
                if active <= self._arrived[name]:
                    return True
                left = end - time.monotonic()
                if left <= 0:
                    self._log(ctx.serial, f"等其他设备到“{name}”超时，先继续")
                    return False
                if ctx._time_up():
                    raise TimeUp()
                self._cond.wait(min(0.2, left))
                if self.stop_event.is_set():
                    raise Stopped()

    def _log(self, serial, text):
        if self.on_log:
            try:
                self.on_log(serial, text)
            except Exception:
                pass

    def _set(self, serial, status, error=""):
        r = self.runs[serial]
        r.status = status
        if error:
            r.error = error
        if status == RUNNING and r.started_at is None:
            r.started_at = time.time()
        if status in FINISHED:
            r.ended_at = time.time()
            with self._cond:
                self._cond.notify_all()   # 有设备结束了，正在 wait_all 的设备不用再等它
        if self.on_status:
            try:
                self.on_status(serial, r)
            except Exception:
                pass

    def _worker(self, index, serial):
        if self.stagger and self.stop_event.wait(index * self.stagger):
            self._set(serial, STOPPED)
            return
        with self._sem:
            if self.stop_event.is_set():
                self._set(serial, STOPPED)
                return
            ctx = Ctx(self, serial, index, len(self.serials), self.params)
            d = None
            try:
                self._set(serial, CONNECTING)
                d = self.connect(serial)
                self._set(serial, RUNNING)
                end = self.deadline
                rnd = 0
                if end is not None and rnd == 0:
                    how = "到点立即停（当前这一步做完就停）" if self.hard_stop else "到点后跑完当前这一轮再停，实际用时会多一轮左右"
                    self._log(serial, f"按时间跑 {self.minutes:g} 分钟，{how}")
                while (rnd < self.repeat) if end is None else (time.monotonic() < end):
                    ctx.round = rnd
                    ctx.check()
                    if end is not None:
                        left = (end - time.monotonic()) / 60
                        self._log(serial, f"第 {rnd + 1} 轮开始（还剩 {left:.1f} 分钟）")
                    elif self.repeat > 1:
                        self._log(serial, f"第 {rnd + 1}/{self.repeat} 轮开始")
                    self.run_fn(d, ctx)
                    rnd += 1
                    self.runs[serial].rounds_done = rnd
                self._set(serial, DONE)
                self._log(serial, "完成")
            except TimeUp:
                self._set(serial, DONE)
                self._log(serial, f"到点，第 {self.runs[serial].rounds_done + 1} 轮在中途结束，完成 "
                                  f"{self.runs[serial].rounds_done} 整轮")
            except Stopped:
                self._set(serial, STOPPED)
                self._log(serial, "已停止")
            except NeedsUser as e:
                self._set(serial, NEEDS_USER, str(e))
                self._log(serial, "需要你操作：" + str(e))
                self._save_evidence(serial, d, ctx, "需要你操作", str(e), "")
            except Exception as e:
                # 一台出错不影响其他台
                self._set(serial, FAILED, f"{type(e).__name__}: {e}")
                self._log(serial, "出错：" + "".join(traceback.format_exception_only(type(e), e)).strip())
                self._save_evidence(serial, d, ctx, "出错", f"{type(e).__name__}: {e}",
                                    traceback.format_exc())

    # ---- 第 8 版：失败现场留档 ----
    def run_folder(self):
        """这次运行的留档文件夹（第一次出错时才创建）。"""
        if self.evidence_dir is False:
            return None
        if not getattr(self, "_run_folder", None):
            base = self.evidence_dir or default_evidence_root()
            stamp = time.strftime("%Y%m%d-%H%M%S")
            self._run_folder = os.path.join(base, f"{stamp}-{os.path.splitext(self.script_name)[0] or 'script'}")
        return self._run_folder

    def _save_evidence(self, serial, d, ctx, kind, message, tb):
        folder = self.run_folder()
        if not folder:
            return None
        out = os.path.join(folder, "".join(c if c.isalnum() else "_" for c in serial))
        try:
            os.makedirs(out, exist_ok=True)
        except OSError as e:
            self._log(serial, f"现场没保存下来：{e}")
            return None
        saved = []
        with open(os.path.join(out, "error.txt"), "w", encoding="utf-8") as f:
            f.write(f"设备：{serial}\n类型：{kind}\n原因：{message}\n脚本：{self.script_name}\n"
                    f"第几轮：{ctx.round + 1}\n参数：{ctx.params}\n时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            if tb:
                f.write("\n" + tb)
        saved.append("出错信息")
        if d is not None:
            def grab():
                try:
                    d.screenshot(os.path.join(out, "screen.png"))
                    saved.append("截图")
                except Exception:
                    pass
                try:
                    xml = d.dump_hierarchy()
                    with open(os.path.join(out, "ui.xml"), "w", encoding="utf-8") as f:
                        f.write(xml)
                    saved.append("界面结构")
                except Exception:
                    pass
                try:
                    r = d.shell("logcat -d -t 300 -v time")
                    text = getattr(r, "output", r) or ""
                    with open(os.path.join(out, "logcat.txt"), "w", encoding="utf-8") as f:
                        f.write(text)
                    saved.append("系统日志")
                except Exception:
                    pass
            t = threading.Thread(target=grab, daemon=True)
            t.start()
            t.join(30)          # 设备卡住时最多等 30 秒，不拖住整个运行
        self._log(serial, f"现场已保存（{'、'.join(saved)}）：{out}")
        return out
