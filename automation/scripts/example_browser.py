"""示例 4（第 7 版）：几台一起打开浏览器，访问同一个网址，再一起往下翻页。

参数（管理界面“脚本”页的参数框里一行一个，命令行用 --param 名字=值）：
  url       要打开的网址，默认 example.com（只支持 http/https，没写协议时补 https://）
  browser   auto（默认：有 Chrome 用 Chrome，没有就用别的浏览器或内置浏览器）/ builtin / chrome / 包名
  install   1 = 这台一个浏览器都没有时，自动装内置浏览器（默认）；0 = 不装，显示“需要你操作”
  scrolls   页面打开后几台一起往下翻几次，默认 3
  wait      等页面加载最多几秒，默认 30

第 10 版：等加载时每轮只读一次整屏界面（以前每轮要问十几次，Houdini 镜像上一轮要十几秒，
第 9 版报告里查出崩溃用了 191.8 秒），浏览器状态每秒查一次，超时按真实时间算。

第 9 版：等加载和翻页时每秒确认一次浏览器还活着、在最前面。浏览器崩溃、进程退出或被别的界面挡住时，
这台显示“出错”并保存现场留档，不会再算“完成”。

这些事脚本不会替你做，遇到时这台会停下来显示“需要你操作”：
  - Google Chrome 第一次打开时的“接受并继续”（接受条款是你的决定）和登录、同步的询问
  - 网页上的登录、验证码、Cookie 同意
处理方法：打开“一控多”，在一台上点一次，所有实例会一起点；然后再运行一次本脚本。

Google Chrome 不能随软件分发，要先用管理界面“浏览器”页的“装浏览器安装包……”装你自己准备的安装包，
见 README“浏览器”。
"""
import os
import re
import sys
import time

try:
    from runner import NeedsUser
except ImportError:  # 单独导入本文件做检查时
    class NeedsUser(Exception):
        pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT = os.path.dirname(os.path.dirname(_HERE))
sys.path.insert(0, os.path.join(_PROJECT, "sync"))
import browser as BR  # noqa: E402

ALIASES = {"builtin": BR.BUILTIN_PKG, "chrome": "com.android.chrome", "cromite": "org.cromite.cromite",
           "firefox": "org.mozilla.firefox"}
# Chrome 第一次打开时的条款和登录页：只认出来，不点
CHROME_FRE_TEXTS = ("Accept & continue", "接受并继续", "Use without an account", "不登录，直接使用",
                    "Turn on sync?", "开启同步？", "Sign in to Chrome", "登录 Chrome", "Welcome to Chrome",
                    "欢迎使用 Chrome")
REMOTE_APK = "/data/local/tmp/am-browser.apk"


def shell(d, cmd):
    r = d.shell(cmd)
    return getattr(r, "output", r) or ""


def installed(d, extra=()):
    """第 8 版：和管理界面用同一套检测（按包名逐个查，不会被系统默认浏览器挡住）。"""
    return BR.parse_browser_output(shell(d, BR.browser_query_script(extra)))


def install_builtin(d, ctx):
    if not os.path.exists(BR.BUILTIN_APK):
        raise RuntimeError("找不到内置浏览器安装包 browser/am-browser.apk")
    ctx.log("这台没有浏览器，安装内置浏览器")
    d.push(BR.BUILTIN_APK, REMOTE_APK)
    out = shell(d, ["pm", "install", "-r", REMOTE_APK]).strip()
    shell(d, ["rm", "-f", REMOTE_APK])
    if "Success" not in out:
        raise RuntimeError(f"内置浏览器安装失败：{out[-200:]}")


def choose(d, ctx, wanted, allow_install):
    have = installed(d, [wanted] if wanted not in ("auto", None) else [])
    if not have and allow_install and wanted in ("auto", BR.BUILTIN_PKG):
        install_builtin(d, ctx)
        have = installed(d)
    pkg = BR.pick_browser(have, wanted)
    if pkg:
        return pkg
    if wanted == BR.BUILTIN_PKG and allow_install:
        install_builtin(d, ctx)
        return BR.BUILTIN_PKG
    if wanted not in ("auto", None):
        raise NeedsUser(f"这台没装 {BR.display_name(wanted)}。请先在管理界面“浏览器”页装你准备的安装包，再重新运行")
    raise NeedsUser("这台没有浏览器。把参数 install 设成 1 自动装内置浏览器，或在“浏览器”页装一个")


class BrowserGone(RuntimeError):
    """第 9 版：浏览器崩溃、进程退出或不在前台。"""


def check_browser(d, pkg, state):
    """第 9 版（报告 6.1）：确认浏览器进程还在、而且在最前面。
    state 记着之前是否见过它活着、前台连续不对的次数。出问题时抛 BrowserGone。"""
    st = BR.parse_state(shell(d, BR.state_cmd(pkg)), pkg)
    why = BR.explain_state(st, pkg)
    if st["alive"]:
        state["seen_alive"] = True
    if st["crash"] or (state.get("seen_alive") and not st["alive"]):
        raise BrowserGone(why)
    if why:
        state["bad"] = state.get("bad", 0) + 1
        if state["bad"] >= 3:          # 连续 3 次（约 3 秒）都不对才算，避开切换界面的一瞬间
            raise BrowserGone(why)
    else:
        state["bad"] = 0
    return st


_NODE = re.compile(r"<node\b([^>]*)>")
_ATTR = re.compile(r'([\w-]+)="([^"]*)"')


def screen_nodes(d):
    """第 10 版：读一次整屏界面，返回每个控件的属性（text、content-desc、resource-id）。"""
    try:
        xml = d.dump_hierarchy() or ""
    except Exception:
        return []
    return [dict(_ATTR.findall(m.group(1))) for m in _NODE.finditer(xml)]


def wait_loaded(d, ctx, pkg, url, timeout):
    """等页面加载完。内置浏览器看“页面状态”；其他浏览器看地址栏和进度条。
    第 9 版：每秒确认一次浏览器还活着、在前台，否则报错（不再“固定等 8 秒”后算完成）。
    第 10 版：每轮只读一次整屏界面再在里面找，Houdini 这种慢环境也能按时结束。"""
    host = url.split("://", 1)[-1].split("/")[0].split(":")[0]
    start = time.monotonic()
    end = start + timeout
    state = {}
    while time.monotonic() < end:
        ctx.check()
        check_browser(d, pkg, state)
        nodes = screen_nodes(d)
        if pkg == BR.BUILTIN_PKG:
            text = next((n.get("text", "") for n in nodes if n.get("content-desc") == "页面状态"), "")
            if text == "完成":
                return True
            if text.startswith("出错"):
                raise RuntimeError(f"网页没打开：{text}")
        else:
            texts = {n.get("text", "") for n in nodes} | {n.get("content-desc", "") for n in nodes}
            for t in CHROME_FRE_TEXTS:
                if t in texts:
                    raise NeedsUser(f"{BR.display_name(pkg)} 第一次打开在问“{t}”。接受条款和登录要你自己决定，"
                                    "请在一控多里点一次，再重新运行")
            ids = {n.get("resource-id", ""): n for n in nodes}
            bar = ids.get(f"{pkg}:id/url_bar")
            busy = f"{pkg}:id/progress" in ids or f"{pkg}:id/progress_bar" in ids
            if bar is not None and host in bar.get("text", "") and not busy:
                return True
            if bar is None and nodes and time.monotonic() > start + 8:
                # 第 8 版（报告 6.3）：把原因写进日志，不让人误以为加载用了 8 秒
                # 第 9 版（报告 6.1）：继续之前先确认浏览器还活着、在前台
                check_browser(d, pkg, {"seen_alive": True, "bad": 2})
                ctx.log(f"{BR.display_name(pkg)} 的界面认不出加载进度，确认它在前台后，等了 8 秒继续"
                        "（加载用时没有记录）")
                return None
        ctx.sleep(0.5)
    check_browser(d, pkg, {"seen_alive": True, "bad": 2})
    ctx.log(f"等了 {timeout:g} 秒页面还没加载完，浏览器还在前台，照样继续")
    return False


def run(d, ctx):
    p = ctx.params
    url = BR.normalize_url(p.get("url", "example.com"))
    wanted = p.get("browser", "auto").strip() or "auto"
    wanted = ALIASES.get(wanted, wanted)
    allow_install = str(p.get("install", "1")) != "0"
    scrolls = int(p.get("scrolls", 3))
    timeout = float(p.get("wait", 30))

    pkg = choose(d, ctx, wanted, allow_install)
    ctx.log(f"用 {BR.display_name(pkg)} 打开 {url}")
    ctx.wait_all("browser-ready")                      # 几台都准备好再一起打开
    out = shell(d, BR.open_url_cmd(url, pkg))
    if "Error" in out:
        raise RuntimeError(f"打开失败：{out.strip()[-200:]}")
    t0 = time.monotonic()
    if wait_loaded(d, ctx, pkg, url, timeout):
        ctx.log(f"页面加载用了 {time.monotonic() - t0:.1f} 秒")

    ctx.wait_all("page-loaded")
    w, h = d.window_size()
    for i in range(scrolls):
        ctx.wait_all(f"scroll-{i}", timeout=30)        # 每次翻页前对齐一次
        d.swipe(w // 2, int(h * 0.75), w // 2, int(h * 0.35), 0.3)
        ctx.sleep(1.0)
    check_browser(d, pkg, {"seen_alive": True, "bad": 2})   # 结束前再确认一次，崩了就不算完成
    # 第 8 版（报告 6.3）：“完成”由运行器统一记一次，脚本里不再重复打印
