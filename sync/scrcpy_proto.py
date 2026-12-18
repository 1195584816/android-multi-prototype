"""scrcpy 控制协议和视频流的编解码（纯函数，不依赖设备，方便测试）。

格式对照 scrcpy v5.1 源码：
  server/.../control/ControlMessageReader.java
  server/.../device/Streamer.java
所有整数都是大端序。
"""
import struct

# 控制消息类型（ControlMessage.java）
TYPE_INJECT_KEYCODE = 0
TYPE_INJECT_TEXT = 1
TYPE_INJECT_TOUCH_EVENT = 2
TYPE_INJECT_SCROLL_EVENT = 3
TYPE_BACK_OR_SCREEN_ON = 4

# MotionEvent / KeyEvent 动作
ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2

KEY_ACTION_DOWN = 0
KEY_ACTION_UP = 1

KEYCODE_HOME = 3
KEYCODE_BACK = 4
KEYCODE_APP_SWITCH = 187

# -2 当作无符号 64 位：scrcpy 的 "通用手指"，注入为触摸屏事件
POINTER_ID_GENERIC_FINGER = (1 << 64) - 2

_TOUCH = struct.Struct(">BBQiiHHHII")   # 32 字节
_KEY = struct.Struct(">BBiii")          # 14 字节
_SCROLL = struct.Struct(">BiiHHhhi")    # 21 字节

TOUCH_MSG_SIZE = _TOUCH.size
KEY_MSG_SIZE = _KEY.size
SCROLL_MSG_SIZE = _SCROLL.size


def float_to_u16fp(v: float) -> int:
    """0..1 的浮点数 -> 16 位无符号定点数（与 Binary.u16FixedPointToFloat 相反）。"""
    if v >= 1.0:
        return 0xFFFF
    if v <= 0.0:
        return 0
    return min(int(v * 65536), 0xFFFE)


def float_to_i16fp(v: float) -> int:
    """-1..1 的浮点数 -> 16 位有符号定点数（与 Binary.i16FixedPointToFloat 相反）。"""
    if v >= 1.0:
        return 0x7FFF
    if v <= -1.0:
        return -0x8000
    return int(v * 0x8000)


def encode_touch(action, x, y, screen_w, screen_h, pressure=None,
                 pointer_id=POINTER_ID_GENERIC_FINGER, action_button=0, buttons=0) -> bytes:
    if pressure is None:
        pressure = 0.0 if action == ACTION_UP else 1.0
    return _TOUCH.pack(TYPE_INJECT_TOUCH_EVENT, action, pointer_id & 0xFFFFFFFFFFFFFFFF,
                       int(x), int(y), int(screen_w), int(screen_h),
                       float_to_u16fp(pressure), action_button, buttons)


def encode_keycode(action, keycode, repeat=0, meta_state=0) -> bytes:
    return _KEY.pack(TYPE_INJECT_KEYCODE, action, keycode, repeat, meta_state)


def encode_scroll(x, y, screen_w, screen_h, hscroll, vscroll, buttons=0) -> bytes:
    """hscroll / vscroll 取值 -16..16（正数 vscroll = 向上滚）。"""
    return _SCROLL.pack(TYPE_INJECT_SCROLL_EVENT, int(x), int(y), int(screen_w), int(screen_h),
                        float_to_i16fp(hscroll / 16.0), float_to_i16fp(vscroll / 16.0), buttons)


def encode_key_press(keycode) -> bytes:
    """按下再抬起一个按键。"""
    return encode_keycode(KEY_ACTION_DOWN, keycode) + encode_keycode(KEY_ACTION_UP, keycode)


# ---- 视频流（Streamer.java） ----
PACKET_FLAG_SESSION = 1 << 63
PACKET_FLAG_CONFIG = 1 << 62
PACKET_FLAG_KEY_FRAME = 1 << 61
CODEC_ID_H264 = 0x68323634  # "h264"


def parse_header12(header: bytes):
    """解析 12 字节的包头。
    返回 ("session", width, height) 或 ("packet", pts, size, is_config, is_key)。
    """
    if len(header) != 12:
        raise ValueError("header must be 12 bytes")
    if header[0] & 0x80:
        _flags, w, h = struct.unpack(">III", header)
        return ("session", w, h)
    pts_flags, size = struct.unpack(">QI", header)
    is_config = bool(pts_flags & PACKET_FLAG_CONFIG)
    is_key = bool(pts_flags & PACKET_FLAG_KEY_FRAME)
    pts = pts_flags & ~(PACKET_FLAG_CONFIG | PACKET_FLAG_KEY_FRAME)
    return ("packet", pts, size, is_config, is_key)


def norm_to_pixel(fx: float, fy: float, w: int, h: int):
    """比例坐标（0..1）换算成某台设备的像素坐标。"""
    fx = min(max(fx, 0.0), 1.0)
    fy = min(max(fy, 0.0), 1.0)
    return round(fx * (w - 1)), round(fy * (h - 1))
