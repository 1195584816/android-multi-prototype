"""第 10 版：常用应用（第 9 版报告 5.3）和 WebGL1 兼容模式（报告 3.8）。

常用应用：你在设置里记下自己准备的安装包（例如 Chrome 137 的 APK、QQ音乐的 APK），
启动实例后程序自动装到还没有它们的台上，几台同时装，装过的跳过。
安装时按“用户安装”登记（--install-reason 4），安卓 12 自带的桌面会把新应用的图标放到桌面上。
程序不带任何安装包，也不下载；第一次打开时的条款、隐私协议和登录仍然由你来点。

WebGL1 兼容模式：往实例的 /data/local/tmp/webview-command-line 写一行 “_ --ignore-gpu-blocklist”，
系统 WebView 不再屏蔽 WebGL1，应用里的 H5 小游戏能加载。只对之后启动的应用生效。
"""
import os
import time

import browser as BR

WEBGL_FILE = "/data/local/tmp/webview-command-line"
WEBGL_LINE = "_ --ignore-gpu-blocklist"
INSTALL_REASON_USER = ["--install-reason", "4"]


def preset_files(cfg=None):
    """设置文件里的常用应用安装包（preset_apks，分号隔开或列表）。返回 (存在的文件, 找不到的文件)。"""
    if cfg is None:
        from devices import load_config
        cfg = load_config()
    raw = cfg.get("preset_apks") or []
    items = raw if isinstance(raw, list) else str(raw).split(";")
    items = [str(x).strip().strip('"') for x in items if str(x).strip()]
    return [x for x in items if os.path.exists(x)], [x for x in items if not os.path.exists(x)]


def save_presets(files):
    from devices import save_config
    save_config(preset_apks=";".join(files))


def installed_packages(adb, serial):
    out = BR._sh(adb, serial, "pm list packages", timeout=30)
    return {line.split(":", 1)[1].strip() for line in out.splitlines() if line.startswith("package:")}


def wait_booted(adb, serial, timeout=180, sleep=time.sleep):
    """等这台开机完成，最多 timeout 秒。开机了返回 True。"""
    end = time.monotonic() + timeout
    while True:
        try:
            if BR._sh(adb, serial, "getprop sys.boot_completed", timeout=10).strip() == "1":
                return True
        except Exception:
            pass
        if time.monotonic() >= end:
            return False
        sleep(3)


def ensure_on(adb, serial, plan, log=print, boot_timeout=180):
    """在一台上补装缺的常用应用。返回 [(包名, None=刚装好 / "已装过" / 失败原因)]。"""
    if not wait_booted(adb, serial, boot_timeout):
        return [(g["package"], "这台没开机完成") for g in plan]
    have = installed_packages(adb, serial)
    abis = BR.device_abis(adb, serial)
    results = []
    for g in plan:
        name = BR.display_name(g["package"])
        if g["package"] in have:
            results.append((g["package"], "已装过"))
            continue
        bad = BR.abi_problem(g, abis)
        if bad:
            log(f"[{serial}] 跳过 {name}：{bad}")
            results.append((g["package"], bad))
            continue
        log(f"[{serial}] 正在装 {name}……")
        results.append((g["package"], BR.install_group(adb, serial, g, log, INSTALL_REASON_USER)))
    return results


def ensure_apps(adb, serials, files, log=print, boot_timeout=180):
    """几台同时补装常用应用。返回 {serial: [(包名, 结果)] 或异常}。"""
    plan = BR.plan_install(files)
    t0 = time.monotonic()
    log(f"常用应用：{len(plan)} 个，{len(serials)} 台同时检查，缺的才装")
    res = BR._parallel(serials, lambda s: ensure_on(adb, s, plan, log, boot_timeout))
    new = sum(1 for r in res.values() if not isinstance(r, Exception) for _, e in r if e is None)
    bad = sum(1 for r in res.values() if isinstance(r, Exception)) + sum(
        1 for r in res.values() if not isinstance(r, Exception) for _, e in r if e not in (None, "已装过"))
    log(f"常用应用处理完：新装 {new} 个，没装上 {bad} 个，用时 {time.monotonic() - t0:.0f} 秒"
        + ("。新装的应用图标在桌面上，第一次打开时的条款和登录要你自己点" if new else ""))
    return res


def summarize(res):
    """给界面和命令行看的几行字。"""
    lines = []
    for s, r in res.items():
        if isinstance(r, Exception):
            lines.append(f"[{s}] 出错：{r}")
            continue
        for pkg, e in r:
            state = "刚装好" if e is None else e
            lines.append(f"[{s}] {BR.display_name(pkg)}：{state}")
    return lines


def webgl_cmd(on):
    if on:
        return f"echo '{WEBGL_LINE}' > {WEBGL_FILE} && chmod 644 {WEBGL_FILE} && echo OK"
    return f"[ \"$(cat {WEBGL_FILE} 2>/dev/null)\" = '{WEBGL_LINE}' ] && rm -f {WEBGL_FILE}; echo OK"


def set_webgl(adb, serials, on, log=print):
    """在运行中的实例上打开或关闭 WebGL1 兼容模式。返回 {serial: None 或失败原因}。"""
    def one(s):
        out = BR._sh(adb, s, webgl_cmd(on), timeout=15)
        return None if "OK" in out else (out.strip()[-160:] or "没有输出")
    res = BR._parallel(serials, one)
    for s, e in res.items():
        log(f"[{s}] WebGL1 兼容模式已{'打开' if on else '关闭'}" if e is None else f"[{s}] 没改成：{e}")
    return res


def webgl_state(adb, serial):
    out = BR._sh(adb, serial, f"cat {WEBGL_FILE} 2>/dev/null", timeout=10)
    return WEBGL_LINE in out
