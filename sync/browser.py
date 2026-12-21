"""第 7 版：多台实例里的浏览器。

- 内置浏览器 browser/am-browser.apk（我们自己写的，基于系统 WebView，也就是 Chromium 内核），可以随安装包分发。
- 用户自备的浏览器安装包（例如 Google Chrome。有的 Chrome 安装包要先装同版本的 Trichrome Library，
  一般是 BUNDLE 或拆分版本；单个 APK 版本通常不需要，程序会读安装包自己判断），
  支持单个 .apk、分包文件夹、.apks / .xapk 压缩包，按“库在前、主程序在后”的顺序装到每台实例。
- 在多台里同时打开同一网址（am start VIEW），查看每台装了哪些浏览器。

这里只用 adb，不联网；安装包从哪里来由用户决定，代码里不写任何下载地址。
"""
import os
import re
import shlex
import struct
import tempfile
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILTIN_PKG = "com.androidmulti.browser"
BUILTIN_APK = os.path.join(PROJECT_ROOT, "browser", "am-browser.apk")

# 认识的浏览器包名 -> 显示名（顺序就是“自动”时的优先顺序）
KNOWN = [
    ("com.android.chrome", "Google Chrome"),
    ("com.chrome.beta", "Chrome Beta"),
    ("org.cromite.cromite", "Cromite"),
    ("org.mozilla.firefox", "Firefox"),
    ("org.mozilla.fennec_fdroid", "Fennec"),
    ("com.kiwibrowser.browser", "Kiwi"),
    ("org.chromium.chrome", "Chromium"),
    (BUILTIN_PKG, "内置浏览器"),
    # 第 8 版（报告 6.1、6.2）：redroid 镜像自带的 WebView 测试工具，被预置成默认浏览器。
    # 它能打开网页，但只是测试用的，“自动”时排在最后。
    ("org.chromium.webview_shell", "系统 WebView 测试工具（镜像自带）"),
]
KNOWN_NAMES = dict(KNOWN)
CHROME_PKGS = {"com.android.chrome", "com.chrome.beta", "org.cromite.cromite", "org.chromium.chrome",
               "com.kiwibrowser.browser"}


def display_name(pkg):
    return KNOWN_NAMES.get(pkg, pkg)


# ---------------------------------------------------------------- 网址
def normalize_url(text):
    """只接受 http/https。没写协议时补 https://。不合规时抛 ValueError（中文原因）。"""
    url = (text or "").strip()
    if not url:
        raise ValueError("网址是空的")
    if re.match(r"(?i)^[a-z][a-z0-9+.-]*:(?!\d)", url) and not re.match(r"(?i)^https?://", url):
        raise ValueError("只支持 http:// 或 https:// 开头的网址")
    if not re.match(r"(?i)^https?://", url):
        url = "https://" + url
    host = re.sub(r"(?i)^https?://", "", url).split("/")[0].split("?")[0].split("#")[0]
    if not host or " " in url or ("." not in host and not host.startswith("localhost")
                                  and not re.match(r"^\[?[0-9a-f:.]+\]?(:\d+)?$", host)):
        raise ValueError("网址看起来不完整，例如应写成 example.com")
    return url


# ---------------------------------------------------------------- 读安装包信息（不需要 aapt）
_RES_STRING_POOL, _RES_XML, _START_TAG = 0x0001, 0x0003, 0x0102


def _strings(buf, off):
    count = struct.unpack_from("<I", buf, off + 8)[0]
    flags = struct.unpack_from("<I", buf, off + 16)[0]
    str_start = struct.unpack_from("<I", buf, off + 20)[0]
    utf8 = bool(flags & 0x100)
    offs = struct.unpack_from("<%dI" % count, buf, off + 28)
    out = []
    base = off + str_start
    for o in offs:
        p = base + o
        if utf8:
            n = buf[p]; p += 2 if n & 0x80 else 1           # 字符数（跳过）
            n = buf[p]
            if n & 0x80:
                n = ((n & 0x7F) << 8) | buf[p + 1]; p += 2
            else:
                p += 1
            out.append(buf[p:p + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", buf, p)[0]; p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", buf, p)[0]; p += 2
            out.append(buf[p:p + n * 2].decode("utf-16-le", "replace"))
    return out


def parse_manifest(buf):
    """解析二进制 AndroidManifest.xml，返回 [(标签, {属性名: 值}), ...]。"""
    if len(buf) < 8 or struct.unpack_from("<H", buf, 0)[0] != _RES_XML:
        raise ValueError("不是安卓的二进制清单文件")
    pos = struct.unpack_from("<H", buf, 2)[0]
    strings = []
    tags = []
    while pos + 8 <= len(buf):
        ctype, hsize, csize = struct.unpack_from("<HHI", buf, pos)
        if csize < 8:
            break
        if ctype == _RES_STRING_POOL:
            strings = _strings(buf, pos)
        elif ctype == _START_TAG:
            p = pos + hsize
            name_i = struct.unpack_from("<I", buf, p + 4)[0]
            attr_start, attr_size, attr_count = struct.unpack_from("<HHH", buf, p + 8)
            attrs = {}
            a = p + attr_start
            for _ in range(attr_count):
                _ns, an, raw, _sz, _z, dtype, data = struct.unpack_from("<IIIHBBI", buf, a)
                key = strings[an] if an < len(strings) else ""
                if raw != 0xFFFFFFFF and raw < len(strings):
                    val = strings[raw]
                elif dtype == 0x03 and data < len(strings):
                    val = strings[data]
                elif dtype in (0x10, 0x11):
                    val = data if dtype == 0x10 else hex(data)
                elif dtype == 0x12:
                    val = data != 0
                else:
                    val = data
                attrs[key] = val
                a += attr_size
            tags.append((strings[name_i] if name_i < len(strings) else "", attrs))
        pos += csize
    return tags


def apk_info(path):
    """读一个 .apk：包名、版本、是不是分包、是不是共享库、需要哪个共享库、带了哪些 CPU 架构的程序库。"""
    with zipfile.ZipFile(path) as z:
        tags = parse_manifest(z.read("AndroidManifest.xml"))
        abis = sorted({n.split("/")[1] for n in z.namelist()
                       if n.startswith("lib/") and n.count("/") >= 2 and n.endswith(".so")})
    info = {"path": path, "package": "", "version": "", "version_code": 0, "split": "",
            "static_library": "", "uses_static_library": [], "label": "", "abis": abis}
    for tag, at in tags:
        if tag == "manifest":
            info["package"] = str(at.get("package", ""))
            info["version"] = str(at.get("versionName", ""))
            try:
                info["version_code"] = int(at.get("versionCode", 0))
            except (TypeError, ValueError):
                info["version_code"] = 0
            info["split"] = str(at.get("split", "") or "")
        elif tag == "static-library":
            info["static_library"] = str(at.get("name", ""))
        elif tag == "uses-static-library":
            info["uses_static_library"].append(str(at.get("name", "")))
    if not info["package"]:
        raise ValueError(f"{os.path.basename(path)} 里读不到包名")
    return info


# ---------------------------------------------------------------- 安装计划
def expand_inputs(paths, workdir=None):
    """把用户给的文件或文件夹展开成 .apk 列表。.apks / .xapk / .apkm 是装着多个 apk 的压缩包，会解开到临时目录。"""
    out = []
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isdir(p):
            out += sorted(os.path.join(p, n) for n in os.listdir(p) if n.lower().endswith(".apk"))
            continue
        if not os.path.exists(p):
            raise ValueError(f"找不到文件：{p}")
        low = p.lower()
        if low.endswith(".apk"):
            out.append(p)
        elif low.endswith((".apks", ".xapk", ".apkm", ".zip")):
            workdir = workdir or tempfile.mkdtemp(prefix="am-apks-")
            dest = os.path.join(workdir, re.sub(r"[^\w.-]", "_", os.path.basename(p)))
            os.makedirs(dest, exist_ok=True)
            try:
                with zipfile.ZipFile(p) as z:
                    names = [n for n in z.namelist() if n.lower().endswith(".apk") and ".." not in n]
                    if not names:
                        raise ValueError(f"{os.path.basename(p)} 里没有 .apk")
                    for n in names:
                        target = os.path.join(dest, os.path.basename(n))
                        with z.open(n) as f, open(target, "wb") as g:
                            g.write(f.read())
                        out.append(target)
            except RuntimeError as e:   # 加密的压缩包（例如受保护的 .apkm）
                raise ValueError(f"{os.path.basename(p)} 是加密的，解不开（{e}）。请换成普通的 .apk 文件")
            except zipfile.BadZipFile:
                raise ValueError(f"{os.path.basename(p)} 不是有效的压缩包")
        else:
            raise ValueError(f"不认识的文件类型：{os.path.basename(p)}（只支持 .apk、.apks、.xapk 和文件夹）")
    return out


def plan_install(paths):
    """返回 [{"package":..., "files":[...], "info":主包信息, "is_library":bool}]，共享库排在用它的程序前面。"""
    groups = {}
    for f in expand_inputs(paths):
        info = apk_info(f)
        g = groups.setdefault(info["package"], {"package": info["package"], "files": [], "info": None,
                                                "is_library": False})
        g["files"].append(f)
        if not info["split"]:
            if g["info"] is not None:
                raise ValueError(f"{info['package']} 有两个主安装包，只留一个："
                                 f"{os.path.basename(g['info']['path'])}、{os.path.basename(f)}")
            g["info"] = info
            g["is_library"] = bool(info["static_library"])
    for pkg, g in groups.items():
        if g["info"] is None:
            raise ValueError(f"{pkg} 只有分包，缺少主安装包（base.apk）")
        base = g["info"]["path"]
        g["files"].sort(key=lambda x: (x != base, x))
    order = sorted(groups.values(), key=lambda g: (not g["is_library"], g["package"]))
    libs = {g["info"]["static_library"] for g in order if g["is_library"]}
    for g in order:
        for need in g["info"]["uses_static_library"]:
            if need not in libs:
                g["missing_library"] = need
    return order


def describe_plan(plan):
    lines = []
    for g in plan:
        i = g["info"]
        kind = "共享库" if g["is_library"] else display_name(g["package"])
        extra = f"，{len(g['files'])} 个文件" if len(g["files"]) > 1 else ""
        abis = "、".join(i["abis"]) if i["abis"] else "不含程序库"
        lines.append(f"{kind}：{g['package']} {i['version']}（{abis}{extra}）")
        if g.get("missing_library"):
            lines.append(f"  注意：这个安装包需要共享库 {g['missing_library']}，这次没有选。"
                         "请把同版本的 Trichrome Library 一起选上，或换成单个 APK 的版本")
    return lines


def abi_problem(group, device_abis):
    """安装包的程序库架构和实例不匹配时返回中文原因，否则 None。"""
    have = set()
    for f in group["files"]:
        try:
            have |= set(apk_info(f)["abis"])
        except Exception:
            pass
    if not have or not device_abis:
        return None
    if have & set(device_abis):
        return None
    return (f"{group['package']} 只带 {'、'.join(sorted(have))} 的程序库，这台实例支持 {'、'.join(device_abis)}。"
            "请换 x86_64 版本的安装包，或按 README 用带 ARM 转译的镜像")


# ---------------------------------------------------------------- 在实例上操作（adb 是 devices.Adb）
def _sh(adb, serial, cmd, timeout=20):
    """adb shell，返回标准输出和错误输出合在一起的文字（不抛异常）。"""
    rc, out = _run(adb, ["shell", cmd], serial, timeout)
    return out


def _run(adb, args, serial, timeout):
    import subprocess
    from devices import _NO_WINDOW
    cmd = [adb.exe] + (["-s", serial] if serial else []) + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "超时"
    except OSError as e:
        return 127, str(e)
    return r.returncode, (r.stdout + b"\n" + r.stderr).decode("utf-8", "replace").strip()


def device_abis(adb, serial):
    out = _sh(adb, serial, "getprop ro.product.cpu.abilist", timeout=10).strip()
    return [a for a in out.split(",") if a]


_VIEW_QUERY = ("cmd package query-activities --brief -a android.intent.action.VIEW "
               "-c android.intent.category.BROWSABLE -d https://example.com")


def browser_query_script(extra=()):
    """第 8 版（报告 6.1）：一条 adb shell 命令查出装了哪些浏览器。

    第 7 版只用不带包名的查询，系统有默认浏览器时只返回默认的那一个（redroid 镜像把 WebView 测试工具
    设成了默认），装好的内置浏览器就查不到。现在对每个认识的包名和用户自己装的每个应用单独查：
    先 pm path 看装没装，再用带 -p 的查询确认它能打开 https 网址；最后再做一次不带包名的查询，
    补上系统自带、名字又不认识的浏览器。"""
    pkgs = [p for p, _ in KNOWN] + [p for p in extra if p and re.match(r"^[\w.]+$", p)]
    names = " ".join(dict.fromkeys(pkgs))
    # 再加上用户自己装的应用（pm list packages -3），这样不认识的浏览器也不会被默认浏览器挡住
    return (f"for p in {names} $(pm list packages -3 2>/dev/null | sed 's/^package://'); do "
            f"pm path $p >/dev/null 2>&1 || continue; "
            f"if {_VIEW_QUERY} -p $p 2>/dev/null | grep -q /; then echo \"BROWSER $p\"; fi; done; "
            f"echo IMPLICIT; {_VIEW_QUERY} 2>/dev/null")


def parse_browser_output(out):
    """解析 browser_query_script 的输出，返回包名列表（按 KNOWN 的优先顺序，不认识的排在内置浏览器前面）。"""
    pkgs = []
    implicit = False
    for line in out.splitlines():
        line = line.strip()
        if line == "IMPLICIT":
            implicit = True
            continue
        if line.startswith("BROWSER "):
            p = line.split()[1]
        elif implicit:
            m = re.match(r"^([A-Za-z][\w.]+)/[\w.$]+$", line)
            if not m:
                continue
            p = m.group(1)
        else:
            continue
        if p not in pkgs:
            pkgs.append(p)
    order = [p for p, _ in KNOWN]
    tail = {BUILTIN_PKG, "org.chromium.webview_shell"}

    def rank(p):
        if p in tail:
            return (2, order.index(p))
        if p in order:
            return (0, order.index(p))
        return (1, 0)
    return sorted(pkgs, key=rank)


def installed_browsers(adb, serial, extra=()):
    """能打开 https 网址的应用包名列表。自动选择时用第一个：Chrome 等常用浏览器 > 不认识的浏览器 >
    内置浏览器 > 系统 WebView 测试工具。extra 是要额外按包名检查的应用（例如用户指定的包名）。"""
    return parse_browser_output(_sh(adb, serial, browser_query_script(extra), timeout=20))


def package_version(adb, serial, pkg):
    out = _sh(adb, serial, f"dumpsys package {shlex.quote(pkg)} | grep -m1 versionName", timeout=15)
    m = re.search(r"versionName=(\S+)", out)
    return m.group(1) if m else ""


def webview_info(adb, serial):
    out = _sh(adb, serial, "dumpsys webviewupdate", timeout=15)
    m = re.search(r"Current WebView package \(name, version\): \(([^,]+), ([^)]+)\)", out)
    return f"{m.group(1)} {m.group(2)}" if m else ""


def pick_browser(installed, wanted="auto"):
    """wanted 是包名或 auto。返回要用的包名，或 None。"""
    if wanted and wanted != "auto":
        return wanted if wanted in installed else None
    return installed[0] if installed else None


def open_url_cmd(url, package=None):
    url = normalize_url(url)
    parts = ["am", "start", "-a", "android.intent.action.VIEW", "-c", "android.intent.category.BROWSABLE",
             "-d", shlex.quote(url)]
    if package:
        parts += ["-p", shlex.quote(package)]
        if package in CHROME_PKGS:
            # Chrome 系：同一个来源的网址复用同一个标签页，不会每次开新标签
            parts += ["--es", "com.android.browser.application_id", "androidmulti"]
    return " ".join(parts)


# ---------------------------------------------------------------- 第 9 版：确认浏览器真的在前台
def state_cmd(pkg):
    """一条 shell 命令：浏览器进程号、当前最前面的界面、当前有焦点的窗口（崩溃或无响应时是系统的出错窗口）。"""
    return (f"pidof {shlex.quote(pkg)}; echo ---; "
            "dumpsys activity activities | grep -m1 -E 'topResumedActivity|mResumedActivity|ResumedActivity:'; "
            "echo ---; dumpsys window | grep -m1 mCurrentFocus")


def parse_state(out, pkg):
    parts = (out or "").split("---")
    pids = parts[0].split() if parts else []
    top_line = parts[1] if len(parts) > 1 else ""
    focus = parts[2].strip() if len(parts) > 2 else ""
    m = re.search(r"\{\S+ u\d+ ([\w.]+)/", top_line) or re.search(r"\b([a-z][\w]*(?:\.[\w]+)+)/", top_line)
    top = m.group(1) if m else ""
    crash = ""
    if re.search(r"Application (Error|Not Responding)|isn.t responding|keeps stopping", focus):
        crash = "无响应" if re.search(r"Not Responding|isn.t responding", focus) else "崩溃"
    return {"alive": any(p.isdigit() for p in pids), "top": top, "focus": focus, "crash": crash}


def explain_state(st, pkg):
    """浏览器不在正常状态时返回中文原因，正常时返回 None。"""
    name = display_name(pkg)
    if st["crash"]:
        return f"{name}{st['crash']}了（系统弹出了出错窗口）。这个版本可能和实例不兼容，见 README“浏览器”里的兼容性说明"
    if not st["alive"]:
        return (f"{name} 打开后进程退出了，多半是崩溃。这个版本可能和实例不兼容"
                "（例如 Chrome 159 在 redroid 12 上会崩溃，137 可用），见 README“浏览器”")
    if st["top"] and st["top"] != pkg:
        return f"前台不是 {name}，而是 {display_name(st['top'])}，网页可能没有打开"
    return None


def verify_open(shell, pkg, seconds=12.0, interval=1.0, sleep=None):
    """打开以后盯一会儿：浏览器要一直活着并且在最前面。shell(cmd) -> 输出文字。
    返回 None 表示正常，否则返回中文原因。
    第 10 版：默认盯 12 秒、每秒查一次。Houdini 镜像上 Chrome 159 是打开 6 到 8 秒后才崩溃的（第 9 版报告 5.1）。"""
    import time as _t
    sleep = sleep or _t.sleep
    end = _t.monotonic() + seconds
    seen_alive = False
    while True:
        st = parse_state(shell(state_cmd(pkg)), pkg)
        why = explain_state(st, pkg)
        if st["crash"] or (seen_alive and not st["alive"]):
            return why                     # 崩溃、或者活过又没了：马上报
        seen_alive = seen_alive or st["alive"]
        if _t.monotonic() >= end:
            return why                     # 到时间了：还没起来或前台不是它就报
        sleep(interval)


def check_now(shell, pkg):
    """只查一次：浏览器还活着、在前台就返回 None，否则返回中文原因。"""
    return explain_state(parse_state(shell(state_cmd(pkg)), pkg), pkg)


def native_bridge(adb, serial):
    """实例用的 ARM 转译库（libhoudini.so / libndk_translation.so），没有时返回空字符串。"""
    try:
        return _sh(adb, serial, "getprop ro.dalvik.vm.native.bridge", timeout=10).strip()
    except Exception:
        return ""


def open_url(adb, serial, url, package=None):
    """在一台里打开网址。成功返回 None，失败返回中文原因。"""
    out = _sh(adb, serial, open_url_cmd(url, package), timeout=20)
    if "Error" in out or "Exception" in out:
        if "Unable to resolve Intent" in out or "No Activity" in out:
            return "这台没有能打开网址的浏览器，先装一个（内置浏览器或你自己的安装包）"
        return out.strip().splitlines()[-1][:200]
    return None


def install_group(adb, serial, group, log=print, extra_args=()):
    """装一个包（可能是多个分包）。成功返回 None，失败返回中文原因。
    extra_args：第 10 版，常用应用装机时带 --install-reason 4（按“用户安装”登记，桌面才会放图标）。"""
    files = group["files"]
    name = display_name(group["package"])
    if len(files) == 1:
        cmd = ["install", "-r"] + list(extra_args) + [files[0]]
    else:
        cmd = ["install-multiple", "-r"] + list(extra_args) + files
    rc, out = _run(adb, cmd, serial, 600)
    text = out.strip()
    if rc == 0 and "Success" in text:
        log(f"[{serial}] 已安装 {name}")
        return None
    reason = text.splitlines()[-1] if text else f"adb 返回 {rc}"
    if "INSTALL_FAILED_NO_MATCHING_ABIS" in text:
        reason = "CPU 架构不匹配（安装包是 ARM 版本？）。请换 x86_64 版本"
    elif "INSTALL_FAILED_MISSING_SHARED_LIBRARY" in text or "static shared library" in text.lower():
        reason = "缺少共享库。这个 Chrome 安装包要先装同版本的 Trichrome Library，把两个文件一起选上，或换成单个 APK 的版本"
    elif "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in text:
        reason = "实例里已经有签名不同的同名应用，先卸载旧的再装"
    elif "INSTALL_FAILED_VERSION_DOWNGRADE" in text:
        reason = "实例里的版本更新，不能降级"
    return reason[:240]


def install_on(adb, serial, plan, log=print):
    """按计划在一台上安装。返回 [(包名, 失败原因或 None)]。"""
    abis = device_abis(adb, serial)
    results = []
    for g in plan:
        bad = abi_problem(g, abis)
        if bad:
            log(f"[{serial}] 跳过 {display_name(g['package'])}：{bad}")
            results.append((g["package"], bad))
            continue
        results.append((g["package"], install_group(adb, serial, g, log)))
    return results


def builtin_plan():
    if not os.path.exists(BUILTIN_APK):
        raise ValueError("找不到内置浏览器安装包 browser/am-browser.apk")
    return plan_install([BUILTIN_APK])


# ---------------------------------------------------------------- 多台一起
def _parallel(serials, fn):
    import threading
    res = {}

    def work(s):
        try:
            res[s] = fn(s)
        except Exception as e:  # 一台出错不影响别的台
            res[s] = e
    ts = [threading.Thread(target=work, args=(s,), daemon=True) for s in serials]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return {s: res.get(s) for s in serials}


def survey(adb, serials):
    """每台装了哪些浏览器、系统 WebView 版本。返回 {serial: {"browsers": [...], "webview": str} 或异常}。"""
    return _parallel(serials, lambda s: {"browsers": installed_browsers(adb, s), "webview": webview_info(adb, s)})


DEFAULT_VERIFY = 12.0   # 第 10 版：打开后盯几秒（第 9 版的 6 秒在 Houdini 镜像上不够）
HOUDINI_FACTOR = 1.5    # Houdini 镜像上再长一半（默认 18 秒），转译让 Chrome 启动和崩溃都更慢
RECHECK_DELAY = 3.0     # 全部盯完后再等几秒，每台再查一次才汇总“都已打开”


def verify_seconds(adb, serial, verify=None):
    """这台打开后要盯几秒：参数 > 设置文件的 browser_verify > 默认（Houdini 镜像更长）。"""
    if verify is not None:
        return float(verify)
    try:
        from devices import load_config
        v = load_config().get("browser_verify")
        if v not in (None, ""):
            return max(0.0, float(v))
    except Exception:
        pass
    if "houdini" in native_bridge(adb, serial).lower():
        return DEFAULT_VERIFY * HOUDINI_FACTOR
    return DEFAULT_VERIFY


def open_on_all(adb, serials, url, wanted="auto", log=print, verify=None):
    """先查好每台用哪个浏览器，再让所有台在同一时刻发出打开命令。
    第 9 版：打开后再盯一会儿，浏览器崩溃、进程退出或不在前台都算没打开（verify=0 表示不检查）。
    第 10 版：默认盯 12 秒（Houdini 镜像 18 秒，设置文件 browser_verify 可改），每秒查一次；
    全部盯完后再等 3 秒、每台再查一次，才算打开。
    返回 {serial: (包名或 None, 失败原因或 None)}。"""
    import threading
    import time as _t
    url = normalize_url(url)
    extra = [wanted] if wanted and wanted != "auto" else []
    found = _parallel(serials, lambda s: installed_browsers(adb, s, extra))
    plan = {}
    for s in serials:
        got = found[s]
        if isinstance(got, Exception):
            plan[s] = (None, f"查不到浏览器：{got}")
            continue
        pkg = pick_browser(got, wanted)
        if pkg is None:
            why = (f"这台没装 {display_name(wanted)}" if wanted and wanted != "auto"
                   else "这台没有浏览器，先点“装内置浏览器”或装你自己的安装包")
            plan[s] = (None, why)
        else:
            plan[s] = (pkg, None)
    ready = [s for s in serials if plan[s][0]]
    secs = _parallel(ready, lambda s: verify_seconds(adb, s, verify)) if ready else {}
    secs = {s: (v if isinstance(v, float) else DEFAULT_VERIFY) for s, v in secs.items()}
    if ready and max(secs.values()):
        log(f"打开后确认浏览器稳定运行，最多约 {max(secs.values()) + RECHECK_DELAY:.0f} 秒……")
    gate = threading.Barrier(len(ready)) if ready else None

    def go(s):
        gate.wait(timeout=30)          # 几台同时发出，开始加载的时间相差很小
        err = open_url(adb, s, url, plan[s][0])
        if err is None and secs[s]:
            err = verify_open(lambda c: _sh(adb, s, c, timeout=15), plan[s][0], secs[s])
        return err
    out = _parallel(ready, go) if ready else {}
    # 第 10 版：再等几秒，每台再查一次（报告 5.1：晚崩溃的那台不能算进“都已打开”）
    ok = [s for s in ready if out.get(s) is None and secs[s]]
    if ok and RECHECK_DELAY:
        _t.sleep(RECHECK_DELAY)
        again = _parallel(ok, lambda s: check_now(lambda c: _sh(adb, s, c, timeout=15), plan[s][0]))
        for s in ok:
            if again[s] is not None:
                out[s] = again[s] if not isinstance(again[s], Exception) else f"复查失败：{again[s]}"
    result = {}
    for s in serials:
        pkg, err = plan[s]
        if pkg and s in out:
            e = out[s]
            err = str(e) if isinstance(e, Exception) else e
        result[s] = (pkg, err)
        if err:
            log(f"[{s}] 没打开：{err}")
        elif secs.get(s):
            log(f"[{s}] 用 {display_name(pkg)} 打开 {url}，已确认稳定运行 {secs[s] + RECHECK_DELAY:.0f} 秒")
        else:
            log(f"[{s}] 用 {display_name(pkg)} 打开 {url}（没有检查是否在前台）")
    return result


def install_all(adb, serials, plan, log=print):
    """在多台上同时安装。返回 {serial: [(包名, 失败原因或 None)] 或异常}。"""
    return _parallel(serials, lambda s: install_on(adb, s, plan, log))
