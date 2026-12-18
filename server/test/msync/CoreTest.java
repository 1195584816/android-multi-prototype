package msync;

import java.util.ArrayList;
import java.util.List;

/** 不开网络的核心测试：模拟设备忙（注入被拖后），检查写进事件的时间间隔和发送时一样。 */
public final class CoreTest {
    static final class FakeClock implements Core.Clock {
        long now = 1_000_000;

        public long nowMs() {
            return now;
        }

        public void sleepMs(long ms) {
            now += ms;
        }
    }

    static void check(boolean ok, String msg) {
        if (!ok) {
            throw new AssertionError(msg);
        }
    }

    public static void main(String[] args) throws Exception {
        final FakeClock clock = new FakeClock();
        final List<long[]> got = new ArrayList<>();
        Core.Sink sink = new Core.Sink() {
            public void touch(int a, int x, int y, float p, long down, long ev) {
                got.add(new long[]{a, x, y, down, ev});
            }

            public void key(int a, int c, int r, int m, long down, long ev) {
                got.add(new long[]{100 + a, c, 0, down, ev});
            }

            public void scroll(int x, int y, float h, float v, long ev) {
                got.add(new long[]{200, x, y, ev, ev});
            }
        };
        Core core = new Core(sink, clock, 50);
        long[] sendMs = {0, 16, 33, 49, 66, 83, 100};
        long[] arriveDelay = {5, 40, 2, 70, 3, 3, 90};   // 网络和设备忙造成的到达延迟，乱的
        for (int i = 0; i < sendMs.length; i++) {
            long arrival = 1_000_000 + sendMs[i] + arriveDelay[i];
            if (clock.now < arrival) {
                clock.now = arrival;
            }
            int action = i == 0 ? 0 : (i == sendMs.length - 1 ? 1 : 2);
            core.touch(action, 100, 200 + i * 10, 1f, (5_000_000 + sendMs[i]) * 1000);
        }
        check(got.size() == sendMs.length, "count " + got.size());
        long base = got.get(0)[4];
        for (int i = 0; i < sendMs.length; i++) {
            long rel = got.get(i)[4] - base;
            check(rel == sendMs[i], "event " + i + " spacing " + rel + " != " + sendMs[i]);
            check(got.get(i)[3] == base, "downTime");
        }
        check(core.reanchors == 0, "no reanchor within gesture (" + core.reanchors + ")");

        // 设备卡了 2 秒：落后超过 MAX_LAG_MS，重新对表，不会一直延迟下去
        clock.now += 2000;
        core.touch(0, 1, 1, 1f, (5_000_000 + 200) * 1000);
        core.touch(1, 1, 1, 1f, (5_000_000 + 216) * 1000);
        long[] d = got.get(got.size() - 2), u = got.get(got.size() - 1);
        check(u[4] - d[4] == 16, "after reanchor spacing " + (u[4] - d[4]));
        check(d[4] - clock.now <= 50, "not lagging");

        // 没按下就来的移动被丢掉
        int before = got.size();
        core.touch(2, 5, 5, 1f, (5_000_000 + 300) * 1000);
        check(got.size() == before, "stray move dropped");

        // 两次按下之间没有抬起：补一个取消
        core.touch(0, 1, 1, 1f, (5_000_000 + 4000) * 1000);
        core.touch(0, 2, 2, 1f, (5_000_000 + 4010) * 1000);
        check(got.get(got.size() - 2)[0] == 3, "cancel inserted");

        // 第 6 版：trace 每个事件一行，事件时间戳 = 目标时间，调用时刻不早于目标时间
        java.io.StringWriter sw = new java.io.StringWriter();
        Core c2 = new Core(sink, clock, 50);
        c2.trace = sw;
        c2.touch(0, 10, 20, 1f, 7_000_000_000L);
        c2.touch(2, 10, 40, 1f, 7_000_016_000L);
        c2.touch(1, 10, 40, 1f, 7_000_032_000L);
        c2.key(0, 4, 0, 0, 7_000_100_000L);
        String[] lines = sw.toString().trim().split("\n");
        check(lines.length == 4, "trace lines " + lines.length);
        String[] f = lines[1].split(" ");
        check(f[0].equals("T") && f[1].equals("2") && f[3].equals("40"), "trace fields " + lines[1]);
        check(Long.parseLong(f[4]) == 7_000_016, "sender ms " + f[4]);
        check(Long.parseLong(f[6]) >= Long.parseLong(f[5]), "call >= target");
        long t0 = Long.parseLong(lines[0].split(" ")[5]);
        check(Long.parseLong(f[5]) - t0 == 16, "trace target spacing");
        check(lines[3].startsWith("K 0 4 "), "key trace " + lines[3]);
        System.out.println("CoreTest OK");
    }
}
