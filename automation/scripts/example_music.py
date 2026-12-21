"""示例 3（第 5 版）：几台一起安装同一款音乐软件，搜索同一首歌，同时开始播放。

默认是 QQ音乐（包名 com.tencent.qqmusic）。换别的音乐软件改 package 参数即可，
搜索框和结果的找法是通用的，找不到时日志会写清楚卡在哪一步。

参数（管理界面“脚本”页的参数框里一行一个，命令行用 --param 名字=值）：
  package   应用包名，默认 com.tencent.qqmusic
  apk       安装包：电脑上的 .apk 文件路径，或者你信得过的下载地址（http/https）。
            已经装好的设备会跳过安装。不填且没装时，这台显示“需要你操作”。
  song      要搜的歌，默认 晴天（建议写“歌名 歌手”，结果更准）
  method    auto（默认，先试系统的“按名字播放”接口，不行再点界面）/ intent / ui
  listen    确认播放后再观察多少秒，默认 30；期间每 10 秒检查一次是否还在播
  stop      1 = 结束时暂停播放，默认 0（继续播放，方便你听或看）
  sync      1 = 各台都搜到歌以后再一起点播放（默认），0 = 各播各的

这些事脚本不会替你做，遇到时这台会停下来显示“需要你操作”：
  - 第一次打开时的用户协议、隐私政策（同意与否是你的决定）
  - 登录账号（QQ音乐很多歌要登录或会员才能完整播放）
  - 系统的权限请求（通知、存储等）
处理方法：打开“一控多”，在一台上点一次，所有实例会一起点；然后再运行一次本脚本。
"""
import hashlib
import os
import re
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile

try:
    from runner import NeedsUser
except ImportError:  # 单独导入本文件做检查时
    class NeedsUser(Exception):
        pass

DEFAULT_PACKAGE = "com.tencent.qqmusic"
DEFAULT_SONG = "晴天"
REMOTE_APK = "/data/local/tmp/msync-music.apk"

# 可以直接点掉的东西：开屏广告、升级提示、青少年模式提醒。只点“跳过/关闭/以后再说”这类按钮。
DISMISS_TEXTS = ("跳过", "以后再说", "暂不升级", "下次再说", "我知道了", "暂不开启", "Skip", "Not now")
# 第 10 版（第 9 版报告 5.2）：QQ音乐的“马上升级”弹窗只点同一个弹窗里的“取消”，不点升级。
UPGRADE_HINTS = ("马上升级", "立即升级", "立即更新", "发现新版本")
UPGRADE_CANCEL = ("取消", "暂不升级", "以后再说", "下次再说")
# 要你自己来的：协议、登录、权限。看到这些就停下。
AGREEMENT_HINTS = ("用户协议", "隐私政策", "隐私保护", "个人信息保护")
LOGIN_HINTS = ("QQ登录", "微信登录", "手机号登录", "一键登录", "登录后", "请先登录", "立即登录")
PERMISSION_PKGS = ("com.android.permissioncontroller", "com.google.android.permissioncontroller")
SEARCH_HINTS = ("搜索", "Search")
PREVIEW_HINTS = ("试听", "开通会员", "VIP")

_download_lock = threading.Lock()


# ---------------- 安装 ----------------
def shell(d, cmd):
    """d.shell 在不同版本返回字符串或带 output 的对象，统一成字符串。"""
    r = d.shell(cmd)
    return getattr(r, "output", r) or ""


def is_installed(d, package):
    return "package:" in shell(d, ["pm", "path", package])


def fetch_apk(src, ctx):
    """apk 参数是下载地址时，在电脑上下载一次，所有设备共用。返回本地路径。"""
    if not re.match(r"^https?://", src, re.I):
        path = os.path.abspath(os.path.expanduser(src))
        if not os.path.isfile(path):
            raise FileNotFoundError(f"找不到安装包 {path}")
        return path
    name = hashlib.sha1(src.encode()).hexdigest()[:12] + ".apk"
    path = os.path.join(tempfile.gettempdir(), "msync-apk-" + name)
    with _download_lock:
        if not os.path.exists(path):
            host = urllib.parse.urlparse(src).hostname
            ctx.log(f"从 {host} 下载安装包（只下载一次）")
            tmp = path + ".part"
            urllib.request.urlretrieve(src, tmp)
            os.replace(tmp, path)
    return path


def apk_abis(path):
    """安装包里带的原生库架构，例如 {'arm64-v8a'}。没有原生库返回空集合（任何设备都能装）。"""
    with zipfile.ZipFile(path) as z:
        return {n.split("/")[1] for n in z.namelist() if n.startswith("lib/") and n.count("/") >= 2}


def device_abis(d):
    return {a.strip() for a in shell(d, ["getprop", "ro.product.cpu.abilist"]).strip().split(",") if a.strip()}


def install(d, ctx, package, apk):
    if is_installed(d, package):
        ctx.log(f"{package} 已安装，跳过安装")
        return False
    if not apk:
        raise NeedsUser(f"这台还没装 {package}。请在参数里加 apk=安装包路径 或 apk=下载地址")
    path = fetch_apk(apk, ctx)
    need, have = apk_abis(path), device_abis(d)
    if need and have and not (need & have):
        raise RuntimeError(f"安装包只支持 {','.join(sorted(need))}，这台实例是 {','.join(sorted(have))}。"
                           "要换成带 ARM 转译的镜像，见 README“装 ARM 应用”")
    ctx.log(f"推送并安装 {os.path.basename(path)}（{os.path.getsize(path) // (1 << 20)} MB）")
    d.push(path, REMOTE_APK)
    out = shell(d, ["pm", "install", "-r", "-t", REMOTE_APK]).strip()
    shell(d, ["rm", "-f", REMOTE_APK])
    if "Success" not in out:
        hint = "（安装包的架构和实例不符，见 README“装 ARM 应用”）" if "ABI" in out else ""
        raise RuntimeError(f"安装失败：{out[-200:]}{hint}")
    if not is_installed(d, package):
        raise RuntimeError(f"安装完成但找不到 {package}，请检查包名是否写对")
    ctx.log("安装完成")
    return True


# ---------------- 播放状态 ----------------
def playback_state(d, package):
    """从 dumpsys media_session 读这个应用的播放状态：'playing'、'paused'、'other' 或 None（没有会话）。"""
    out = shell(d, ["dumpsys", "media_session"])
    blocks = re.split(r"\n(?=\s{2,}\S.*\bpackage=)", out)
    found = None
    for b in blocks:
        if f"package={package}" not in b:
            continue
        m = re.search(r"state=PlaybackState \{state=(\d+)", b)
        if not m:
            continue
        st = int(m.group(1))
        found = "playing" if st == 3 else ("paused" if st in (1, 2) else "other")
        if found == "playing":
            return found
    return found


def is_playing(d, package):
    if playback_state(d, package) == "playing":
        return True
    # 有的应用不发布媒体会话：再看音频服务里有没有正在播放的播放器
    out = shell(d, ["dumpsys", "audio"])
    return bool(re.search(r"state:\s*started", out)) and package in out


# ---------------- 界面 ----------------
_NODE = re.compile(r"<node\b([^>]*)>")
_ATTR = re.compile(r'([\w-]+)="([^"]*)"')
_BOUNDS = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def page_texts(d):
    xml = d.dump_hierarchy()
    return " ".join(re.findall(r'(?:text|content-desc)="([^"]+)"', xml)), xml


def node_center(xml, words):
    """第 10 版：在已经读到的界面里找文字正好是 words 之一的控件，返回 (文字, x, y)；找不到返回 None。
    直接按坐标点，不再用 d(text=...) 去等：开屏广告的“跳过”一两秒就消失，等它会超时报错（第 9 版报告 5.2）。"""
    for m in _NODE.finditer(xml):
        a = dict(_ATTR.findall(m.group(1)))
        label = a.get("text") or a.get("content-desc") or ""
        label = re.sub(r"[\d\s]+|秒", "", label)     # “跳过 3”“5秒 跳过”这类带倒计时的也算
        b = _BOUNDS.match(a.get("bounds", ""))
        if label in words and b:
            x1, y1, x2, y2 = map(int, b.groups())
            if x2 > x1 and y2 > y1:
                return label, (x1 + x2) // 2, (y1 + y2) // 2
    return None


def check_blockers(d, ctx, package):
    """处理弹窗：能点掉的点掉，要你决定的就停下。返回是否点掉了什么。
    第 10 版：只读一次界面；“跳过”之类按坐标点，点不到也不报错；升级弹窗只点“取消”。"""
    texts, xml = page_texts(d)
    pkg = (d.app_current() or {}).get("package", "")
    if pkg in PERMISSION_PKGS or "permissioncontroller" in xml:
        raise NeedsUser("系统在请求权限（允许或拒绝由你决定），请在一控多里点一次，再重新运行")
    if any(h in texts for h in AGREEMENT_HINTS) and ("同意" in texts or "Agree" in texts):
        raise NeedsUser("第一次打开要同意用户协议和隐私政策，请你自己看过后在一控多里点一次，再重新运行")
    if any(h in texts for h in UPGRADE_HINTS):
        hit = node_center(xml, UPGRADE_CANCEL)
        if hit:
            d.click(hit[1], hit[2])
            ctx.log(f"升级提示：点了“{hit[0]}”，没有升级")
            ctx.sleep(1)
            return True
    hit = node_center(xml, DISMISS_TEXTS)
    if hit:
        try:
            d.click(hit[1], hit[2])
            ctx.log(f"点掉了“{hit[0]}”")
        except Exception as e:      # 广告已经自己消失了也没关系，接着往下走
            ctx.log(f"想点“{hit[0]}”没点到（{type(e).__name__}），继续")
        ctx.sleep(1)
        return True
    return False


def ensure_foreground(d, ctx, package, timeout=45):   # 第 10 版：Houdini 上启动慢，从 25 秒放宽
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ctx.check()
        if check_blockers(d, ctx, package):
            continue
        if (d.app_current() or {}).get("package") == package:
            return
        ctx.sleep(1)
    raise RuntimeError(f"{timeout} 秒内没看到 {package} 的界面")


def find_first(d, selectors):
    for sel in selectors:
        el = d(**sel)
        if el.exists:
            return el
    return None


def open_search(d, ctx, package):
    for _ in range(4):
        el = find_first(d, [dict(resourceIdMatches=r".*[Ss]earch.*", clickable=True),
                            dict(descriptionContains="搜索"), dict(textContains="搜索"),
                            dict(resourceIdMatches=r".*[Ss]earch.*")])
        if el is not None:
            el.click()
            ctx.sleep(1.5)
            return
        if not check_blockers(d, ctx, package):
            ctx.sleep(1.5)
    raise RuntimeError("找不到搜索入口（界面可能和脚本预期的不同，可以把截图发给我）")


def type_query(d, ctx, song):
    box = find_first(d, [dict(className="android.widget.EditText", focused=True),
                         dict(className="android.widget.EditText")])
    if box is None:
        raise RuntimeError("找不到搜索输入框")
    box.click()
    d.send_keys(song, clear=True)
    ctx.sleep(0.5)
    d.press("enter")
    ctx.sleep(2.5)
    # 有的应用回车不触发搜索，要点“搜索”按钮
    btn = d(text="搜索", clickable=True)
    if btn.exists:
        btn.click()
        ctx.sleep(2.5)


def first_result(d, song):
    """搜索结果里第一个包含歌名（第一个词）的条目，排除输入框本身。"""
    key = song.split()[0]
    for i in range(12):
        el = d(textContains=key, instance=i)
        if not el.exists:
            return None
        info = el.info or {}
        if info.get("className") == "android.widget.EditText":
            continue
        return el
    return None


def play_by_intent(d, ctx, package, song):
    """安卓的“按名字播放”接口（语音助手用的）。音乐软件支持的话不需要点界面。"""
    out = shell(d, ["am", "start", "-a", "android.media.action.MEDIA_PLAY_FROM_SEARCH",
                    "-p", package, "--es", "query", song])
    if "Error" in out or "unable to resolve" in out.lower():
        ctx.log("这个应用不支持“按名字播放”接口，改用界面操作")
        return False
    return True


def wait_playing(d, ctx, package, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ctx.check()
        if is_playing(d, package):
            return True
        ctx.sleep(1)
    return False


# ---------------- 主流程 ----------------
def run(d, ctx):
    p = ctx.params
    package = p.get("package", DEFAULT_PACKAGE)
    song = p.get("song", DEFAULT_SONG).strip()
    method = p.get("method", "auto")
    listen = float(p.get("listen", 30))
    together = p.get("sync", "1") != "0"

    install(d, ctx, package, p.get("apk", "").strip())

    ctx.log(f"打开 {package}")
    d.app_start(package, stop=True)
    ctx.sleep(3)
    ensure_foreground(d, ctx, package)

    playing = False
    if method in ("auto", "intent"):
        if together:
            ctx.wait_all("准备播放")
        if play_by_intent(d, ctx, package, song):
            playing = wait_playing(d, ctx, package, 12)
            if not playing:
                ctx.log("接口调用了但没开始播放")
        if not playing and method == "intent":
            raise RuntimeError("按名字播放没有成功，换 method=ui 试试")
        ensure_foreground(d, ctx, package)

    if not playing:
        ctx.log(f"搜索“{song}”")
        open_search(d, ctx, package)
        type_query(d, ctx, song)
        item = first_result(d, song)
        if item is None:
            check_blockers(d, ctx, package)
            raise RuntimeError(f"搜索结果里找不到“{song.split()[0]}”")
        if together:
            ctx.wait_all("点播放")       # 各台都搜到了再一起点，开始时间更接近
        item.click()
        ctx.log("点了第一条结果")
        playing = wait_playing(d, ctx, package, 15)

    if not playing:
        texts, _ = page_texts(d)
        if any(h in texts for h in LOGIN_HINTS):
            raise NeedsUser("这首歌要登录才能播放，请你自己登录（可以在一控多里一起操作），再重新运行")
        check_blockers(d, ctx, package)
        raise RuntimeError("点了歌但没检测到播放（看日志和截图确认卡在哪）")

    texts, _ = page_texts(d)
    if any(h in texts for h in PREVIEW_HINTS):
        ctx.log("提示：界面上有“试听/会员”字样，可能只播放片段")
    ctx.log("正在播放")

    end = time.monotonic() + listen
    while time.monotonic() < end:
        ctx.sleep(min(10, max(0.0, end - time.monotonic())))
        if not is_playing(d, package):
            raise RuntimeError("播放中途停了（可能是试听结束、要登录或网络问题）")
    ctx.log(f"连续播放 {listen:.0f} 秒正常")

    if p.get("stop", "0") == "1":
        shell(d, ["input", "keyevent", "127"])   # 媒体暂停键
        ctx.log("已暂停")
