package msync;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;

/**
 * 一控多的注入核心，不依赖安卓，可以在电脑上的 Java 里测试。
 *
 * 为什么要自己写：scrcpy 服务端在“注入那一刻”读设备时钟当作触摸事件的时间。
 * 实例忙或者被限 CPU 时，几个移动事件会挤在一起才注入，安卓算出来的滑动速度就变了，
 * 各台惯性滑动的距离也就不一样。这里改成用电脑发送时记下的时间：
 * 每台设备在手势开始时对一次表（发送时间 + 固定缓冲 = 本机时间），之后每个事件都等到
 * 对应的本机时间再注入，并且把这个时间写进事件。这样不管设备什么时候真正处理到，
 * 每台收到的事件间隔都和电脑上一样。
 *
 * 协议（大端）：连接后服务端先发 1 个字节 0。之后客户端发消息：
 *   1 触摸   action u8, x i32, y i32, pressure u16, t_us i64
 *   2 按键   action u8, keycode i32, repeat i32, meta i32, t_us i64
 *   3 滚轮   x i32, y i32, h f32, v f32, t_us i64
 *   4 探测   t_us i64   回复: 4, t_us i64, uptime_ms i64, injected i32, late i32, max_late_ms i32, reanchors i32
 *   5 设置   buffer_ms i32
 *
 * 第 6 版：可以把每个事件的发送时间、目标时间、实际调用注入的时刻和调用结束的时刻写进记录文件
 * （trace），用来查偏差到底出在哪一层。格式见 traceLine。
 */
public final class Core {

    public interface Sink {
        void touch(int action, int x, int y, float pressure, long downTime, long eventTime) throws Exception;

        void key(int action, int keycode, int repeat, int meta, long downTime, long eventTime) throws Exception;

        void scroll(int x, int y, float h, float v, long eventTime) throws Exception;
    }

    public interface Clock {
        long nowMs();

        void sleepMs(long ms) throws InterruptedException;
    }

    public static final int MSG_TOUCH = 1, MSG_KEY = 2, MSG_SCROLL = 3, MSG_PING = 4, MSG_CONFIG = 5;
    public static final int ACTION_DOWN = 0, ACTION_UP = 1, ACTION_MOVE = 2, ACTION_CANCEL = 3;
    /** 超过这个时间没有操作、也没有按着的手指，下一个事件重新对表。 */
    public static final long IDLE_REANCHOR_MS = 1000;
    /** 设备落后太多（比如卡了一下）时重新对表，免得之后一直延迟。 */
    public static final long MAX_LAG_MS = 300;
    /** 注入晚于目标时间多少毫秒算“晚了”，只用于统计。 */
    public static final long LATE_MS = 8;

    private final Sink sink;
    private final Clock clock;
    private long bufferMs;

    private boolean anchored = false;
    private long offset = 0;          // 本机时间 = 发送时间(ms) + offset
    private long lastTarget = Long.MIN_VALUE;
    private long lastActivity = Long.MIN_VALUE;
    private boolean pointerDown = false;
    private long touchDownTime = 0;
    private long keyDownTime = 0;

    public int injected = 0, late = 0, reanchors = 0;
    public long maxLateMs = 0;
    /** 第 6 版：不为 null 时每个事件写一行记录。 */
    public java.io.Writer trace;
    private long lastSenderMs;

    public Core(Sink sink, Clock clock, long bufferMs) {
        this.sink = sink;
        this.clock = clock;
        this.bufferMs = bufferMs;
    }

    public long bufferMs() {
        return bufferMs;
    }

    /** 把发送时间换成本机的注入时间，必要时重新对表。 */
    long target(long senderUs) {
        long t = senderUs / 1000;
        lastSenderMs = t;
        long now = clock.nowMs();
        boolean idle = !pointerDown && (lastActivity == Long.MIN_VALUE || now - lastActivity > IDLE_REANCHOR_MS);
        long tgt = t + offset;
        if (!anchored || idle || tgt < now - MAX_LAG_MS || tgt > now + bufferMs + 500) {
            if (anchored) {
                reanchors++;
            }
            anchored = true;
            offset = now + bufferMs - t;
            tgt = t + offset;
        }
        if (lastTarget != Long.MIN_VALUE && tgt < lastTarget) {
            tgt = lastTarget;  // 时间不能倒退
        }
        lastTarget = tgt;
        return tgt;
    }

    private void waitFor(long tgt) throws InterruptedException {
        long d = tgt - clock.nowMs();
        if (d > 0) {
            clock.sleepMs(d);
        }
        long lateBy = clock.nowMs() - tgt;
        if (lateBy > LATE_MS) {
            late++;
        }
        if (lateBy > maxLateMs) {
            maxLateMs = lateBy;
        }
        injected++;
    }

    public void touch(int action, int x, int y, float pressure, long senderUs) throws Exception {
        if (action == ACTION_DOWN && pointerDown) {
            // 上一次手势没收到抬起（比如电脑端出错），先补一个取消
            long t = Math.max(lastTarget, clock.nowMs());
            sink.touch(ACTION_CANCEL, x, y, 0f, touchDownTime, t);
            pointerDown = false;
        }
        if (action != ACTION_DOWN && !pointerDown) {
            return;  // 没有按下就来的移动/抬起，丢掉
        }
        long tgt = target(senderUs);
        waitFor(tgt);
        if (action == ACTION_DOWN) {
            touchDownTime = tgt;
            pointerDown = true;
        }
        long call = clock.nowMs();
        sink.touch(action, x, y, pressure, touchDownTime, tgt);
        traceLine('T', action, x, y, tgt, call);
        if (action == ACTION_UP || action == ACTION_CANCEL) {
            pointerDown = false;
        }
        lastActivity = clock.nowMs();
    }

    public void key(int action, int keycode, int repeat, int meta, long senderUs) throws Exception {
        long tgt = target(senderUs);
        waitFor(tgt);
        if (action == 0) {
            keyDownTime = tgt;
        }
        long call = clock.nowMs();
        sink.key(action, keycode, repeat, meta, keyDownTime, tgt);
        traceLine('K', action, keycode, 0, tgt, call);
        lastActivity = clock.nowMs();
    }

    public void scroll(int x, int y, float h, float v, long senderUs) throws Exception {
        long tgt = target(senderUs);
        waitFor(tgt);
        long call = clock.nowMs();
        sink.scroll(x, y, h, v, tgt);
        traceLine('S', 0, x, y, tgt, call);
        lastActivity = clock.nowMs();
    }

    /**
     * 记录一行：类型 动作 x y 发送时间ms 目标时间(=事件时间戳)ms 调用注入时刻ms 调用结束时刻ms。
     * 目标时间是写进事件的时间；调用时刻减目标时间就是“晚到”多少。时间都是设备开机后的毫秒数，
     * 发送时间是电脑上的毫秒数，只用来对比同一个操作在各台上的记录。
     */
    private void traceLine(char type, int action, int a, int b, long tgt, long call) {
        if (trace == null) {
            return;
        }
        try {
            trace.write(type + " " + action + " " + a + " " + b + " " + lastSenderMs + " " + tgt + " " + call
                    + " " + clock.nowMs() + "\n");
            // 第 7 版：每个手势结束（抬起）和每次按键后写进文件，进程被提前结束时记录也不会丢
            if (type != 'T' || action == 1) {
                trace.flush();
            }
        } catch (IOException e) {
            trace = null;
        }
    }

    /** 一直读到连接断开。 */
    public void serve(DataInputStream in, DataOutputStream out) throws Exception {
        out.writeByte(0);
        out.flush();
        while (true) {
            int type;
            try {
                type = in.readUnsignedByte();
            } catch (EOFException e) {
                return;
            }
            switch (type) {
                case MSG_TOUCH: {
                    int action = in.readUnsignedByte();
                    int x = in.readInt(), y = in.readInt();
                    float p = in.readUnsignedShort() / 65535f;
                    touch(action, x, y, p, in.readLong());
                    break;
                }
                case MSG_KEY: {
                    int action = in.readUnsignedByte();
                    int code = in.readInt(), repeat = in.readInt(), meta = in.readInt();
                    key(action, code, repeat, meta, in.readLong());
                    break;
                }
                case MSG_SCROLL: {
                    int x = in.readInt(), y = in.readInt();
                    float h = in.readFloat(), v = in.readFloat();
                    scroll(x, y, h, v, in.readLong());
                    break;
                }
                case MSG_PING: {
                    long t = in.readLong();
                    synchronized (out) {
                        out.writeByte(MSG_PING);
                        out.writeLong(t);
                        out.writeLong(clock.nowMs());
                        out.writeInt(injected);
                        out.writeInt(late);
                        out.writeInt((int) Math.min(maxLateMs, Integer.MAX_VALUE));
                        out.writeInt(reanchors);
                        out.flush();
                    }
                    break;
                }
                case MSG_CONFIG:
                    bufferMs = Math.max(0, Math.min(1000, in.readInt()));
                    break;
                default:
                    throw new IOException("unknown message type " + type);
            }
        }
    }
}
