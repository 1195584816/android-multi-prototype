"""第 8 版：一键导出诊断包（管理界面“环境”页的“导出诊断包”，或 amctl diag）。

把排查问题要用的东西打成一个 zip，测试出问题时发这一个文件就行：
  summary.txt        程序版本、系统、环境检查结果（和“环境”页一样的 8 项）
  config.json        设置文件
  devices.txt        adb 里的设备、每台的安卓版本、CPU 架构、触摸重采样、装了哪些浏览器
  watchdog-logs.tar.gz  WSL 里看护脚本最近 3 次的崩溃日志和指标文件（有的话）
  runs/              脚本最近 3 次的失败现场留档（有的话）
导出前会把文本里的 Windows 用户名和用户目录换成 <user>，不包含任何密码或密钥文件。
"""
import datetime
import io
import json
import os
import platform
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
for sub in ("sync", "automation"):
    p = os.path.join(PROJECT, sub)
    if p not in sys.path:
        sys.path.insert(0, p)

from version import VERSION  # noqa: E402

TEXT_EXT = (".txt", ".csv", ".json", ".xml", ".log", ".md")
WSL_TAR = ("for d in /root/redroid-crash-logs /home/*/redroid-crash-logs; do [ -d \"$d\" ] && break; done; "
           "[ -d \"$d\" ] || exit 3; cd \"$d\" && tar czf - $(ls -td */ 2>/dev/null | head -n 3) "
           "$(ls metrics-*.csv 2>/dev/null) 2>/dev/null")


def default_out_path(home=None):
    home = home or os.path.expanduser("~")
    folder = next((os.path.join(home, d) for d in ("Desktop", "Documents") if os.path.isdir(os.path.join(home, d))),
                  home)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return os.path.join(folder, f"AndroidMulti-诊断包-{stamp}.zip")


def make_scrubber(user=None, home=None):
    """返回一个函数：把文字里的用户目录换成 <user-home>、用户名换成 <user>。"""
    user = user if user is not None else os.environ.get("USERNAME") or os.environ.get("USER") or ""
    home = home if home is not None else os.path.expanduser("~")
    rules = []
    for h in sorted({home, home.replace("\\", "/"), home.replace("\\", "\\\\")}, key=len, reverse=True):
        if h and len(h) > 3:
            rules.append((re.compile(re.escape(h), re.I), "<user-home>"))
    if user and len(user) >= 2:
        rules.append((re.compile(r"(?<![\w])" + re.escape(user) + r"(?![\w])", re.I), "<user>"))

    def scrub(text):
        for pat, rep in rules:
            text = pat.sub(rep, text)
        return text
    return scrub


def _device_report(adb, serials):
    import browser as BR
    lines = []
    for s in serials:
        def gp(prop):
            try:
                return adb.run("shell", f"getprop {prop}", serial=s, timeout=10, check=False).strip()
            except Exception as e:
                return f"读不到（{e}）"
        lines.append(f"[{s}] 安卓 {gp('ro.build.version.release')}，CPU 架构 {gp('ro.product.cpu.abilist')}，"
                     f"触摸重采样 ro.input.resampling={gp('ro.input.resampling') or '未设置'}")
        try:
            names = "、".join(BR.display_name(p) for p in BR.installed_browsers(adb, s)) or "没有"
            lines.append(f"    浏览器：{names}；系统 WebView：{BR.webview_info(adb, s) or '读不到'}")
        except Exception as e:
            lines.append(f"    浏览器：查不到（{e}）")
    return lines


def build(out_path=None, env=None, adb=None, wsl_run=None, evidence_root=None, user=None, home=None,
          log=print):
    """生成诊断包，返回文件路径。每一部分失败都只记一句，不影响其他部分。"""
    out_path = out_path or default_out_path(home)
    scrub = make_scrubber(user, home)
    files = {}
    notes = []

    # 1. 版本和环境检查
    summary = [f"AndroidMulti {VERSION}", f"生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
               f"系统：{platform.platform()}", f"Python：{sys.version.split()[0]}", ""]
    if env is not None:
        try:
            env.check_all()
            import envsetup as E
            summary.append("环境检查：")
            for st in env.steps:
                summary.append(f"  {st.title:<14} {E.STATE_TEXT.get(st.state, st.state):<6} {st.detail}")
        except Exception as e:
            notes.append(f"环境检查没做完：{e}")
    files["summary.txt"] = "\n".join(summary)

    # 2. 设置文件
    try:
        from devices import config_path
        with open(config_path(), encoding="utf-8") as f:
            files["config.json"] = f.read()
    except OSError:
        notes.append("没有设置文件")

    # 3. 设备
    if adb is not None:
        try:
            from devices import pick_default_serials
            serials = pick_default_serials(adb.devices())
            files["devices.txt"] = "\n".join([f"adb 设备：{', '.join(serials) or '没有'}"] +
                                             _device_report(adb, serials))
        except Exception as e:
            notes.append(f"读不到 adb 设备：{e}")

    binaries = {}
    # 4. 看护日志（WSL 里）
    if wsl_run is not None:
        try:
            rc, data = wsl_run(WSL_TAR)
            if rc == 0 and data:
                binaries["watchdog-logs.tar.gz"] = data
            else:
                notes.append("WSL 里没有看护日志（没运行过 watchdog.sh，或日志在别的目录）")
        except Exception as e:
            notes.append(f"取看护日志失败：{e}")

    # 5. 脚本失败留档（最近 3 次）
    if evidence_root is None:
        from runner import default_evidence_root
        evidence_root = default_evidence_root()
    runs = []
    if os.path.isdir(evidence_root):
        runs = sorted((d for d in os.listdir(evidence_root) if os.path.isdir(os.path.join(evidence_root, d))),
                      reverse=True)[:3]

    if notes:
        files["summary.txt"] += "\n\n说明：\n" + "\n".join("  " + n for n in notes)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, scrub(text))
        for name, data in binaries.items():
            z.writestr(name, data)
        for r in runs:
            base = os.path.join(evidence_root, r)
            for root, _dirs, names in os.walk(base):
                for n in names:
                    full = os.path.join(root, n)
                    arc = "runs/" + os.path.relpath(full, evidence_root).replace("\\", "/")
                    if n.lower().endswith(TEXT_EXT):
                        with open(full, encoding="utf-8", errors="replace") as f:
                            z.writestr(arc, scrub(f.read()))
                    else:
                        z.write(full, arc)
    log(f"诊断包已生成：{out_path}")
    return out_path


def wsl_runner(distro="", user="root"):
    """返回在 WSL 里执行 sh 命令、拿到原始输出的函数（Windows 上用）。"""
    import subprocess
    no_window = 0x08000000 if sys.platform == "win32" else 0

    def run(script):
        cmd = ["wsl"] + (["-d", distro] if distro else []) + (["-u", user] if user else []) + ["-e", "sh", "-c", script]
        r = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=no_window)
        return r.returncode, r.stdout
    return run


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="amctl diag", description="导出诊断包")
    ap.add_argument("--out", help="保存到哪里（默认桌面）")
    ap.add_argument("--no-env", action="store_true", help="不做环境检查（快一些）")
    a = ap.parse_args(argv)
    from devices import Adb, default_scrcpy_dir, find_scrcpy, load_config
    import envsetup as E
    cfg = load_config()
    env = None if a.no_env else E.EnvSetup(log=lambda t: None)
    adb = Adb(find_scrcpy(default_scrcpy_dir())[0])
    wsl = wsl_runner(cfg.get("wsl_distro", ""), cfg.get("wsl_user", "root")) if sys.platform == "win32" else None
    build(a.out, env=env, adb=adb, wsl_run=wsl)
    return 0


if __name__ == "__main__":
    sys.exit(main())
