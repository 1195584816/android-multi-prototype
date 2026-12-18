package msync;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.FileWriter;
import java.io.PrintWriter;
import java.net.ServerSocket;
import java.net.Socket;

/**
 * 电脑上测试用：用 TCP 代替安卓的本地 socket，把“注入”的事件写进文件。
 * 用法：java -cp 目录 msync.TestMain 端口 记录文件 缓冲毫秒 [每个事件的额外延迟毫秒(模拟设备卡顿, 逗号分隔循环)] [trace 文件]
 * 记录每行：kind action x y downTime eventTime wallNow
 */
public final class TestMain {
    public static void main(String[] args) throws Exception {
        int port = Integer.parseInt(args[0]);
        final PrintWriter log = new PrintWriter(new FileWriter(args[1], true), true);
        long buffer = Long.parseLong(args[2]);
        String[] stalls = args.length > 3 ? args[3].split(",") : new String[]{"0"};
        final long[] stall = new long[stalls.length];
        for (int i = 0; i < stalls.length; i++) {
            stall[i] = Long.parseLong(stalls[i]);
        }
        final long t0 = System.nanoTime();
        final int[] n = {0};
        Core.Clock clock = new Core.Clock() {
            public long nowMs() {
                return (System.nanoTime() - t0) / 1_000_000 + 100_000;
            }

            public void sleepMs(long ms) throws InterruptedException {
                Thread.sleep(ms);
            }
        };
        Core.Sink sink = new Core.Sink() {
            void stall() throws InterruptedException {
                long s = stall[n[0]++ % stall.length];
                if (s > 0) {
                    Thread.sleep(s);  // 模拟设备忙：事件处理被拖后
                }
            }

            public void touch(int action, int x, int y, float p, long down, long ev) throws Exception {
                stall();
                log.println("T " + action + " " + x + " " + y + " " + down + " " + ev + " " + clock.nowMs());
            }

            public void key(int action, int code, int repeat, int meta, long down, long ev) throws Exception {
                stall();
                log.println("K " + action + " " + code + " 0 " + down + " " + ev + " " + clock.nowMs());
            }

            public void scroll(int x, int y, float h, float v, long ev) throws Exception {
                stall();
                log.println("S " + (int) v + " " + x + " " + y + " " + ev + " " + ev + " " + clock.nowMs());
            }
        };
        ServerSocket srv = new ServerSocket(port, 1, java.net.InetAddress.getLoopbackAddress());
        System.out.println("msync test listening " + port);
        Socket s = srv.accept();
        s.setTcpNoDelay(true);
        Core core = new Core(sink, clock, buffer);
        java.io.Writer trace = (args.length > 4 && !"-".equals(args[4])) ? new FileWriter(args[4], false) : null;
        core.trace = trace;
        core.serve(new DataInputStream(new BufferedInputStream(s.getInputStream())),
                new DataOutputStream(new BufferedOutputStream(s.getOutputStream())));
        if (trace != null) {
            trace.close();
        }
        log.close();
        s.close();
        srv.close();
    }
}
