"""实例管理：通过 WSL 调用 docker 和 wsl/ 目录里的脚本，启动、停止、重启 Redroid 实例。

在 Windows 上，所有命令前面加 `wsl -e`，在 WSL 默认的 Ubuntu 里执行；
在 Linux 上（例如云端测试）直接执行。命令执行函数可以替换，方便测试。
"""
import os
import re
import subprocess
import sys

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT, "sync"))

from devices import load_config  # noqa: E402


def default_exec(cmd, timeout=600):
    r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    return r.returncode, _decode(r.stdout), _decode(r.stderr)


def _decode(b):
    # wsl.exe 自己的报错（比如没装发行版）是 UTF-16，其余是 UTF-8
    if b[:2] == b"\xff\xfe" or (len(b) > 3 and b[1:2] == b"\x00" and b[3:4] == b"\x00"):
        text = b.decode("utf-16-le", "replace").lstrip("\ufeff")
    else:
        text = b.decode("utf-8", "replace")
    return strip_wsl_notices(text)


_WSL_NOTICE = re.compile(r"^\s*wsl:\s.*(localhost|代理|proxy|镜像|mirrored|NAT)", re.I)


def strip_wsl_notices(text):
    """第 9 版（报告 6.4）：去掉 wsl.exe 每次都会打印的提示（例如“检测到 localhost 代理配置，
    但未镜像到 WSL”），它和我们的命令无关，混进状态说明会让人以为环境有问题。"""
    if "wsl:" not in text:
        return text
    return "\n".join(line for line in text.replace("\x00", "").splitlines() if not _WSL_NOTICE.match(line)) + \
        ("\n" if text.endswith("\n") else "")


def windows_to_wsl_path(path):
    """C:\\a\\b -> /mnt/c/a/b。只处理盘符路径，和 wslpath 的默认结果一致。"""
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", path)
    if not m:
        return path.replace("\\", "/")
    return f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/")


class Instance:
    def __init__(self, name, state, port=None, booted=None, serial=None):
        self._serial = serial     # 不是本工具开的实例时，直接用 adb 里的序列号
        self.name = name          # redroid-1
        self.state = state        # running / exited / created ...
        self.port = port          # Windows 这边的 adb 端口，例如 5556
        self.booted = booted      # 安卓是否开机完成（只对运行中的实例检查）

    @property
    def serial(self):
        if self._serial:
            return self._serial
        return f"127.0.0.1:{self.port}" if self.port else None

    @property
    def running(self):
        return self.state in ("running", "adb")

    def __repr__(self):
        return f"Instance({self.name}, {self.state}, {self.port}, {self.booted})"


def parse_ps(out):
    """解析 docker ps -a --format '{{.Names}}\\t{{.State}}\\t{{.Ports}}' 的输出。"""
    items = []
    for line in out.splitlines():
        parts = line.strip().split("\t")
        if not parts or not parts[0].startswith("redroid-"):
            continue
        name = parts[0]
        state = parts[1] if len(parts) > 1 else "unknown"
        port = None
        if len(parts) > 2:
            m = re.search(r":(\d+)->5555/tcp", parts[2])
            if m:
                port = int(m.group(1))
        items.append(Instance(name, state, port))

    def key(i):
        m = re.search(r"(\d+)$", i.name)
        return int(m.group(1)) if m else 0
    return sorted(items, key=key)


def port_for(name, base_port=5556):
    """停止的容器 docker ps 不显示端口，按 start_instances.sh 的规则推算。"""
    m = re.search(r"(\d+)$", name)
    return base_port + int(m.group(1)) - 1 if m else None


class InstanceManager:
    def __init__(self, exec_fn=None, use_wsl=None, project_dir=PROJECT, base_port=5556, distro=None, user=None):
        self.exec = exec_fn or default_exec
        self.use_wsl = (sys.platform == "win32") if use_wsl is None else use_wsl
        self.project_dir = project_dir
        self.base_port = base_port
        # 装了多个 Linux 发行版时，用环境变量 WSL_DISTRO 指定装 Docker 的那个（wsl -l 可查看名字）
        # 第 6 版：首次设置（环境页）选好的发行版和用户存在设置文件里；用 root 运行可以不用 sudo 密码
        cfg = load_config()
        self.distro = distro if distro is not None else (os.environ.get("WSL_DISTRO") or cfg.get("wsl_distro", ""))
        self.user = user if user is not None else (os.environ.get("WSL_USER") or cfg.get("wsl_user", ""))
        self._paths = {}

    # ---- 命令拼装 ----
    def _wrap(self, args, env=None):
        env_args = [f"{k}={v}" for k, v in (env or {}).items()]
        inner = (["env"] + env_args if env_args else []) + list(args)
        if not self.use_wsl:
            return inner
        return (["wsl"] + (["-d", self.distro] if self.distro else []) + (["-u", self.user] if self.user else [])
                + ["-e"] + inner)

    def script_path(self, name):
        p = os.path.join(self.project_dir, "wsl", name)
        if not self.use_wsl:
            return p
        if p not in self._paths:
            # 优先让 WSL 自己换算路径（和 start_watchdog.bat 一样），失败再按 /mnt/c/... 规则推算
            try:
                code, out, _ = self.exec(self._wrap(["wslpath", "-a", p]), timeout=20)
                self._paths[p] = out.strip() if code == 0 and out.strip() else windows_to_wsl_path(p)
            except Exception:
                self._paths[p] = windows_to_wsl_path(p)
        return self._paths[p]

    def _run(self, args, env=None, timeout=600):
        code, out, err = self.exec(self._wrap(args, env), timeout=timeout)
        if code != 0:
            raise RuntimeError((err or out).strip()[-400:] or f"命令失败，返回码 {code}")
        return out

    # ---- 查询 ----
    def list(self, check_boot=True):
        out = self._run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Ports}}"], timeout=30)
        items = parse_ps(out)
        for i in items:
            if i.port is None:
                i.port = port_for(i.name, self.base_port)
            if check_boot and i.running:
                try:
                    v = self._run(["docker", "exec", i.name, "/system/bin/getprop", "sys.boot_completed"],
                                  timeout=10)
                    i.booted = v.strip() == "1"
                except Exception:
                    i.booted = False
        return items

    # ---- 操作 ----
    def start(self, count, env=None):
        """新建或启动 redroid-1..count。env 可传 CPUS、MEM、MAIN_CPUS 等（见 start_instances.sh）。"""
        from devices import instance_env
        full = dict(instance_env())     # 第 9 版：设置文件里的镜像和 ARM 转译方式
        full.update(env or {})
        return self._run(["bash", self.script_path("start_instances.sh"), str(int(count))], env=full, timeout=900)

    def stop(self, names):
        return self._run(["docker", "stop"] + list(names), timeout=120) if names else ""

    def restart(self, names):
        return self._run(["docker", "restart"] + list(names), timeout=180) if names else ""

    def start_existing(self, names):
        return self._run(["docker", "start"] + list(names), timeout=120) if names else ""
