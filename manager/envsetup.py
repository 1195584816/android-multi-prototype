"""第 6 版：首次设置（环境检查和一键设置），管理界面的“环境”页和命令行 amctl setup 共用。

按顺序检查并在需要时设置：
  1. 虚拟化：BIOS 里的 Intel VT-x / AMD SVM 有没有打开。只能你自己在 BIOS 里打开，程序做不了。
  2. WSL：没装就用管理员权限运行 wsl --install --no-distribution（会弹出“是否允许更改”的窗口），
     装完要重启一次电脑。
  3. Linux 发行版：已有 Ubuntu 就用它；没有就装 Ubuntu-24.04（要联网，从微软下载）。
  4. 内核：把安装包里预先编好的内核复制到 C:\\wsl-kernel，写进 .wslconfig（原文件先备份），
     然后重启 WSL（wsl --shutdown，会关掉所有 Ubuntu 窗口和 Docker）。
  5. Docker：在发行版里装 docker.io。
  6. 安卓镜像：安装包里带了镜像文件就导入，否则下载（约 800 MB）。
  7. scrcpy：找不到就从 scrcpy 官方 GitHub 发布页下载，并用发布页给的校验值核对；也可以自己选目录。
     没有 scrcpy 也能用（用自带的 adb），只是没有视频预览。
  8. 启动实例并连接 adb。

所有外部命令都经过 Runner，测试时可以换成假的。这个模块不依赖界面库。
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PROJECT, "sync"))

from devices import config_path, default_scrcpy_dir, load_config, save_config  # noqa: E402
from instances import _decode, windows_to_wsl_path  # noqa: E402

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
INSTALL_ROOT = os.path.dirname(PROJECT)           # 安装版：{安装目录}\app 的上一级
KERNEL_NAME = "bzImage-redroid"
KERNEL_DIR = r"C:\wsl-kernel"
DEFAULT_DISTRO = "Ubuntu-24.04"
DEFAULT_IMAGE = "redroid/redroid:12.0.0-latest"
SCRCPY_API = "https://api.github.com/repos/Genymobile/scrcpy/releases/latest"

OK, TODO, FAIL, REBOOT, USER = "ok", "todo", "fail", "reboot", "user"
STATE_TEXT = {OK: "正常", TODO: "待设置", FAIL: "出错", REBOOT: "需要重启电脑", USER: "需要你操作"}


class Runner:
    """执行外部命令。返回 (返回码, 输出文字)。测试时替换。"""

    def run(self, args, timeout=600, env=None):
        e = dict(os.environ)
        e["WSL_UTF8"] = "1"          # 让 wsl.exe 自己的提示用 UTF-8 输出
        if env:
            e.update(env)
        try:
            r = subprocess.run(args, capture_output=True, timeout=timeout, env=e, creationflags=_NO_WINDOW)
        except FileNotFoundError:
            return 127, f"找不到程序 {args[0]}"
        except subprocess.TimeoutExpired:
            return 124, f"超时（{timeout} 秒）：{' '.join(args[:4])}"
        return r.returncode, (_decode(r.stdout) + _decode(r.stderr)).replace("\x00", "")

    def run_admin(self, exe, params, timeout=1800):
        """用管理员权限运行并等待结束（Windows 会弹出“是否允许更改”的窗口）。返回 (返回码, 说明)。"""
        if sys.platform != "win32":
            return self.run([exe] + params.split(), timeout=timeout)
        import ctypes
        from ctypes import wintypes

        class SHELLEXECUTEINFOW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                        ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                        ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                        ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
        info = SHELLEXECUTEINFOW()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = 0x00000040          # SEE_MASK_NOCLOSEPROCESS
        info.lpVerb = "runas"
        info.lpFile = exe
        info.lpParameters = params
        info.nShow = 1
        if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
            err = ctypes.GetLastError()
            if err == 1223:
                return 1223, "你在“是否允许更改”的窗口里选了“否”"
            return err, f"无法以管理员身份运行（错误 {err}）"
        k32 = ctypes.windll.kernel32
        k32.WaitForSingleObject(info.hProcess, int(timeout * 1000))
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        k32.CloseHandle(info.hProcess)
        return code.value, ""


class Step:
    def __init__(self, key, title):
        self.key = key
        self.title = title
        self.state = TODO
        self.detail = ""

    def set(self, state, detail=""):
        self.state = state
        self.detail = detail
        return self


class EnvSetup:
    """检查和设置运行环境。log(text) 输出进度；ask(question) 返回 True/False（界面里弹窗确认）。"""

    def __init__(self, runner=None, log=None, ask=None, install_root=INSTALL_ROOT, count=3,
                 home=None, kernel_dir=KERNEL_DIR, is_windows=None):
        self.r = runner or Runner()
        self.log = log or (lambda text: print(text, flush=True))
        self.ask = ask or (lambda q: True)
        self.root = install_root
        self.count = count
        self.home = home or os.path.expanduser("~")
        self.kernel_dir = kernel_dir
        self.is_windows = (sys.platform == "win32") if is_windows is None else is_windows
        self.cfg = load_config()
        self.steps = [Step("virt", "电脑的虚拟化功能（BIOS）"), Step("wsl", "WSL"),
                      Step("distro", "Linux 发行版"), Step("kernel", "预装内核"),
                      Step("docker", "Docker"), Step("image", "安卓镜像"), Step("scrcpy", "scrcpy（画面工具）"),
                      Step("instances", "启动实例并连接")]
        self.by_key = {s.key: s for s in self.steps}

    # ---- 小工具 ----
    @property
    def distro(self):
        return self.cfg.get("wsl_distro", "")

    def wsl(self, *args, timeout=600, user="root"):
        cmd = ["wsl"] + (["-d", self.distro] if self.distro else []) + (["-u", user] if user else []) + ["-e"]
        return self.r.run(cmd + list(args), timeout=timeout)

    def wsl_sh(self, script, timeout=600):
        return self.wsl("sh", "-c", script, timeout=timeout)

    def _save(self, **kw):
        self.cfg.update(kw)
        save_config(**kw)

    def bundled(self, *parts):
        p = os.path.join(self.root, *parts)
        return p if os.path.exists(p) else None

    def rebooted_since(self, iso):
        """电脑在 iso 这个时间之后重启过吗。"""
        try:
            t = datetime.datetime.fromisoformat(iso)
        except ValueError:
            return True
        return boot_time() > t

    # ---- 1. 虚拟化 ----
    def check_virt(self):
        s = self.by_key["virt"]
        if not self.is_windows:
            return s.set(OK, "不是 Windows，跳过")
        code, out = self.r.run(["powershell", "-NoProfile", "-Command",
                                "$c=Get-CimInstance Win32_ComputerSystem; $p=Get-CimInstance Win32_Processor;"
                                "'H=' + $c.HypervisorPresent; 'V=' + ($p | Select-Object -First 1)"
                                ".VirtualizationFirmwareEnabled"], timeout=60)
        if "H=True" in out:
            return s.set(OK, "已打开（系统的虚拟化平台正在运行）")
        if "V=True" in out:
            return s.set(OK, "BIOS 里已打开")
        if "V=False" in out:
            return s.set(USER, "BIOS 里的虚拟化没打开。请重启电脑进 BIOS（开机时按 Del、F2 或 F10，"
                               "不同电脑不一样），把 Intel Virtualization Technology（VT-x）或 AMD SVM 设为 Enabled，"
                               "保存后再打开本程序。这一步只能你自己做。")
        return s.set(OK, f"读不到虚拟化状态，先继续（{out.strip()[:80]}）")

    # ---- 2. WSL ----
    def check_wsl(self):
        s = self.by_key["wsl"]
        if not self.is_windows:
            return s.set(OK, "不是 Windows，跳过")
        code, out = self.r.run(["wsl", "--status"], timeout=60)
        if code == 0:
            return s.set(OK, "已安装")
        req = self.cfg.get("wsl_install_requested")
        if req and not self.rebooted_since(req):
            return s.set(REBOOT, "已经安装过 WSL，请重启电脑后再打开本程序继续")
        return s.set(TODO, "没有安装（需要管理员权限，装完要重启一次电脑）")

    def setup_wsl(self):
        s = self.by_key["wsl"]
        if not self.ask("接下来以管理员身份安装 WSL（会弹出“是否允许更改”的窗口，选“是”）。"
                        "装完需要重启一次电脑。现在安装吗？"):
            return s.set(USER, "你选择了暂不安装")
        self.log("正在安装 WSL（wsl --install --no-distribution），需要几分钟……")
        code, msg = self.r.run_admin("wsl.exe", "--install --no-distribution")
        if code != 0:
            return s.set(FAIL, f"安装 WSL 失败（返回码 {code}）。{msg}")
        self._save(wsl_install_requested=datetime.datetime.now().isoformat(timespec="seconds"))
        code, _ = self.r.run(["wsl", "--status"], timeout=60)
        if code == 0:
            return s.set(OK, "已安装")
        return s.set(REBOOT, "WSL 已安装，请重启电脑后再打开本程序继续")

    # ---- 3. 发行版 ----
    def list_distros(self):
        code, out = self.r.run(["wsl", "-l", "-q"], timeout=60)
        if code != 0:
            return []
        names = [x.strip().lstrip("\ufeff") for x in out.splitlines()]
        return [n for n in names if n and not n.lower().startswith("docker-desktop")]

    def check_distro(self):
        s = self.by_key["distro"]
        if not self.is_windows:
            return s.set(OK, "不是 Windows，跳过")
        names = self.list_distros()
        cur = self.distro
        if cur and cur in names:
            return s.set(OK, cur)
        ubuntu = [n for n in names if n.lower().startswith("ubuntu")]
        if ubuntu:
            pick = DEFAULT_DISTRO if DEFAULT_DISTRO in ubuntu else ubuntu[0]
            self._save(wsl_distro=pick, wsl_user="root")
            return s.set(OK, f"用已有的 {pick}")
        return s.set(TODO, f"没有 Ubuntu，将安装 {DEFAULT_DISTRO}（要联网，约 400 MB）")

    def setup_distro(self):
        s = self.by_key["distro"]
        self.log(f"正在安装 {DEFAULT_DISTRO}（wsl --install -d {DEFAULT_DISTRO} --no-launch），要几分钟……")
        code, out = self.r.run(["wsl", "--install", "-d", DEFAULT_DISTRO, "--no-launch"], timeout=3600)
        if code != 0 and DEFAULT_DISTRO not in self.list_distros():
            return s.set(FAIL, f"安装失败：{out.strip()[-200:]}")
        self._save(wsl_distro=DEFAULT_DISTRO, wsl_user="root")
        # 用 root 跑一次完成初始化（不创建普通用户，本程序都用 root 运行 docker）
        code, out = self.wsl("true", timeout=600)
        if code != 0:
            return s.set(FAIL, f"发行版装好了但打不开：{out.strip()[-200:]}")
        return s.set(OK, DEFAULT_DISTRO)

    # ---- 4. 内核 ----
    def wslconfig_path(self):
        return os.path.join(self.home, ".wslconfig")

    def kernel_target(self):
        return os.path.join(self.kernel_dir, KERNEL_NAME)

    def check_kernel(self):
        s = self.by_key["kernel"]
        if not self.is_windows:
            return s.set(OK, "不是 Windows，跳过")
        code, out = self.wsl("uname", "-r", timeout=120)
        src = self.bundled("kernel", KERNEL_NAME)
        if code == 0 and "redroid" in out:
            # 第 7 版（报告 6.6）：版本号里有 redroid 还不够，旧版内核的版本号也一样。
            # 再比较正在用的内核文件和安装包自带的是不是同一份。
            cur = self.configured_kernel()
            if not src or not cur or not os.path.exists(cur):
                return s.set(OK, out.strip())
            cur_hash, new_hash = file_sha256(cur), file_sha256(src)
            if cur_hash == new_hash:
                return s.set(OK, f"{out.strip()}（和安装包自带的是同一份）")
            if self.cfg.get("kernel_keep_sha256") == cur_hash:
                return s.set(OK, f"{out.strip()}（你选择了保留现在的内核）")
            return s.set(TODO, f"正在用的内核 {os.path.basename(cur)} 和安装包自带的不是同一份"
                               f"（{cur_hash[:8]}… 和 {new_hash[:8]}…），可以换成自带的")
        src = self.bundled("kernel", KERNEL_NAME)
        if not src:
            return s.set(USER, "安装包里没有预装内核。请按说明文档自己编译（wsl/build_wsl_kernel.sh）")
        return s.set(TODO, f"当前内核 {out.strip()[:60] or '未知'}，将换成预装内核")

    def configured_kernel(self):
        """.wslconfig 里 kernel= 指向的文件（没写时返回 None）。"""
        try:
            with open(self.wslconfig_path(), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return None
        in_wsl2 = False
        for line in text.splitlines():
            st = line.strip()
            if st.startswith("[") and st.endswith("]"):
                in_wsl2 = st.lower() == "[wsl2]"
                continue
            m = re.match(r"^\s*kernel\s*=\s*(.+?)\s*$", line)
            if in_wsl2 and m:
                return m.group(1).strip('"').replace("\\\\", "\\")
        return None

    @staticmethod
    def update_wslconfig(text, kernel_path):
        """在 .wslconfig 文本的 [wsl2] 段里设置 kernel=，保留其他内容。返回新文本。"""
        value = kernel_path.replace("\\", "\\\\")
        lines = text.splitlines()
        out, in_wsl2, done, saw_wsl2 = [], False, False, False
        for line in lines:
            st = line.strip()
            if st.startswith("[") and st.endswith("]"):
                if in_wsl2 and not done:
                    out.append(f"kernel={value}")
                    done = True
                in_wsl2 = st.lower() == "[wsl2]"
                saw_wsl2 = saw_wsl2 or in_wsl2
                out.append(line)
                continue
            if in_wsl2 and re.match(r"^\s*kernel\s*=", line):
                if not done:
                    out.append(f"kernel={value}")
                    done = True
                continue
            out.append(line)
        if in_wsl2 and not done:
            out.append(f"kernel={value}")
            done = True
        if not saw_wsl2:
            if out and out[-1].strip():
                out.append("")
            out += ["[wsl2]", f"kernel={value}", "memory=9GB", "swap=4GB", "vmIdleTimeout=86400000"]
        return "\n".join(out) + "\n"

    def setup_kernel(self):
        s = self.by_key["kernel"]
        src = self.bundled("kernel", KERNEL_NAME)
        if not src:
            return s.set(USER, "安装包里没有预装内核")
        replacing = "不是同一份" in (s.detail or "")
        question = ("接下来换上预装内核：会把原来的 .wslconfig 备份，再重启 WSL"
                    "（所有 Ubuntu 窗口、Docker 和正在运行的安卓实例都会关掉）。继续吗？")
        if replacing:
            question = ("正在用的 redroid 内核和安装包自带的不是同一份（可能是以前的版本，也可能是你自己编的，"
                        "例如带 ANDROID_NET=1 的）。要换成安装包自带的吗？旧内核会备份成 .bak 文件，"
                        "WSL 会重启（Ubuntu、Docker 和安卓实例都会关掉）。\n选“否”会保留现在的内核，以后不再提示。")
        if not self.ask(question):
            if replacing:
                cur = self.configured_kernel()
                if cur and os.path.exists(cur):
                    self._save(kernel_keep_sha256=file_sha256(cur))
                return s.set(OK, "保留现在的内核")
            return s.set(USER, "你选择了暂不换内核")
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.r.run(["wsl", "--shutdown"], timeout=120)
        time.sleep(3)
        try:
            os.makedirs(self.kernel_dir, exist_ok=True)
            dst = self.kernel_target()
            if os.path.exists(dst):
                shutil.copy2(dst, f"{dst}.bak-{stamp}")
            for i in range(5):
                try:
                    shutil.copyfile(src, dst)
                    break
                except PermissionError:
                    if i == 4:
                        raise
                    time.sleep(3)
            cfgp = self.wslconfig_path()
            old = ""
            if os.path.exists(cfgp):
                with open(cfgp, encoding="utf-8", errors="replace") as f:
                    old = f.read()
                shutil.copy2(cfgp, f"{cfgp}.bak-{stamp}")
            with open(cfgp, "w", encoding="utf-8") as f:
                f.write(self.update_wslconfig(old, dst))
        except OSError as e:
            return s.set(FAIL, f"复制内核或写 .wslconfig 失败：{e}")
        self._save(kernel_installed=stamp)
        self.log(f"内核已复制到 {self.kernel_target()}，.wslconfig 已更新（原文件备份为 .wslconfig.bak-{stamp}）")
        code, out = self.wsl("uname", "-r", timeout=300)
        if code == 0 and "redroid" in out:
            return s.set(OK, out.strip())
        return s.set(FAIL, "换内核后 WSL 没有用上新内核或启动失败。恢复方法：把 .wslconfig 里 kernel= 那一行前面加 #，"
                           f"再运行 wsl --shutdown。输出：{out.strip()[-160:]}")

    # ---- 5. Docker ----
    def check_docker(self):
        s = self.by_key["docker"]
        code, out = self.wsl_sh("command -v docker >/dev/null && docker info >/dev/null 2>&1 && echo DOCKER_OK",
                                timeout=120)
        if "DOCKER_OK" in out:
            return s.set(OK, "已安装并在运行")
        return s.set(TODO, "将在发行版里安装 docker.io（要联网）")

    def setup_docker(self):
        s = self.by_key["docker"]
        self.log("正在安装 Docker（apt-get install docker.io），要几分钟……")
        script = ("set -e; export DEBIAN_FRONTEND=noninteractive; "
                  "if ! command -v docker >/dev/null; then apt-get update && apt-get install -y docker.io; fi; "
                  "grep -q '^systemd=true' /etc/wsl.conf 2>/dev/null || "
                  "{ printf '[boot]\\nsystemd=true\\n' >> /etc/wsl.conf; }; "
                  "(systemctl enable --now docker 2>/dev/null || service docker start) >/dev/null 2>&1 || true; "
                  "for i in 1 2 3 4 5 6 7 8 9 10; do docker info >/dev/null 2>&1 && break; sleep 2; done; "
                  "docker info >/dev/null && echo DOCKER_OK")
        code, out = self.wsl_sh(script, timeout=1800)
        if "DOCKER_OK" in out:
            return s.set(OK, "已安装并在运行")
        return s.set(FAIL, f"安装 Docker 失败：{out.strip()[-240:]}")

    # ---- 6. 安卓镜像 ----
    @property
    def image(self):
        return self.cfg.get("image", DEFAULT_IMAGE)

    def check_image(self):
        s = self.by_key["image"]
        code, out = self.wsl("docker", "image", "inspect", self.image, "--format", "IMAGE_OK", timeout=60)
        if "IMAGE_OK" in out:
            return s.set(OK, self.image)
        tar = self.bundled("images", "redroid.tar")
        return s.set(TODO, "将导入安装包里的镜像" if tar else f"将下载 {self.image}（约 800 MB）")

    def setup_image(self):
        s = self.by_key["image"]
        tar = self.bundled("images", "redroid.tar")
        if tar:
            self.log("正在导入安卓镜像……")
            code, out = self.wsl("docker", "load", "-i", windows_to_wsl_path(tar), timeout=3600)
        else:
            mirror = self.cfg.get("mirror", "")
            self.log(f"正在下载 {self.image}（约 800 MB）……" + (f" 使用镜像站 {mirror}" if mirror else ""))
            if mirror:
                code, out = self.wsl_sh(f"docker pull '{mirror}/{self.image}' && "
                                        f"docker tag '{mirror}/{self.image}' '{self.image}'", timeout=7200)
            else:
                code, out = self.wsl("docker", "pull", self.image, timeout=7200)
        if code != 0:
            return s.set(FAIL, "镜像准备失败。网络慢可以在设置文件里填 mirror（镜像站域名）后重试。"
                               f"输出：{out.strip()[-200:]}")
        return s.set(OK, self.image)

    # ---- 7. scrcpy ----
    def check_scrcpy(self):
        s = self.by_key["scrcpy"]
        d = default_scrcpy_dir()
        if os.path.exists(os.path.join(d, "scrcpy-server")):
            return s.set(OK, d)
        return s.set(TODO, "没找到。将从 scrcpy 官方发布页下载；也可以点“选 scrcpy 目录”用已有的。"
                           "没有 scrcpy 也能用（没有视频预览）")

    def set_scrcpy_dir(self, d):
        if not os.path.exists(os.path.join(d, "scrcpy-server")):
            raise ValueError(f"{d} 里没有 scrcpy-server，请选 scrcpy 的解压目录")
        self._save(scrcpy_dir=d)
        self.by_key["scrcpy"].set(OK, d)

    def setup_scrcpy(self, fetch=None):
        """从 GitHub 官方发布页下载最新的 Windows 64 位版本，按 SHA256SUMS 核对后解压。"""
        s = self.by_key["scrcpy"]
        fetch = fetch or _http_get
        try:
            rel = json.loads(fetch(SCRCPY_API).decode("utf-8"))
            assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
            name = next((n for n in assets if re.match(r"scrcpy-win64-v[\d.]+\.zip$", n)), None)
            if not name:
                return s.set(FAIL, "发布页里没有找到 Windows 64 位的压缩包")
            for u in [assets[name]] + [v for k, v in assets.items() if k.upper().startswith("SHA256SUMS")]:
                if not u.startswith("https://github.com/Genymobile/scrcpy/releases/download/"):
                    return s.set(FAIL, "下载地址不是 scrcpy 官方发布页，已停止")
            self.log(f"正在下载 {name}……")
            data = fetch(assets[name])
            sums = next((v for k, v in assets.items() if k.upper().startswith("SHA256SUMS")), None)
            if sums:
                import hashlib
                want = None
                for line in fetch(sums).decode("utf-8", "replace").splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[-1].lstrip("*") == name:
                        want = parts[0].lower()
                got = hashlib.sha256(data).hexdigest()
                if want and want != got:
                    return s.set(FAIL, "下载的文件校验不对，已丢弃。请稍后重试")
                if not want:
                    self.log("提示：校验文件里没有这个压缩包的记录，跳过核对")
            base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.dirname(config_path()), "AndroidMulti")
            os.makedirs(base, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                zp = os.path.join(tmp, name)
                with open(zp, "wb") as f:
                    f.write(data)
                with zipfile.ZipFile(zp) as z:
                    for m in z.namelist():
                        if m.startswith("/") or ".." in m.replace("\\", "/").split("/"):
                            return s.set(FAIL, "压缩包里有不安全的路径，已停止")
                    z.extractall(tmp)
                top = name[:-4]
                src = os.path.join(tmp, top)
                if not os.path.isdir(src):
                    src = tmp
                dst = os.path.join(base, top)
                if os.path.exists(dst):
                    shutil.rmtree(dst)
                shutil.move(src, dst)
            self.set_scrcpy_dir(dst)
            return s
        except Exception as e:
            return s.set(FAIL, f"下载 scrcpy 失败：{e}。可以自己下载解压后点“选 scrcpy 目录”，"
                               "或者先不装（没有视频预览）")

    # ---- 8. 实例 ----
    def check_instances(self):
        s = self.by_key["instances"]
        code, out = self.wsl("docker", "ps", "--format", "{{.Names}}", timeout=60)
        running = [x for x in out.split() if x.startswith("redroid-")]
        if code == 0 and len(running) >= self.count:
            return s.set(OK, f"{len(running)} 台在运行")
        return s.set(TODO, f"将启动 {self.count} 台实例")

    def setup_instances(self):
        s = self.by_key["instances"]
        script = windows_to_wsl_path(os.path.join(PROJECT, "wsl", "start_instances.sh")) if self.is_windows \
            else os.path.join(PROJECT, "wsl", "start_instances.sh")
        self.log(f"正在启动 {self.count} 台实例……")
        from devices import instance_env
        env_args = [f"{k}={v}" for k, v in instance_env(self.cfg).items()]
        code, out = self.wsl(*((["env"] + env_args) if env_args else []), "bash", script, str(self.count),
                             timeout=1800)
        if code != 0:
            return s.set(FAIL, f"启动实例失败：{out.strip()[-240:]}")
        return s.set(OK, f"已启动 {self.count} 台，开机约需 1 分钟，之后在左边列表点“连接 adb”")

    # ---- 总流程 ----
    ORDER = [("virt", "check_virt", None), ("wsl", "check_wsl", "setup_wsl"),
             ("distro", "check_distro", "setup_distro"), ("kernel", "check_kernel", "setup_kernel"),
             ("docker", "check_docker", "setup_docker"), ("image", "check_image", "setup_image"),
             ("scrcpy", "check_scrcpy", "setup_scrcpy"), ("instances", "check_instances", "setup_instances")]

    def check_all(self, on_step=None):
        """只检查，不改动。遇到前面的步骤没好时，后面的标成“待设置”。"""
        blocked = False
        for key, check, _ in self.ORDER:
            s = self.by_key[key]
            if blocked and key != "scrcpy":
                s.set(TODO, "等前面的步骤完成")
            else:
                try:
                    getattr(self, check)()
                except Exception as e:
                    s.set(FAIL, str(e))
                if s.state != OK and key != "scrcpy":
                    blocked = True
            if on_step:
                on_step(s)
        return self.steps

    def run_all(self, on_step=None, start_instances=True):
        """逐步检查，没好的就设置；遇到要你操作、要重启或出错就停下。返回是否全部完成。"""
        for key, check, setup in self.ORDER:
            if key == "instances" and not start_instances:
                continue
            s = self.by_key[key]
            try:
                getattr(self, check)()
                if s.state == TODO and setup:
                    if on_step:
                        on_step(s)
                    getattr(self, setup)()
            except Exception as e:
                s.set(FAIL, str(e))
            if on_step:
                on_step(s)
            self.log(f"[{s.title}] {STATE_TEXT[s.state]}：{s.detail}")
            if s.state != OK:
                if key == "scrcpy":
                    continue      # 没有 scrcpy 也能用
                return False
        self._save(setup_done=True)
        return True


def file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def boot_time():
    """这次开机的时间。"""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        up = ctypes.windll.kernel32.GetTickCount64() / 1000.0
    else:
        try:
            with open("/proc/uptime") as f:
                up = float(f.read().split()[0])
        except OSError:
            up = 0.0
    return datetime.datetime.now() - datetime.timedelta(seconds=up)


def _http_get(url, timeout=120):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "android-multi-setup",
                                               "Accept": "application/octet-stream, application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def setup_done():
    return bool(load_config().get("setup_done"))
