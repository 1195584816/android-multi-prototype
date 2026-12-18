"""主控设备的画面预览：
  VideoPreview      用 scrcpy 视频流 + PyAV 解码，实时、低延迟（推荐）
  ScreencapPreview  没装 PyAV 时的备用方案，定时截图，每秒几帧
两者都在后台线程运行，把最新一帧（PIL 图片）放在 self.latest，界面定时来取。"""
import io
import struct
import threading
import time

import scrcpy_proto as P
from devices import Adb, ServerLauncher, log


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("视频连接已断开")
        buf += chunk
    return bytes(buf)


class H264Decoder:
    def __init__(self):
        import av  # 需要 pip install av
        self.ctx = av.CodecContext.create("h264", "r")
        try:  # 尽量减少解码延迟（不同 PyAV 版本写法不同，失败就算了）
            self.ctx.thread_type = "SLICE"
        except Exception:
            pass
        self._config = b""
        self._av = av

    def decode(self, data, is_config):
        """返回解出来的最后一帧（PIL 图片）或 None。"""
        if is_config:
            self._config = data  # SPS/PPS，和 scrcpy 客户端一样拼到下一个包前面
            return None
        if self._config:
            data = self._config + data
            self._config = b""
        img = None
        for frame in self.ctx.decode(self._av.Packet(data)):
            img = frame.to_image()
        return img


def read_video_stream(sock, on_session, on_frame, decoder, stop_event):
    """按 scrcpy 的流格式读包：4 字节编码 ID，之后每个包前有 12 字节包头。"""
    codec_id = struct.unpack(">I", recv_exact(sock, 4))[0]
    if codec_id in (0, 1):
        raise RuntimeError("设备没有开启视频流（编码器初始化失败）")
    if codec_id != P.CODEC_ID_H264:
        raise RuntimeError(f"不支持的编码 0x{codec_id:08x}，请使用 h264")
    frames = 0
    while not stop_event.is_set():
        info = P.parse_header12(recv_exact(sock, 12))
        if info[0] == "session":
            on_session(info[1], info[2])
            continue
        _, _pts, size, is_config, _key = info
        data = recv_exact(sock, size)
        img = decoder.decode(data, is_config)
        if img is not None:
            frames += 1
            on_frame(img)
    return frames


class _PreviewBase:
    def __init__(self):
        self.latest = None
        self.frame_count = 0
        self.video_size = None  # (宽, 高)，横竖屏判断用
        self.error = None
        self.target_size = None  # 界面要的显示尺寸，有的话在这个后台线程里缩放好
        self._stop = threading.Event()

    def _set_frame(self, img):
        ts = self.target_size
        if ts and img.size != ts:
            from PIL import Image
            img = img.resize(ts, Image.BILINEAR)
        self.latest = img
        self.frame_count += 1

    def stop(self):
        self._stop.set()


class VideoPreview(_PreviewBase):
    def __init__(self, adb: Adb, serial, server_file, version, max_size=720, bit_rate="2M", max_fps=30):
        super().__init__()
        self.decoder = H264Decoder()  # 没装 PyAV 会在这里报 ImportError
        self.launcher = ServerLauncher(adb, serial, server_file, version)
        self.args = ["video=true", "audio=false", "control=false", "video_codec=h264",
                     f"max_size={max_size}", f"video_bit_rate={parse_bitrate(bit_rate)}",
                     f"max_fps={max_fps}"]
        self.sock = None

    def start(self):
        self.sock = self.launcher.start(self.args, "video")
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        try:
            read_video_stream(self.sock, self._on_session, self._set_frame, self.decoder, self._stop)
        except Exception as e:
            if not self._stop.is_set():
                self.error = str(e)
                log("[预览] 出错：", e)

    def _on_session(self, w, h):
        self.video_size = (w, h)
        log(f"[预览] 视频尺寸 {w}x{h}")

    def stop(self):
        super().stop()
        try:
            if self.sock:
                self.sock.close()
        finally:
            self.launcher.stop()


class ScreencapPreview(_PreviewBase):
    def __init__(self, adb: Adb, serial, interval=0.25):
        super().__init__()
        self.adb = adb
        self.serial = serial
        self.interval = interval

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        from PIL import Image
        import subprocess
        from devices import _NO_WINDOW
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                png = subprocess.run([self.adb.exe, "-s", self.serial, "exec-out", "screencap", "-p"],
                                     capture_output=True, timeout=10, creationflags=_NO_WINDOW).stdout
                img = Image.open(io.BytesIO(png))
                img.load()
                self.video_size = img.size
                self._set_frame(img)
            except Exception as e:
                self.error = str(e)
            time.sleep(max(0.0, self.interval - (time.monotonic() - t0)))


def parse_bitrate(s) -> int:
    s = str(s).strip().upper()
    mult = {"K": 1_000, "M": 1_000_000}.get(s[-1:], 1)
    return int(float(s.rstrip("KM")) * mult)
