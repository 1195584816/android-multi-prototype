"""第 6 版：在电脑上模拟“安卓列表怎样处理一串触摸事件”，用来复现和验证偏差的来源。

模拟的是 Android RecyclerView / ScrollView 的公开行为：
  1. 应用每一帧才处理一次输入：这一帧之前到达的移动事件攒成一批，列表只看这一批的最后一个点；
     按下和抬起不攒批，到了就处理（抬起前会先把攒着的那批处理掉）。
  2. 手指按在列表里的某一项上时，先由那一项处理。手指离按下位置超过 touch_slop 后，
     列表在处理那一批时“接管”拖动，并把那一批最后一个点当作起点，之前走过的距离不算滚动。
  3. 接管后的每一批：滚动距离 = 上一批最后一个点 - 这一批最后一个点。
  4. 停稳再松手时没有惯性，最终位置就是累计的滚动距离。

帧的节拍（phase）和每帧的延迟（实例忙时帧会晚）是随机的，每台实例不一样。
没有模拟触摸重采样（ro.input.resampling），第 6 版的实例默认把它关掉。
"""
import heapq
import random

DOWN, UP, MOVE = 0, 1, 2


class VirtualClock:
    """假的 after(ms, fn) 和 now()，按虚拟时间执行，记录每个事件的发出时间。"""

    def __init__(self):
        self.t = 0.0          # 毫秒
        self._q = []
        self._n = 0

    def now(self):
        return self.t / 1000.0

    def after(self, ms, fn):
        self._n += 1
        heapq.heappush(self._q, (self.t + max(0, ms), self._n, fn))

    def run(self, until_ms=60000):
        while self._q and self._q[0][0] <= until_ms:
            t, _, fn = heapq.heappop(self._q)
            self.t = max(self.t, t)
            fn()


def simulate_list(events, height_px=1280, frame_ms=50.0, phase_ms=0.0, jitter_ms=0.0,
                  touch_slop_px=16, rng=None):
    """events: [(t_ms, action, fy)]，fy 是 0..1 的比例坐标。返回列表最终滚动了多少像素。"""
    rng = rng or random.Random(0)
    scroll = 0
    initial = last = None
    dragging = False
    pending = []           # 攒着的移动（像素 y）
    frame_k = 0

    def frame_time(k):
        return phase_ms + k * frame_ms + rng.uniform(0, jitter_ms)

    next_frame = frame_time(0)

    def consume_batch():
        nonlocal scroll, last, dragging, pending
        if not pending or initial is None:
            pending = []
            return
        y = pending[-1]
        pending = []
        if not dragging:
            if abs(y - initial) > touch_slop_px:
                dragging = True
                last = y          # 接管：从这里开始算，之前的距离不算
            return
        scroll += last - y
        last = y

    for t, action, fy in sorted(events, key=lambda e: e[0]):
        y = round(fy * height_px)
        while next_frame <= t:      # 这个事件到达之前的帧：处理攒着的那批
            consume_batch()
            frame_k += 1
            next_frame = max(frame_time(frame_k), next_frame + 1)
        if action == DOWN:
            initial = last = y
            dragging = False
            pending = []
        elif action == MOVE:
            pending.append(y)
        elif action == UP:
            consume_batch()
            initial = None
            dragging = False
    return scroll


def record(clock):
    """返回 (touch 函数, 事件列表)：touch 记录 (虚拟时间毫秒, 动作, y)。"""
    events = []

    def touch(action, fx, fy):
        events.append((clock.t, action, fy))
    return touch, events


def spread(events, devices=3, trials=40, seed=1, **kw):
    """同一串事件给 devices 台实例（帧节拍随机）各模拟一次，重复 trials 轮。
    返回每轮各台之间最大差值（像素）的列表。"""
    rng = random.Random(seed)
    out = []
    for _ in range(trials):
        res = []
        for _d in range(devices):
            res.append(simulate_list(events, phase_ms=rng.uniform(0, kw.get("frame_ms", 50.0)),
                                     rng=random.Random(rng.random()), **kw))
        out.append(max(res) - min(res))
    return out
