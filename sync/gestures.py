"""把滚轮和松手变成对所有实例都一致的触摸手势。

为什么需要：安卓根据"手指松开前的速度"决定列表要不要继续惯性滚动。这个速度是每台实例
用自己收到事件的时间算的；某台实例忙的时候（比如在给预览编码视频），事件会挤在一起到达，
它算出的速度就偏大，多滚一段。所以这里做两件事：
  1. 滚轮连续滚几格时，手指一直按着，只做一次连续拖动，最后只松一次手；
  2. 松手前让手指静止一段时间（远超安卓的 40 毫秒判停时间），各台算出的速度都是 0，
     不会出现有的惯性滚动、有的不滚。

第 6 版又找到一个更大的来源（见 TouchShaper）：列表“接管”拖动的那一刻各台不一样。

这个模块不依赖界面库：调度函数 after(ms, fn) 和发送函数 touch(action, fx, fy) 由外面传入，方便测试。
"""
import time

import scrcpy_proto as P

TICK_MS = 16            # 手指移动的节拍
WHEEL_STEP = 0.10       # 每格滚轮移动屏幕高度的 10%
WHEEL_SPEED = 0.0125    # 每个节拍最多移动屏幕高度的 1.25%（一格 8 拍，约 130 毫秒）
WHEEL_IDLE_MS = 1000    # 停止滚动多久后松手。1 秒内接着滚都算同一次拖动（手指一直按着）
STILL_MS = 150          # 松手前静止的时间：先等这么久再补一次原地移动，再等这么久松手（第 4 版从 120 加到 150，给忙的实例多留余量）
Y_MIN, Y_MAX = 0.05, 0.95
Y_START_LO, Y_START_HI = 0.15, 0.85
WHEEL_TAKEOVER_EXTRA = 0.0315  # 第 6 版：列表接管时会吃掉开头一小段距离（见 TouchShaper），滚轮多拖这么多补回来

# ---- 第 6 版：TouchShaper 的参数 ----
TAKEOVER_DIST = 0.03    # 按下后先攒够这么远（屏幕高度的 3%，720x1280 上约 38 像素）再一次发出去，
                        # 一定超过安卓的“开始拖动”阈值（8dp，320dpi 上 16 像素）
TAKEOVER_MIN_MS = 40    # 而且离按下至少这么久：超过安卓触摸重采样的 20 毫秒上限，这一步不会被外推
TAKEOVER_HOLD_MS = 150  # 发出那一步后停这么久再继续：保证它单独被列表处理（实例 20fps 时一帧 50 毫秒）


class TouchShaper:
    """第 6 版：让列表“接管拖动”的那一刻在每台实例上都一样。

    第 5 版报告里，即使注入时间完全一致、松手前也停稳了，各台的落点还是差 16、32 像素这样
    一格移动的整数倍。原因在安卓的列表（RecyclerView、ScrollView 等）：
      手指按在列表里的一项上时，先由那一项处理；手指移动超过“开始拖动”的阈值后，列表才接管，
      并且从接管那一刻的手指位置开始算滚动，之前走过的距离不算。
      而应用不是来一个事件处理一个，是每一帧把这段时间到的移动事件攒成一批一起处理，
      接管位置取的是这一批里最后一个点。实例 20fps 时一帧 50 毫秒，一批里有 2 到 4 个移动，
      哪几个分在同一批取决于各台的帧节拍，所以各台“不算的那段距离”差 1 到 3 格移动。
    办法：按下后先不发小步移动，攒够 TAKEOVER_DIST（一定超过阈值）再一次发出，
    然后停 TAKEOVER_HOLD_MS，让这一步单独成为一批，各台都在同一个位置接管；之后正常发。
    停的这段时间里鼠标的移动不会丢，停完后把最新位置发出去。点击（移动很小就松手）不受影响。

    touch(action, fx, fy) 是下一层（通常是 Broadcaster.touch）；size() 返回主控画面的 (宽, 高)，
    用来把横向距离换算成和纵向一样的像素比例。hold_ms=0 时完全关闭，原样转发。
    """

    def __init__(self, after, touch, size=None, hold_ms=TAKEOVER_HOLD_MS, dist=TAKEOVER_DIST,
                 min_ms=TAKEOVER_MIN_MS, now=time.monotonic):
        self.after = after
        self.next = touch
        self.size = size or (lambda: (9, 16))
        self.hold_ms = hold_ms
        self.dist = dist
        self.min_ms = min_ms
        self.now = now
        self.state = "idle"      # idle / armed（按下了还没接管）/ hold（刚接管，停着）/ free（正常转发）
        self.down_pos = None
        self.down_at = 0.0
        self.latest = None       # armed、hold 期间最新的位置
        self.sent = None         # 最后一次真正发出去的位置
        self.pending_up = None   # hold 期间来了抬起：等停完再发
        self._token = 0
        self.takeovers = 0       # 统计：接管了几次（测试和诊断用）

    @property
    def enabled(self):
        return self.hold_ms > 0

    def _far(self, pos):
        w, h = self.size()
        ax = abs(pos[0] - self.down_pos[0]) * (w / h if h else 1.0)
        ay = abs(pos[1] - self.down_pos[1])
        return max(ax, ay) > self.dist

    def touch(self, action, fx, fy):
        if not self.enabled:
            return self.next(action, fx, fy)
        pos = (fx, fy)
        if action == P.ACTION_DOWN:
            self._flush_up()                 # 上一次还没发完的抬起先补上，保证成对
            self._token += 1
            self.state = "armed"
            self.down_pos = self.sent = pos
            self.latest = None
            self.down_at = self.now()
            return self.next(action, fx, fy)
        if action == P.ACTION_MOVE:
            if self.state == "armed":
                self.latest = pos
                if self._far(pos):
                    waited = (self.now() - self.down_at) * 1000
                    if waited >= self.min_ms:
                        self._takeover()
                    else:
                        tok = self._token
                        self.after(int(self.min_ms - waited) + 1,
                                   lambda: tok == self._token and self.state == "armed" and self._takeover())
                return
            if self.state == "hold":
                self.latest = pos
                return
            if self.state == "free":
                self.sent = pos
                return self.next(action, fx, fy)
            return  # idle：没有按下，忽略
        if action == P.ACTION_UP:
            if self.state == "hold":
                self.pending_up = pos
                return
            if self.state == "armed" and self.latest is not None and self._far(self.latest):
                # 很快的一甩（还没到 TAKEOVER_MIN_MS 就松手）：先接管，停完再抬起
                self._takeover()
                self.pending_up = pos
                return
            # 点击或很小的移动：不用接管，直接抬起
            self.state = "idle"
            self._token += 1
            return self.next(action, fx, fy)
        return self.next(action, fx, fy)

    def _jump_point(self, latest):
        """接管那一步发到哪里：从按下点朝手指方向正好走 dist（不超过手指当前位置）。
        固定距离而不是直接发最新位置：鼠标拖得快时，前 40 毫秒可能已经走了很远，
        这段距离列表不会滚，固定成 dist 后每次只“吃掉”同样一小段（滚轮用 WHEEL_TAKEOVER_EXTRA 补回）。"""
        w, h = self.size()
        k = w / h if h else 1.0
        dx = (latest[0] - self.down_pos[0]) * k
        dy = latest[1] - self.down_pos[1]
        m = max(abs(dx), abs(dy))
        if m <= self.dist * 1.05:
            return latest
        f = self.dist * 1.05 / m      # 多走 5%，保证一定超过阈值
        return (self.down_pos[0] + dx * f / k, self.down_pos[1] + dy * f)

    def _takeover(self):
        self.state = "hold"
        self.takeovers += 1
        pos = self._jump_point(self.latest)
        self.sent = pos
        self.next(P.ACTION_MOVE, *pos)
        tok = self._token
        self.after(self.hold_ms, lambda: self._end_hold(tok))

    def _end_hold(self, tok):
        if tok != self._token or self.state != "hold":
            return
        self.state = "free"
        if self.latest is not None and self.latest != self.sent:
            self.sent = self.latest
            self.next(P.ACTION_MOVE, *self.latest)
        self.latest = None
        if self.pending_up is not None:
            up, self.pending_up = self.pending_up, None
            if up != self.sent:
                self.next(P.ACTION_MOVE, *up)
            self.state = "idle"
            self._token += 1
            self.next(P.ACTION_UP, *up)

    def _flush_up(self):
        if self.pending_up is not None:
            up, self.pending_up = self.pending_up, None
            self.state = "idle"
            self.next(P.ACTION_UP, *up)

    def busy(self):
        """True：还有没发完的动作（停着等接管完成）。"""
        return self.state == "hold"


class SteadyRelease:
    """松手前先停稳：原地停 STILL_MS，补一次原地移动，再停 STILL_MS，然后抬起。
    期间如果又要按下，先立刻抬起，保证每台实例收到的按下和抬起成对。"""

    def __init__(self, after, touch):
        self.after = after
        self.touch = touch
        self.pending = None  # (token, fx, fy)
        self._token = 0

    @property
    def busy(self):
        return self.pending is not None

    def start(self, fx, fy, on_done=None):
        self._token += 1
        tok = self._token
        self.pending = (tok, fx, fy)
        self.after(STILL_MS, lambda: self._still_move(tok))
        self.after(2 * STILL_MS, lambda: self._up(tok, on_done))

    def _still_move(self, tok):
        if self.pending and self.pending[0] == tok:
            self.touch(P.ACTION_MOVE, self.pending[1], self.pending[2])

    def _up(self, tok, on_done):
        if self.pending and self.pending[0] == tok:
            _, fx, fy = self.pending
            self.pending = None
            self.touch(P.ACTION_UP, fx, fy)
            if on_done:
                on_done()

    def finish_now(self):
        """马上抬起（新的按下要来了）。"""
        if self.pending:
            _, fx, fy = self.pending
            self.pending = None
            self.touch(P.ACTION_UP, fx, fy)


class WheelDragger:
    """滚轮 = 按住手指慢速拖动。连续滚几格就接着往同一个方向拖，停止滚动后停稳再松手。
    拖到屏幕边上还没拖完时，停稳松手，再从另一头按下继续拖。"""

    def __init__(self, after, touch, now=time.monotonic, takeover_extra=0.0):
        self.after = after
        self.touch = touch
        self.now = now
        self.takeover_extra = takeover_extra   # 配合 TouchShaper 用时传 WHEEL_TAKEOVER_EXTRA
        self.release = SteadyRelease(after, touch)
        self.down = False
        self.x = 0.5
        self.y = 0.5
        self.remaining = 0.0     # 还要拖的距离（带方向，比例坐标）
        self.idle_since = None
        self._ticking = False

    @property
    def busy(self):
        return self.down or self.release.busy or self.remaining != 0

    def notch(self, fx, fy, direction):
        """direction>0：滚轮向上（看上面的内容，手指往下拖）；<0 相反。"""
        if not self.busy:
            self.x = fx
            y = min(max(fy, Y_START_LO), Y_START_HI)
            # 起点离要去的那条边至少留两格的距离，免得刚按下就要换手
            self.y = min(y, Y_MAX - 2 * WHEEL_STEP) if direction > 0 else max(y, Y_MIN + 2 * WHEEL_STEP)
        elif self.remaining and (direction > 0) != (self.remaining > 0):
            self.remaining = 0.0  # 反方向滚：先停下，再按新方向
        sign = 1 if direction > 0 else -1
        if not self.down and not self.release.busy and self.remaining == 0:
            self.remaining += self.takeover_extra * sign   # 新的一次拖动：补上列表接管时吃掉的距离
        self.remaining += WHEEL_STEP * sign
        self.idle_since = None
        self._ensure_tick()

    def _ensure_tick(self):
        if not self._ticking:
            self._ticking = True
            self.after(0, self._tick)

    def _tick(self):
        self._ticking = False
        if self.release.busy:          # 正在松手，等它结束再继续
            if self.remaining:
                self._ticking = True
                self.after(TICK_MS, self._tick)
            return
        if self.remaining:
            if not self.down:
                self._press()
            sign = 1 if self.remaining > 0 else -1
            limit = Y_MAX if sign > 0 else Y_MIN
            step = min(abs(self.remaining), WHEEL_SPEED, abs(limit - self.y))
            if step <= 1e-9:            # 到屏幕边了：停稳松手，换到另一头再按
                self._lift(regrab_from=Y_START_LO if sign > 0 else Y_START_HI)
                return
            self.y += sign * step
            self.remaining -= sign * step
            if abs(self.remaining) < 1e-9:
                self.remaining = 0.0
            self.touch(P.ACTION_MOVE, self.x, self.y)
            self.idle_since = None
        elif self.down:
            if self.idle_since is None:
                self.idle_since = self.now()
            elif (self.now() - self.idle_since) * 1000 >= WHEEL_IDLE_MS - STILL_MS:
                # 已经静止了一段时间，再交给 SteadyRelease 停稳松手
                self._lift()
                return
        else:
            return
        self._ticking = True
        self.after(TICK_MS, self._tick)

    def _press(self):
        self.touch(P.ACTION_DOWN, self.x, self.y)
        self.down = True

    def _lift(self, regrab_from=None):
        self.down = False

        def done():
            if regrab_from is not None:
                self.y = regrab_from
            if self.remaining:
                self._ensure_tick()

        self.release.start(self.x, self.y, done)
        if self.remaining:
            self._ticking = True
            self.after(TICK_MS, self._tick)

    def try_finish(self):
        """用户要点击了：手指已经静止够久（松手不会有惯性）就马上抬起，返回 True；
        还在拖动中就返回 False，这次点击先忽略。"""
        if self.remaining:
            return False
        if self.release.busy:
            self.release.finish_now()
            return True
        if not self.down:
            return True
        if self.idle_since is not None and (self.now() - self.idle_since) * 1000 >= STILL_MS:
            self.touch(P.ACTION_UP, self.x, self.y)
            self.down = False
            return True
        return False

    def cancel(self):
        """立刻结束（关闭窗口时用）。"""
        self.remaining = 0.0
        if self.release.busy:
            self.release.finish_now()
        elif self.down:
            self.touch(P.ACTION_UP, self.x, self.y)
        self.down = False


class MotionHistory:
    """记录一次按下以来的鼠标位置：判断是点击还是拖动，以及松手时鼠标是不是已经停下。"""

    def __init__(self, window_s=0.1, now=time.monotonic):
        self.window = window_s
        self.now = now
        self.clear()

    def clear(self):
        self.points = []
        self.start = None
        self.max_dist = 0.0

    def add(self, fx, fy):
        t = self.now()
        if self.start is None:
            self.start = (fx, fy)
        self.max_dist = max(self.max_dist, abs(fx - self.start[0]), abs(fy - self.start[1]))
        self.points.append((t, fx, fy))
        while self.points and self.points[0][0] < t - 1.0:
            self.points.pop(0)

    def last(self):
        return self.points[-1][1:] if self.points else None

    def was_drag(self, threshold=0.02):
        """手指离开按下位置的最远距离是否超过 threshold。
        没超过就是点击：点击必须马上抬起，否则停稳的那段时间会被安卓当成长按。"""
        return self.max_dist > threshold

    def moved_recently(self, fx, fy, threshold=0.01):
        """最近 window 秒内鼠标移动的距离是否超过 threshold（比例坐标）。"""
        t = self.now()
        recent = [(x, y) for (pt, x, y) in self.points if t - pt <= self.window]
        return any(abs(x - fx) > threshold or abs(y - fy) > threshold for x, y in recent)
