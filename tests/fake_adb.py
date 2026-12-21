"""测试用的假 adb：模拟 adb 和 scrcpy-server 的行为，不需要真设备。
环境变量：
  FAKE_ADB_DIR      状态目录（端口映射、收到的控制消息）
  FAKE_DEVICES      逗号分隔的设备序列号
  FAKE_VERSION      假服务端接受的 scrcpy 版本号（默认 5.1）
  FAKE_SIZE         屏幕尺寸，默认 720x1280
  FAKE_SERVER_DELAY 服务端启动前等待的秒数，默认 0.3
模拟崩溃：在状态目录里创建文件 <序列号>.dead（冒号换成下划线），
  控制通道会断开、探测命令会报 system_server 不在运行；删掉文件即"恢复"。
  创建 <序列号>.hung 则只让探测失败、控制连接保持不断（和报告里 5558 的情况一样）。
"""
import io
import json
import os
import re
import socket
import struct
import sys
import time

D = os.environ["FAKE_ADB_DIR"]


def ports_file():
    return os.path.join(D, "ports.json")


def load_ports():
    try:
        with open(ports_file()) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_ports(p):
    with open(ports_file(), "w") as f:
        json.dump(p, f)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def is_dead(serial):
    return os.path.exists(os.path.join(D, f"{serial.replace(':', '_')}.dead"))


def h264_packets(w, h, n):
    import av
    from PIL import Image, ImageDraw
    enc = av.CodecContext.create("libx264", "w")
    enc.width, enc.height, enc.pix_fmt = w, h, "yuv420p"
    enc.options = {"tune": "zerolatency", "preset": "ultrafast"}
    enc.time_base = __import__("fractions").Fraction(1, 30)
    out = []
    for i in range(n):
        img = Image.new("RGB", (w, h), (30, 30, 30))
        ImageDraw.Draw(img).rectangle([0, i * 10 % h, w, i * 10 % h + 40], fill=(200, 50, 50))
        fr = av.VideoFrame.from_image(img)
        fr.pts = i
        out += [bytes(p) for p in enc.encode(fr)]
    out += [bytes(p) for p in enc.encode(None)]
    return out


def split_config(data):
    """把 Annex-B 码流里的 SPS(7)/PPS(8) 和其余 NAL 分开。"""
    import re
    starts = [m.start() for m in re.finditer(b"\x00\x00\x01", data)]
    starts = [s - 1 if s > 0 and data[s - 1] == 0 else s for s in starts] + [len(data)]
    cfg, rest = b"", b""
    for a, b in zip(starts, starts[1:]):
        nal = data[a:b]
        typ = nal[nal.index(b"\x00\x00\x01") + 3] & 0x1F
        if typ in (7, 8):
            cfg += nal
        else:
            rest += nal
    assert cfg, "no SPS/PPS found"
    return cfg, rest


def fake_server(serial, args):
    version = args[0]
    opts = dict(a.split("=", 1) for a in args[1:])
    if version != os.environ.get("FAKE_VERSION", "5.1"):
        print(f"ERROR: The server version ({os.environ.get('FAKE_VERSION', '5.1')}) does not match the client ({version})", flush=True)
        sys.exit(1)
    port = load_ports()[f"scrcpy_{opts['scid']}"]
    time.sleep(float(os.environ.get("FAKE_SERVER_DELAY", "0.3")))
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(1)
    print(f"INFO: fake server {serial} listening video={opts.get('video')} control={opts.get('control')}", flush=True)
    conn, _ = srv.accept()
    conn.sendall(b"\x00")
    if opts.get("video") == "true":
        w, h = map(int, os.environ.get("FAKE_SIZE", "720x1280").split("x"))
        ms = int(opts.get("max_size", "0"))
        if ms and max(w, h) > ms:
            k = ms / max(w, h)
            w, h = int(w * k) // 8 * 8, int(h * k) // 8 * 8
        conn.sendall(struct.pack(">I", 0x68323634))
        conn.sendall(struct.pack(">III", 0x80000000, w, h))
        pkts = h264_packets(w, h, 30)
        # 和真设备一样：先单独发一个配置包（SPS/PPS），再发帧
        config, first = split_config(pkts[0])
        conn.sendall(struct.pack(">QI", 1 << 62, len(config)) + config)
        pkts[0] = first
        for i, data in enumerate(pkts):
            flags = (1 << 61) if i == 0 else 0
            conn.sendall(struct.pack(">QI", i * 33333 | flags, len(data)) + data)
            time.sleep(1 / 60)
        time.sleep(2)
        return
    # 控制通道：把收到的字节全部记下来
    conn.settimeout(0.2)
    with open(os.path.join(D, f"{serial.replace(':', '_')}.bin"), "ab") as f:
        while not is_dead(serial):
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                break
            f.write(chunk)
            f.flush()
    conn.close()


def fake_msync(serial, name, buffer_ms, trace=None):
    """假的 msync 注入服务。设了 FAKE_MSYNC_JAVA（编译好的测试类目录）就运行真正的 Java 核心，
    否则用 Python 记下收到的字节，并回答探测。"""
    port = load_ports()[name]
    tag = serial.replace(':', '_')
    java_cp = os.environ.get("FAKE_MSYNC_JAVA")
    with open(os.path.join(D, f"{tag}.msync.args"), "w") as f:
        f.write(f"{buffer_ms} {trace or '-'}\n")
    if java_cp:
        stall = os.environ.get("FAKE_MSYNC_STALL_" + tag.replace('.', '_'), "0")
        os.execvp("java", ["java", "-cp", java_cp, "msync.TestMain", str(port),
                           os.path.join(D, f"{tag}.msync.txt"), buffer_ms, stall,
                           os.path.join(D, f"{tag}.trace.txt") if trace else "-"])
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sync"))
    import msync_proto as M
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(1)
    print(f"msync fake {serial} listening buffer={buffer_ms}", flush=True)
    conn, _ = srv.accept()
    conn.sendall(b"\x00")
    conn.settimeout(0.2)
    buf = b""
    sizes = {M.MSG_TOUCH: 20, M.MSG_KEY: 22, M.MSG_SCROLL: 25, M.MSG_PING: 9, M.MSG_CONFIG: 5}
    injected = 0
    with open(os.path.join(D, f"{tag}.msync.bin"), "ab") as f:
        while not is_dead(serial):
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                break
            f.write(chunk)
            f.flush()
            buf += chunk
            while buf and len(buf) >= sizes[buf[0]]:
                n = sizes[buf[0]]
                msg, buf = buf[:n], buf[n:]
                if msg[0] == M.MSG_PING:
                    echo = struct.unpack(">q", msg[1:9])[0]
                    conn.sendall(struct.pack(">Bqqiiii", M.MSG_PING, echo, int(time.monotonic() * 1000),
                                             injected, 0, 0, 0))
                else:
                    injected += 1
    conn.close()


# ---------------- 第 7 版：浏览器相关 ----------------
def _state(serial, kind):
    path = os.path.join(D, f"{serial.replace(':', '_')}.{kind}")
    try:
        return [x for x in open(path).read().split("\n") if x], path
    except OSError:
        return [], path


def browser_shell(serial, line):
    """处理浏览器相关的 adb shell 命令；不是这些命令时返回 False。"""
    tag = serial.replace(':', '_')
    if line == "getprop ro.product.cpu.abilist":
        print(os.environ.get("FAKE_ABILIST", "x86_64,x86"))
        return True
    # ---- 第 10 版 ----
    if line == "getprop ro.dalvik.vm.native.bridge":
        print(os.environ.get("FAKE_NATIVE_BRIDGE", ""))
        return True
    if line == "getprop sys.boot_completed":
        print(os.environ.get("FAKE_BOOTED", "1"))
        return True
    if line == "pm list packages":
        pkgs, _ = _state(serial, "pkgs")
        pkgs += [p for p in os.environ.get("FAKE_BROWSERS", "").split(",") if p]
        for p in ["android", "com.android.settings"] + pkgs:
            print(f"package:{p}")
        return True
    if "webview-command-line" in line:
        path = os.path.join(D, f"{tag}.webview-cmdline")
        if line.startswith("cat "):
            if os.path.exists(path):
                print(open(path).read().strip())
        elif line.startswith("echo '"):
            with open(path, "w") as f:
                f.write(line.split("'")[1] + "\n")
            print("OK")
        else:                                   # 关闭：只删本程序写的那一行
            if os.path.exists(path) and open(path).read().strip() == "_ --ignore-gpu-blocklist":
                os.remove(path)
            print("OK")
        return True
    if line.startswith("cmd package query-activities") or line.startswith("for p in "):
        pkgs, _ = _state(serial, "pkgs")
        pkgs += [p for p in os.environ.get("FAKE_BROWSERS", "").split(",") if p]
        pkgs = [p for p in pkgs if not p.startswith("com.google.android.trichromelibrary")]
        default = os.environ.get("FAKE_DEFAULT_BROWSER")
        if line.startswith("for p in "):
            # 第 8 版：按包名逐个查（pm path + 带 -p 的查询）
            head = line[len("for p in "):line.index("; do")]
            wanted = [w for w in head.split() if re.match(r"^[\w.]+$", w)]
            if "pm list packages -3" in head:      # 用户自己装的应用
                wanted += pkgs
            for p in wanted:
                if p in pkgs or p == default:
                    print(f"BROWSER {p}")
            print("IMPLICIT")
        # 不带包名的查询：系统设了默认浏览器时只返回默认的那个（模拟第 7 版报告 6.1 的 redroid 镜像）
        for p in ([default] if default else pkgs):
            print("priority=0 preferredOrder=0 match=0x208000 specificIndex=-1 isDefault=false")
            print(f"  {p}/.Main")
        return True
    if line.startswith("pidof ") and "dumpsys activity activities" in line:
        # 第 9 版：浏览器进程和前台。FAKE_CRASH_PKGS 里的包打开后进程退出、前台回到之前的应用
        pkg = line.split()[1].rstrip(";").strip("'")
        fg = (_state(serial, "fg")[0] or [""])[-1]
        crashed = pkg in os.environ.get("FAKE_CRASH_PKGS", "").split(",")
        started = pkg in _state(serial, "started")[0]
        # 第 10 版：FAKE_LATE_CRASH_PKGS 里的包打开 FAKE_CRASH_AFTER 秒后才崩（模拟 Houdini 上的 Chrome 159）
        if started and pkg in os.environ.get("FAKE_LATE_CRASH_PKGS", "").split(","):
            t_start = float((_state(serial, f"{pkg}.t0")[0] or ["0"])[-1])
            if time.time() - t_start > float(os.environ.get("FAKE_CRASH_AFTER", "2")):
                crashed = True
                fgs = [x for x in _state(serial, "fg")[0] if x != pkg]
                fg = fgs[-1] if fgs else ""
        if started and not crashed:
            print("1234")
        print("---")
        if fg:
            print(f"  topResumedActivity=ActivityRecord{{1a2b3c u0 {fg}/.Main t7}}")
        print("---")
        dialog = os.environ.get("FAKE_DIALOG", "")
        print(f"  mCurrentFocus=Window{{9f u0 {dialog or (fg + '/' + fg + '.Main')}}}")
        return True
    if line == "dumpsys webviewupdate":
        print("Current WebView package (name, version): (com.android.webview, 101.0.4951.61)")
        return True
    if line.startswith("dumpsys package "):
        print("    versionName=1.0")
        return True
    if line.startswith("am start"):
        import shlex
        parts = shlex.split(line)
        pkg = parts[parts.index("-p") + 1] if "-p" in parts else None
        url = parts[parts.index("-d") + 1] if "-d" in parts else ""
        have, _ = _state(serial, "pkgs")
        have += [p for p in os.environ.get("FAKE_BROWSERS", "").split(",") if p]
        have += [os.environ["FAKE_DEFAULT_BROWSER"]] if os.environ.get("FAKE_DEFAULT_BROWSER") else []
        if (pkg and pkg not in have) or not have:
            print("Error: Activity not started, unable to resolve Intent")
            return True
        with open(os.path.join(D, f"{tag}.am.txt"), "a") as f:
            f.write(f"{time.time():.4f} {pkg} {url}\n")
        started_pkg = pkg or have[0]
        with open(os.path.join(D, f"{tag}.started"), "a") as f:
            f.write(started_pkg + "\n")
        with open(os.path.join(D, f"{tag}.{started_pkg}.t0"), "w") as f:
            f.write(f"{time.time():.3f}\n")
        if started_pkg not in os.environ.get("FAKE_CRASH_PKGS", "").split(","):
            with open(os.path.join(D, f"{tag}.fg"), "a") as f:
                f.write(started_pkg + "\n")
        print(f"Starting: Intent {{ act=android.intent.action.VIEW dat={url} }}")
        return True
    return False


def fake_install(serial, files):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sync"))
    import browser as BR
    infos = [BR.apk_info(f) for f in files]
    base = next(i for i in infos if not i["split"])
    libs, lpath = _state(serial, "libs")
    for need in base["uses_static_library"]:
        if need not in libs:
            print(f"adb: failed to install: Failure [INSTALL_FAILED_MISSING_SHARED_LIBRARY: "
                  f"Package requires unavailable static shared library {need}]", file=sys.stderr)
            sys.exit(1)
    with open(os.path.join(D, f"{serial.replace(':', '_')}.installs.txt"), "a") as f:
        f.write(" ".join(os.path.basename(x) for x in files) + "\n")
    if base["static_library"]:
        with open(lpath, "a") as f:
            f.write(base["static_library"] + "\n")
    else:
        pkgs, ppath = _state(serial, "pkgs")
        if base["package"] not in pkgs:
            with open(ppath, "a") as f:
                f.write(base["package"] + "\n")
    print("Success")


def main():
    a = sys.argv[1:]
    serial = None
    if a[:1] == ["-s"]:
        serial, a = a[1], a[2:]
    cmd = a[0]
    if cmd == "devices":
        print("List of devices attached")
        for s in filter(None, os.environ.get("FAKE_DEVICES", "").split(",")):
            print(f"{s}\tdevice")
    elif cmd == "connect":
        print(f"already connected to {a[1]}")
        with open(os.path.join(D, "connects.txt"), "a") as f:
            f.write(a[1] + "\n")
    elif cmd == "shell" and a[1:] == ["getprop sys.boot_completed; pidof system_server"]:
        print("1")
        if not is_dead(serial) and not os.path.exists(os.path.join(D, f"{serial.replace(':', '_')}.hung")):
            print("1234")
    elif cmd == "push":
        print("1 file pushed")
    elif cmd == "pull":
        # 第 6 版：取回 msync 记录文件
        import shutil
        src = os.path.join(D, f"{serial.replace(':', '_')}.trace.txt")
        if "msync-trace" in a[1] and os.path.exists(src):
            shutil.copyfile(src, a[2])
            print("1 file pulled")
        else:
            print(f"adb: error: failed to stat remote object '{a[1]}': No such file or directory")
            sys.exit(1)
    elif cmd == "forward":
        if a[1] == "--remove":
            return
        p = load_ports()
        port = free_port()
        p[a[2].split(":", 1)[1]] = port
        save_ports(p)
        print(port)
    elif cmd == "shell" and len(a) == 3 and a[1] == "getprop":
        # 第 6 版：sync_app 会检查触摸重采样是否关闭
        if a[2] == "ro.input.resampling":
            print(os.environ.get("FAKE_RESAMPLING_" + serial.replace(':', '_').replace('.', '_'),
                                 os.environ.get("FAKE_RESAMPLING", "0")))
        else:
            print("")
    elif cmd == "shell" and len(a) == 2 and a[1].startswith("uiautomator dump"):
        # 第 6 版：假的界面结构。列表按收到的触摸算出滚动距离（每次按下到抬起的纵向距离）
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sync"))
        import msync_proto as M
        tag = serial.replace(':', '_')
        scroll, start = 0, None
        try:
            data = open(os.path.join(D, f"{tag}.msync.bin"), "rb").read()
            for m in M.decode_messages(data):
                if m[0] != M.MSG_TOUCH:
                    continue
                if m[1] == 0:
                    start = m[3]
                elif m[1] == 1 and start is not None:
                    scroll += start - m[3]
                    start = None
        except OSError:
            pass
        # 第 7 版：FAKE_SCROLL_MAX 模拟短列表，滚到底后不再动
        cap = os.environ.get("FAKE_SCROLL_MAX")
        if cap:
            scroll = max(0, min(scroll, int(cap)))
        nodes = "".join(f'<node text="item {i}" resource-id="t" class="android.widget.TextView" '
                        f'content-desc="" bounds="[0,{100 * i - scroll}][720,{100 * i - scroll + 80}]"/>'
                        for i in range(60))
        print(f'<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
              f'<node text="标题" class="android.widget.TextView" content-desc="" bounds="[0,0][720,80]"/>'
              f'{nodes}</hierarchy>')
    elif cmd == "shell" and len(a) == 2 and browser_shell(serial, a[1]):
        pass
    elif cmd in ("install", "install-multiple"):
        args, files = a[1:], []
        while args:
            x = args.pop(0)
            if x == "--install-reason":          # 第 10 版：记下安装原因
                with open(os.path.join(D, f"{serial.replace(':', '_')}.reasons.txt"), "a") as f:
                    f.write(args.pop(0) + "\n")
            elif not x.startswith("-"):
                files.append(x)
        fake_install(serial, files)
    elif cmd == "shell" and a[1:3] == ["wm", "size"]:
        print(f"Physical size: {os.environ.get('FAKE_SIZE', '720x1280')}")
    elif cmd == "shell" and len(a) > 1 and a[1].startswith("CLASSPATH=") and "msync.Main" in a:
        i = a.index("msync.Main")
        fake_msync(serial, a[i + 1], a[i + 2] if len(a) > i + 2 else "50",
                   a[i + 3] if len(a) > i + 3 else None)
    elif cmd == "shell" and len(a) > 1 and a[1].startswith("CLASSPATH="):
        fake_server(serial, a[a.index("com.genymobile.scrcpy.Server") + 1:])
    elif cmd == "shell":
        # adb input 备用方案：把命令记下来
        with open(os.path.join(D, f"{serial.replace(':', '_')}.shell.txt"), "a") as f:
            for line in sys.stdin:
                f.write(line)
                f.flush()
                if line.strip() == "exit":
                    break
    elif cmd == "exec-out":
        from PIL import Image
        buf = io.BytesIO()
        color = [(0, 90, 0), (0, 60, 140), (140, 60, 0), (100, 0, 100)][sum(map(ord, serial or "")) % 4]
        Image.new("RGB", tuple(map(int, os.environ.get("FAKE_SIZE", "720x1280").split("x"))), color).save(buf, "PNG")
        sys.stdout.buffer.write(buf.getvalue())
    else:
        print("unknown", a, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
