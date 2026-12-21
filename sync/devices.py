"""adb 工具、scrcpy 控制连接、adb input 备用方案、广播器。"""
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time

import msync_proto as M
import scrcpy_proto as P

DEVICE_SERVER_PATH = "/data/local/tmp/msync-server.jar"   # 推送上去的 scrcpy-server
MSYNC_DEVICE_PATH = "/data/local/tmp/msync-inject.jar"    # 我们自己的注入服务
MSYNC_JAR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server", "msync-inject.jar")
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # Windows 下不弹黑色命令行窗口


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


class Adb:
    def __init__(self, exe="adb"):
        self.exe = exe

    def run(self, *args, serial=None, timeout=20, check=True) -> str:
        cmd = [self.exe] + (["-s", serial] if serial else []) + list(args)
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
        out = r.stdout.decode("utf-8", "replace")
        if check and r.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd)} 失败: {r.stderr.decode('utf-8', 'replace').strip()}")
        return out

    def popen(self, *args, serial=None, **kw):
        cmd = [self.exe] + (["-s", serial] if serial else []) + list(args)
        return subprocess.Popen(cmd, creationflags=_NO_WINDOW, **kw)

    def devices(self):
        out = self.run("devices")
        return parse_adb_devices(out)

    def screen_size(self, serial):
        return parse_wm_size(self.run("shell", "wm", "size", serial=serial))


def parse_adb_devices(out: str):
    serials = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def pick_default_serials(serials, include_emulators=False):
    """没指定 --serials 时用哪些设备。

    adb 会自动扫描本机 5555 到 5585 端口，把 Redroid 的端口又认成一个 emulator-55xx，
    同一个实例就出现两次（第 3 版报告里多出的 emulator-5556）。所以只要有 ip:端口 形式的
    设备，就去掉 emulator-*。确实要用安卓模拟器时加 --include-emulators。"""
    if include_emulators:
        return list(serials)
    has_network = any(":" in s for s in serials)
    return [s for s in serials if not (has_network and s.startswith("emulator-"))]


def parse_wm_size(out: str):
    """解析 `wm size`，有 Override 用 Override。返回 (宽, 高)，按自然方向。"""
    size = None
    for line in out.splitlines():
        m = re.search(r"(Physical|Override) size:\s*(\d+)x(\d+)", line)
        if m:
            size = (int(m.group(2)), int(m.group(3)))
    if not size:
        raise RuntimeError(f"读不到屏幕尺寸: {out!r}")
    return size


def scrcpy_version_from_output(out: str):
    m = re.search(r"scrcpy\s+v?(\d+(?:\.\d+)+)", out)
    return m.group(1) if m else None


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def config_path():
    """第 6 版：保存设置的文件（例如首次设置时选的 scrcpy 目录）。"""
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "AndroidMulti", "config.json")


def load_config():
    import json
    try:
        with open(config_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(**values):
    import json
    data = load_config()
    data.update(values)
    os.makedirs(os.path.dirname(config_path()), exist_ok=True)
    tmp = config_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, config_path())


def instance_env(cfg=None):
    """第 9 版：启动实例时从设置文件带上的环境变量（镜像、ARM 转译方式、镜像站；第 10 版加 WebGL1 兼容模式）。"""
    cfg = load_config() if cfg is None else cfg
    env = {}
    for key, var in (("image", "IMAGE"), ("arm_bridge", "ARM_BRIDGE"), ("mirror", "MIRROR"),
                     ("webgl_compat", "WEBGL_COMPAT")):
        v = str(cfg.get(key, "") or "").strip()
        if v and all(c.isalnum() or c in "._-/:@" for c in v):
            env[var] = v
    return env


def _has_scrcpy(d):
    return bool(d) and os.path.exists(os.path.join(d, "scrcpy-server"))


def default_scrcpy_dir():
    """第 6 版：按顺序找 scrcpy 目录：环境变量 SCRCPY_DIR、设置文件、安装目录里的 scrcpy 文件夹、
    C:\\tools 下版本号最新的 scrcpy-win64-*。都没有时返回第 5 版的默认路径（报错信息会提示）。"""
    env = os.environ.get("SCRCPY_DIR")
    if env:
        return env
    cands = [load_config().get("scrcpy_dir"),
             os.path.join(os.path.dirname(PROJECT_ROOT), "scrcpy"),
             os.path.join(PROJECT_ROOT, "scrcpy")]
    tools = r"C:\tools"
    if os.path.isdir(tools):
        import re
        found = []
        for name in os.listdir(tools):
            m = re.match(r"scrcpy-win64-v(\d+)\.(\d+)(?:\.(\d+))?$", name)
            if m:
                found.append((tuple(int(x or 0) for x in m.groups()), os.path.join(tools, name)))
        cands += [p for _, p in sorted(found, reverse=True)]
    for c in cands:
        if _has_scrcpy(c):
            return c
    return r"C:\tools\scrcpy-win64-v5.1"


def find_scrcpy(scrcpy_dir):
    """从 scrcpy 解压目录找到 adb、scrcpy-server 和版本号。"""
    exe = os.path.join(scrcpy_dir, "scrcpy.exe" if sys.platform == "win32" else "scrcpy")
    adb = os.path.join(scrcpy_dir, "adb.exe" if sys.platform == "win32" else "adb")
    server = os.path.join(scrcpy_dir, "scrcpy-server")
    version = None
    if os.path.exists(exe):
        out = subprocess.run([exe, "--version"], capture_output=True, creationflags=_NO_WINDOW).stdout
        version = scrcpy_version_from_output(out.decode("utf-8", "replace"))
    if not os.path.exists(adb):
        adb = bundled_adb() or "adb"
    return adb, server, version


def bundled_adb():
    """第 6 版：没有 scrcpy 时用 uiautomator2 依赖的 adbutils 自带的 adb（Windows 版带 adb.exe）。
    这样没装 scrcpy 也能用 msync 一控多、截图预览和脚本，只是没有视频预览和单独的 scrcpy 窗口。"""
    import importlib.util
    spec = importlib.util.find_spec("adbutils")
    if not spec or not spec.origin:
        return None
    exe = os.path.join(os.path.dirname(spec.origin), "binaries", "adb.exe" if sys.platform == "win32" else "adb")
    return exe if os.path.exists(exe) else None


class ServerLauncher:
    """把 scrcpy-server 推送到设备并启动，建立一个 TCP 连接。"""

    _pushed = set()
    _lock = threading.Lock()
    remote_path = DEVICE_SERVER_PATH
    prefix = "scrcpy"

    def __init__(self, adb: Adb, serial, server_file, version):
        self.adb = adb
        self.serial = serial
        self.server_file = server_file
        self.version = version
        self.proc = None
        self.port = None
        self.scid = "%08x" % random.randrange(0, 0x7FFFFFFF)

    @classmethod
    def forget(cls, serial):
        with cls._lock:
            for k in [k for k in cls._pushed if k[1] == serial]:
                cls._pushed.discard(k)

    def push(self):
        key = (self.remote_path, self.serial)
        with self._lock:
            if key in self._pushed:
                return
            self.adb.run("push", self.server_file, self.remote_path, serial=self.serial, timeout=60)
            self._pushed.add(key)

    def command(self, server_args):
        return ["shell", f"CLASSPATH={self.remote_path}", "app_process", "/",
                "com.genymobile.scrcpy.Server", self.version, f"scid={self.scid}",
                "log_level=info", "tunnel_forward=true", "send_device_meta=false",
                "cleanup=false"] + list(server_args)

    exit_hint = "常见原因是版本号不匹配"

    def start(self, server_args, name):
        self.push()
        out = self.adb.run("forward", "tcp:0", f"localabstract:{self.prefix}_{self.scid}", serial=self.serial)
        self.port = int(out.strip().splitlines()[-1])
        cmd = self.command(server_args)
        self.proc = self.adb.popen(*cmd, serial=self.serial,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._pump_log, args=(name,), daemon=True).start()
        return self._connect()

    def _pump_log(self, name):
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                log(f"[{self.serial} {name}]", line)

    def _connect(self, attempts=100, delay=0.1):
        # 服务端还没监听时，adb 会接受连接又马上关掉，所以要读到 1 个字节才算连上
        for _ in range(attempts):
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.serial}: {self.prefix} 服务已退出（看上面的日志，{self.exit_hint}）")
            try:
                s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            except OSError:
                time.sleep(delay)
                continue
            try:
                s.settimeout(5)
                b = s.recv(1)
                if b == b"\x00":
                    s.settimeout(None)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    return s
            except OSError:
                pass
            s.close()
            time.sleep(delay)
        raise RuntimeError(f"{self.serial}: 连接 {self.prefix} 服务超时")

    def stop(self, grace=0.0):
        """grace：先等服务自己退出这么多秒再强制结束（第 7 版：让 msync 来得及把记录写完）。"""
        if self.proc and self.proc.poll() is None and grace > 0:
            try:
                self.proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                pass
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        if self.port:
            self.adb.run("forward", "--remove", f"tcp:{self.port}", serial=self.serial, check=False)


class ScrcpyControl:
    """只开控制通道（不传视频）的 scrcpy 连接。
    不传视频时，服务端直接使用我们发送的设备像素坐标（Controller.getEventPointAndDisplayId）。"""

    def __init__(self, adb: Adb, serial, server_file, version):
        self.serial = serial
        self.adb = adb
        self.launcher = ServerLauncher(adb, serial, server_file, version)
        self.natural_size = adb.screen_size(serial)
        self.landscape = False
        self.sock = None
        self._eof = False
        self._send_lock = threading.Lock()

    @property
    def size(self):
        w, h = self.natural_size
        lo, hi = min(w, h), max(w, h)
        return (hi, lo) if self.landscape else (lo, hi)

    def start(self):
        self.sock = self.launcher.start(
            ["video=false", "audio=false", "control=true", "clipboard_autosync=false"], "control")
        threading.Thread(target=self._drain, daemon=True).start()
        log(f"[{self.serial}] 控制通道已连接，屏幕 {self.size[0]}x{self.size[1]}")
        return self

    def _drain(self):
        # 读掉服务端发回的消息（剪贴板等），避免缓冲区堆积；读到连接断开就标记失效
        try:
            while self.sock and self.sock.recv(4096):
                pass
        except OSError:
            pass
        self._eof = True

    def is_alive(self):
        """本地能看到的存活情况：服务端进程还在、连接没断。设备卡死要靠 HealthMonitor 的 adb 探测。"""
        p = self.launcher.proc
        return self.sock is not None and not self._eof and p is not None and p.poll() is None

    def send(self, data: bytes):
        with self._send_lock:
            self.sock.sendall(data)

    def touch(self, action, fx, fy):
        w, h = self.size
        x, y = P.norm_to_pixel(fx, fy, w, h)
        self.send(P.encode_touch(action, x, y, w, h))

    def scroll(self, fx, fy, vscroll):
        w, h = self.size
        x, y = P.norm_to_pixel(fx, fy, w, h)
        self.send(P.encode_scroll(x, y, w, h, 0, vscroll))

    def key(self, keycode):
        self.send(P.encode_key_press(keycode))

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        finally:
            self.sock = None
            self.launcher.stop()


class MsyncLauncher(ServerLauncher):
    """启动我们自己的注入服务（server/msync-inject.jar）。"""

    remote_path = MSYNC_DEVICE_PATH
    prefix = "msync"
    exit_hint = "如果提示找不到类，确认 server/msync-inject.jar 存在"

    def __init__(self, adb, serial, jar=MSYNC_JAR, buffer_ms=50, trace=None):
        super().__init__(adb, serial, jar, None)
        self.buffer_ms = buffer_ms
        # 第 6 版：设备上的记录文件路径（None 表示不记录）。每条注入一行：
        # 类型 动作 a b 发送时刻 目标时刻 实际调用时刻 调用结束时刻（毫秒，设备时钟）
        self.trace = trace

    def command(self, server_args):
        cmd = ["shell", f"CLASSPATH={self.remote_path}", "app_process", "/",
               "msync.Main", f"{self.prefix}_{self.scid}", str(int(self.buffer_ms))]
        if self.trace:
            cmd.append(self.trace)
        return cmd


class MsyncControl:
    """默认的控制方式（第 5 版）：每条操作都带电脑上的发送时间，设备按时间统一注入。

    第 4 版报告里预览打开时偏差变大：scrcpy 在“注入那一刻”给事件打时间，主控实例忙着编码
    视频、其他实例被限 CPU，移动事件就挤在一起，安卓算出的速度不同，惯性滑动距离也不同。
    这里时间由电脑统一给，设备晚一点处理也不影响速度计算。"""

    timestamped = True

    def __init__(self, adb: Adb, serial, jar=MSYNC_JAR, buffer_ms=50, trace=None):
        if not os.path.exists(jar):
            raise RuntimeError(f"找不到注入服务文件 {jar}")
        self.serial = serial
        self.adb = adb
        self.trace = trace
        self.launcher = MsyncLauncher(adb, serial, jar, buffer_ms, trace)
        self.natural_size = adb.screen_size(serial)
        self.landscape = False
        self.sock = None
        self._eof = False
        self._send_lock = threading.Lock()
        self.stats = {}
        self._last_t = 0

    size = ScrcpyControl.size
    is_alive = ScrcpyControl.is_alive
    send = ScrcpyControl.send

    def close(self):
        """第 7 版（报告 6.4）：开着记录时，断开连接后等 msync 自己退出（它会把记录写完），
        不再立刻结束进程。以前主控那台同时在推预览、退出慢，记录还没写进文件就被结束了，取回来是空的。"""
        try:
            if self.sock:
                self.sock.close()
        finally:
            self.sock = None
            self.launcher.stop(grace=2.0 if self.trace else 0.0)

    def start(self):
        self.sock = self.launcher.start([], "msync")
        threading.Thread(target=self._drain, daemon=True).start()
        log(f"[{self.serial}] 注入服务已连接（缓冲 {self.launcher.buffer_ms} ms），屏幕 {self.size[0]}x{self.size[1]}")
        return self

    def _drain(self):
        buf = b""
        try:
            while self.sock:
                chunk = self.sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while len(buf) >= M.PONG_SIZE:
                    self.stats = M.decode_pong(buf[:M.PONG_SIZE])
                    self.stats["rtt_ms"] = (M.now_us() - self.stats["echo_us"]) / 1000
                    buf = buf[M.PONG_SIZE:]
        except (OSError, ValueError):
            pass
        self._eof = True

    def _t(self, t_us):
        t = M.now_us() if t_us is None else int(t_us)
        self._last_t = t = max(t, self._last_t)
        return t

    def touch(self, action, fx, fy, t_us=None):
        w, h = self.size
        x, y = P.norm_to_pixel(fx, fy, w, h)
        self.send(M.encode_touch(action, x, y, self._t(t_us)))

    def scroll(self, fx, fy, vscroll, t_us=None):
        w, h = self.size
        x, y = P.norm_to_pixel(fx, fy, w, h)
        self.send(M.encode_scroll(x, y, 0.0, float(vscroll), self._t(t_us)))

    def key(self, keycode, t_us=None):
        t = self._t(t_us)
        self.send(M.encode_key(P.KEY_ACTION_DOWN, keycode, t) + M.encode_key(P.KEY_ACTION_UP, keycode, t))

    def ping(self):
        """请设备回报注入统计（结果异步放进 self.stats）。"""
        self.send(M.encode_ping(M.now_us()))


class AdbInputControl:
    """备用方案：一个常驻的 adb shell，用 `input tap/swipe` 发送。
    兼容性最好，但每条命令要 100 到 300 毫秒，滑动只能在松手后一次性发出。"""

    def __init__(self, adb: Adb, serial):
        self.serial = serial
        self.natural_size = adb.screen_size(serial)
        self.landscape = False
        self.proc = adb.popen("shell", serial=serial, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._down = None
        log(f"[{serial}] adb input 备用通道已打开")

    size = ScrcpyControl.size

    def start(self):
        return self

    def is_alive(self):
        return self.proc.poll() is None

    def _cmd(self, line):
        self.proc.stdin.write((line + "\n").encode())
        self.proc.stdin.flush()

    def touch(self, action, fx, fy):
        w, h = self.size
        x, y = P.norm_to_pixel(fx, fy, w, h)
        if action == P.ACTION_DOWN:
            self._down = (x, y, time.monotonic())
        elif action == P.ACTION_UP and self._down:
            x0, y0, t0 = self._down
            self._down = None
            ms = max(int((time.monotonic() - t0) * 1000), 50)
            if abs(x - x0) + abs(y - y0) < 10:
                self._cmd(f"input tap {x} {y}" if ms < 400 else f"input swipe {x} {y} {x} {y} {ms}")
            else:
                self._cmd(f"input swipe {x0} {y0} {x} {y} {ms}")

    def scroll(self, fx, fy, vscroll):
        w, h = self.size
        x, y = P.norm_to_pixel(fx, fy, w, h)
        dy = int(h * 0.15) * (1 if vscroll > 0 else -1)
        self._cmd(f"input swipe {x} {y} {x} {y + dy} 120")

    def key(self, keycode):
        self._cmd(f"input keyevent {keycode}")

    def close(self):
        try:
            self._cmd("exit")
            self.proc.stdin.close()
            self.proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.terminate()


def trace_remote_path(serial):
    """第 6 版：msync 在设备上写记录文件的位置。"""
    tag = "".join(c if c.isalnum() else "_" for c in serial)
    return f"/data/local/tmp/msync-trace-{tag}.txt"


def read_resampling(adb: Adb, serial, timeout=4):
    """读设备的触摸重采样设置。返回字符串：新版属性 ro.input.resampling 的值；
    它没设置时看老版属性 ro.input.noresample（为 1 时返回 "0"，表示关闭）。
    空字符串表示都没设置（安卓默认是开着的），"?" 表示读不到。"""
    try:
        v = adb.run("shell", "getprop", "ro.input.resampling", serial=serial,
                    timeout=timeout, check=False).strip()
        if v:
            return v
        old = adb.run("shell", "getprop", "ro.input.noresample", serial=serial,
                      timeout=timeout, check=False).strip()
        return "0" if old.lower() in ("1", "true") else ""
    except Exception:
        return "?"


def resampling_off(value):
    return value.strip().lower() in ("0", "false")


def parse_trace(text):
    """解析 msync 记录文件，返回字典列表：
    type(T/K/S) action a b sender target call done（时间都是毫秒）。
    sender 是电脑上的发送时刻（电脑时钟，只用来对比同一个操作），target 是写进事件的时间（设备时钟），
    call 是真正调用安卓注入接口的时刻，done 是调用返回的时刻。"""
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 8 or parts[0] not in ("T", "K", "S"):
            continue
        try:
            nums = [int(x) for x in parts[1:]]
        except ValueError:
            continue
        rows.append(dict(zip(("type", "action", "a", "b", "sender", "target", "call", "done"),
                             [parts[0]] + nums)))
    return rows


def trace_summary(rows):
    """把记录汇总成几个数：条数、实际调用比计划晚多少（平均、最大）、调用本身耗时最大值。"""
    if not rows:
        return {"count": 0}
    late = [r["call"] - r["target"] for r in rows]
    cost = [r["done"] - r["call"] for r in rows]
    # 间隔偏差：相邻两个事件，设备上的时间间隔和电脑发送间隔差多少。为 0 说明安卓算出的速度
    # 和电脑上完全一样（重新对表的地方，即间隔超过 1 秒的，不算）
    gap = [abs((b["target"] - a["target"]) - (b["sender"] - a["sender"]))
           for a, b in zip(rows, rows[1:]) if 0 <= b["sender"] - a["sender"] < 1000]
    return {"count": len(rows), "late_avg": sum(late) / len(late), "late_max": max(late),
            "late_min": min(late), "cost_max": max(cost), "gap_max": max(gap, default=0)}


PNG_SIG = b"\x89PNG\r\n\x1a\n"
PNG_END = b"IEND\xaeB`\x82"
GRALLOC_HINT = "截图出错（图形服务异常），画面不可信。在左边实例列表勾选它，点“重启所选”可恢复"


def check_screencap(data):
    """第 6 版（报告 6.2）：检查 screencap 的输出。返回问题说明，没问题返回空字符串。

    exec-out 会把报错和图片混在同一个输出里：安卓的图形内存模块（gralloc mapper）出问题时，
    screencap 一边打出“gralloc-mapper is missing”一边异常退出，混着报错的半张图仍能被解开，
    显示成花屏。所以先找报错文字，再检查图片头尾是否完整。"""
    if not data:
        return "没拿到画面"
    head = data[:4096] + data[-4096:]
    low = head.lower()
    if b"gralloc" in low or b"mapper" in low:
        return GRALLOC_HINT
    if b"abort" in low or b"sigabrt" in low or b"fortify" in low:
        return "截图程序异常退出，画面不可信。在左边实例列表勾选它，点“重启所选”可恢复"
    if not data.startswith(PNG_SIG):
        return "截图不是图片：" + data[:40].decode("utf-8", "replace").strip()
    if not data.rstrip(b"\r\n").endswith(PNG_END):
        return "截图不完整（可能被报错打断）"
    return ""


def probe_device(adb: Adb, serial, timeout=4):
    """用 adb 检查实例是否真的可用：能执行命令、开机完成、system_server 在运行。
    返回 (是否正常, 说明)。system_server 崩溃时 adb shell 往往直接超时。"""
    try:
        out = adb.run("shell", "getprop sys.boot_completed; pidof system_server",
                      serial=serial, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return False, "adb shell 超时（system_server 可能已崩溃）"
    except Exception as e:  # adb 不存在、设备离线等
        return False, str(e)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    if not lines:
        return False, "设备没有响应（可能已离线）"
    if lines[0] != "1":
        return False, "安卓还没开机完成"
    if len(lines) < 2 or not lines[1].split()[0].isdigit():
        return False, "system_server 不在运行"
    return True, "正常"


class DeviceSlot:
    """一个实例的位置：当前的控制连接 + 状态。连接坏了由 HealthMonitor 换一个新的。"""

    OK, DEAD = "ok", "dead"

    def __init__(self, serial, factory, ctl):
        self.serial = serial
        self.factory = factory     # 无参函数，返回一个已 start() 的控制连接
        self.ctl = ctl
        self.state = self.OK
        self.reason = ""
        self.fail_count = 0
        self.ready_at = 0.0        # 重连后到这个时间（time.monotonic）才开始接收操作
        self.lock = threading.Lock()

    def ready(self):
        return self.state == self.OK and time.monotonic() >= self.ready_at

    @property
    def size(self):
        return self.ctl.size

    def mark_dead(self, reason):
        with self.lock:
            if self.state == self.DEAD:
                return
            self.state = self.DEAD
            self.reason = reason
            old = self.ctl  # 对象留着（尺寸信息还要用），只关掉连接
        log(f"[{self.serial}] 失联：{reason}，开始自动重连")
        # 关闭要调用 adb，放到后台，免得界面卡住
        threading.Thread(target=self._close_quietly, args=(old,), daemon=True).start()

    @staticmethod
    def _close_quietly(ctl):
        try:
            ctl.close()
        except Exception:
            pass

    def call(self, fn):
        with self.lock:
            if self.state != self.OK:
                return
            ctl = self.ctl
        try:
            fn(ctl)
        except OSError as e:
            self.mark_dead(f"发送失败：{e}")


class HealthMonitor(threading.Thread):
    """每隔几秒检查一次所有实例：
      1. 本地连接是否还活着（服务端进程、socket）
      2. adb 探测：开机完成、system_server 在运行（连续 2 次失败才判定失联，避免误判）
    失联的实例会每隔几秒尝试：adb connect → 探测通过 → 重新建立控制连接。"""

    def __init__(self, adb: Adb, slots, interval=3.0, on_change=None, warmup=1.0):
        super().__init__(daemon=True)
        self.warmup = warmup  # 重连后先等一会儿再发操作，避免刚连上的第一次操作丢掉
        self.adb = adb
        self.slots = slots
        self.interval = interval
        self.on_change = on_change
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.wait(self.interval):
            threads = [threading.Thread(target=self.check, args=(s,), daemon=True) for s in self.slots]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=self.interval * 3)

    def check(self, slot):
        before = slot.state
        if slot.state == DeviceSlot.OK:
            if not slot.ctl.is_alive():
                slot.mark_dead("控制连接已断开")
            else:
                ok, why = probe_device(self.adb, slot.serial)
                slot.fail_count = 0 if ok else slot.fail_count + 1
                if slot.fail_count >= 2:
                    slot.mark_dead(why)
        else:
            self.reconnect(slot)
        if slot.state != before and self.on_change:
            self.on_change(slot)

    def reconnect(self, slot):
        if ":" in slot.serial:  # 网络设备（127.0.0.1:5556 这类），容器重启后要重新 connect
            try:
                self.adb.run("connect", slot.serial, timeout=5, check=False)
            except Exception:
                pass
        ok, why = probe_device(self.adb, slot.serial)
        if not ok:
            slot.reason = why
            return
        ServerLauncher.forget(slot.serial)  # 设备重启过，服务端文件要重新推送
        try:
            new = slot.factory()
        except Exception as e:
            slot.reason = f"重连失败：{e}"
            return
        new.landscape = slot.ctl.landscape
        with slot.lock:
            slot.ctl = new
            slot.ready_at = time.monotonic() + self.warmup
            slot.state = DeviceSlot.OK
            slot.reason = ""
            slot.fail_count = 0
        log(f"[{slot.serial}] 已重新连接，{self.warmup:g} 秒后开始同步")


class Broadcaster:
    """把同一个操作（比例坐标）发给所有勾选且正常的实例。
    每条消息只有几十字节，socket 发送是微秒级，所以顺序发送就足够同步，不需要多线程。"""

    def __init__(self, slots):
        self.slots = list(slots)
        self.enabled = {s.serial: True for s in self.slots}   # 用户的勾选
        self.last_send_ms = 0.0
        self._gesture = set()

    @property
    def controls(self):  # 兼容旧代码
        return self.slots

    def targets(self):
        return [s for s in self.slots if self.enabled.get(s.serial) and s.ready()]

    def _each(self, fn):
        t0 = time.perf_counter()
        for s in self.targets():
            s.call(fn)
        self.last_send_ms = (time.perf_counter() - t0) * 1000

    @staticmethod
    def _kw(c, t_us):
        # 同一个操作发给所有设备时用同一个时间戳（只有 msync 用得上）
        return {"t_us": t_us} if getattr(c, "timestamped", False) else {}

    def touch(self, action, fx, fy):
        # 一次手势（按下到松开）只发给按下时在线的实例：中途恢复的实例不会收到没头没尾的移动
        t0 = time.perf_counter()
        t_us = M.now_us()
        if action == P.ACTION_DOWN:
            self._gesture = set(s.serial for s in self.targets())
        for s in self.targets():
            if s.serial in self._gesture:
                s.call(lambda c: c.touch(action, fx, fy, **self._kw(c, t_us)))
        if action == P.ACTION_UP:
            self._gesture = set()
        self.last_send_ms = (time.perf_counter() - t0) * 1000

    def scroll(self, fx, fy, vscroll):
        t_us = M.now_us()
        self._each(lambda c: c.scroll(fx, fy, vscroll, **self._kw(c, t_us)))

    def key(self, keycode):
        t_us = M.now_us()
        self._each(lambda c: c.key(keycode, **self._kw(c, t_us)))

    def injection_stats(self):
        """各台注入服务的统计（只有 msync 有），顺便发一次新的探测。"""
        out = {}
        for s in self.slots:
            c = s.ctl
            if getattr(c, "timestamped", False):
                out[s.serial] = dict(c.stats)
                try:
                    c.ping()
                except Exception:
                    pass
        return out

    def set_landscape(self, landscape):
        for s in self.slots:
            s.ctl.landscape = landscape

    def close(self):
        for s in self.slots:
            try:
                s.ctl.close()
            except Exception:
                pass
