"""自己的注入服务 msync 的消息格式（和 server/src/msync/Core.java 对应，大端序）。

和 scrcpy 协议最大的不同：每条消息都带着电脑上发送时的时间（微秒）。
设备按这个时间安排注入，所以各台收到的触摸事件间隔完全一样。"""
import struct
import time

MSG_TOUCH, MSG_KEY, MSG_SCROLL, MSG_PING, MSG_CONFIG = 1, 2, 3, 4, 5

_TOUCH = struct.Struct(">BBiiHq")      # 20 字节
_KEY = struct.Struct(">BBiiiq")        # 22 字节
_SCROLL = struct.Struct(">Biiffq")     # 25 字节
_PING = struct.Struct(">Bq")           # 9 字节
_CONFIG = struct.Struct(">Bi")         # 5 字节
_PONG = struct.Struct(">Bqqiiii")
PONG_SIZE = _PONG.size


def now_us() -> int:
    return time.perf_counter_ns() // 1000


def encode_touch(action, x, y, t_us, pressure=1.0) -> bytes:
    p = 0 if action == 1 else max(0, min(0xFFFF, int(pressure * 0xFFFF)))
    return _TOUCH.pack(MSG_TOUCH, action, int(x), int(y), p, int(t_us))


def encode_key(action, keycode, t_us, repeat=0, meta=0) -> bytes:
    return _KEY.pack(MSG_KEY, action, keycode, repeat, meta, int(t_us))


def encode_scroll(x, y, h, v, t_us) -> bytes:
    return _SCROLL.pack(MSG_SCROLL, int(x), int(y), float(h), float(v), int(t_us))


def encode_ping(t_us) -> bytes:
    return _PING.pack(MSG_PING, int(t_us))


def encode_config(buffer_ms) -> bytes:
    return _CONFIG.pack(MSG_CONFIG, int(buffer_ms))


def decode_pong(data: bytes) -> dict:
    typ, echo, uptime, injected, late, max_late, reanchors = _PONG.unpack(data)
    if typ != MSG_PING:
        raise ValueError(f"不是探测回复: {typ}")
    return dict(echo_us=echo, uptime_ms=uptime, injected=injected, late=late,
                max_late_ms=max_late, reanchors=reanchors)


def decode_messages(data: bytes):
    """把客户端发出的字节流拆回消息（测试用）。返回 [(类型, 字段...)]。"""
    out, i = [], 0
    sizes = {MSG_TOUCH: _TOUCH, MSG_KEY: _KEY, MSG_SCROLL: _SCROLL, MSG_PING: _PING, MSG_CONFIG: _CONFIG}
    while i < len(data):
        st = sizes[data[i]]
        out.append(st.unpack_from(data, i))
        i += st.size
    return out
