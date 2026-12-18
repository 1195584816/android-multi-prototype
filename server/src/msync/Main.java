package msync;

import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Looper;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;

/**
 * 设备上的入口：adb shell CLASSPATH=/data/local/tmp/msync-inject.jar app_process / msync.Main 名字 [缓冲毫秒] [记录文件]
 * 记录文件（第 6 版）：写 - 或不写就不记录。
 * 在抽象命名空间监听“名字”，电脑用 adb forward tcp:0 localabstract:名字 连进来。只服务一个连接，断开就退出。
 */
public final class Main {
    public static final String VERSION = "2";

    public static void main(String[] args) throws Exception {
        String name = args.length > 0 ? args[0] : "msync";
        long buffer = args.length > 1 ? Long.parseLong(args[1]) : 50;
        String tracePath = args.length > 2 && !"-".equals(args[2]) ? args[2] : null;
        try {
            Looper.prepareMainLooper();
        } catch (Throwable ignored) {
            // 已经有 Looper 时会抛异常，忽略
        }
        AndroidSink sink = new AndroidSink();
        LocalServerSocket server = new LocalServerSocket(name);
        System.out.println("msync " + VERSION + " listening on @" + name + " buffer=" + buffer + "ms");
        LocalSocket s = server.accept();
        try {
            DataInputStream in = new DataInputStream(new BufferedInputStream(s.getInputStream()));
            DataOutputStream out = new DataOutputStream(new BufferedOutputStream(s.getOutputStream()));
            Core core = new Core(sink, sink, buffer);
            java.io.Writer trace = null;
            if (tracePath != null) {
                trace = new java.io.BufferedWriter(new java.io.FileWriter(tracePath, false));
                core.trace = trace;
                System.out.println("msync: trace -> " + tracePath);
            }
            try {
                core.serve(in, out);
            } finally {
                if (trace != null) {
                    trace.close();
                }
            }
            System.out.println("msync: client closed, injected=" + core.injected + " late=" + core.late
                    + " maxLate=" + core.maxLateMs + "ms reanchors=" + core.reanchors);
        } finally {
            s.close();
            server.close();
        }
        System.exit(0);
    }
}
