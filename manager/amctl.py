r"""第 6 版：命令行入口（安装版里是 amctl.exe）。

    amctl status                 检查运行环境（不改动任何东西）
    amctl setup [--yes] [--count 3] [--no-start]
                                 一键设置：装 WSL、发行版、换内核、装 Docker、准备镜像和 scrcpy、启动实例
    amctl sync [参数]            打开一控多窗口（参数同 sync/sync_app.py）
    amctl run 脚本.py [参数]     在多台实例上跑自动化脚本（参数同 automation/run_script.py）
    amctl bench [参数]           测一控多偏差（参数同 tools/sync_bench.py）
    amctl browser list           第 7 版：看每台装了哪些浏览器
    amctl browser install [文件 ...]
                                 给每台装浏览器；不写文件时装内置浏览器。可以写多个文件，
                                 例如 Chrome 的 apk 和 Trichrome Library 的 apk
    amctl browser open 网址 [--browser auto|builtin|chrome|包名] [--verify 秒数]
                                 所有实例同时用浏览器打开同一个网址。打开后确认浏览器稳定运行
                                 （默认 12 秒，Houdini 镜像 18 秒，再隔 3 秒复查一次），--verify 0 不检查
    amctl apps [install]         第 10 版：看常用应用设置；install 把缺的常用应用装到每台（几台同时装）
    amctl apps set 文件 [文件 ...] 记下常用应用的安装包（你自己准备的 apk），启动实例后会自动补装
    amctl webgl on|off|status    第 10 版：在运行中的实例上打开或关闭 WebGL1 兼容模式（之后启动的应用生效）
    amctl diag [--out 文件]      第 8 版：导出诊断包（环境检查、设备、看护日志、脚本失败留档），默认存到桌面
    amctl version                显示版本号
    amctl config [名字 [值]]      第 9 版：查看或修改设置。常用：
                                   amctl config image 镜像名        启动实例用的安卓镜像
                                   amctl config arm_bridge houdini  ARM 转译方式（none / ndk / houdini）
                                   amctl config mirror 镜像站域名   下载镜像慢时用
                                   amctl config browser_verify 20   打开浏览器后确认几秒（默认自动）
                                   amctl config webgl_compat 0      启动实例时不开 WebGL1 兼容模式
                                 值写 - 表示删掉这一项。改镜像后要先删掉旧容器（见 README）
    amctl scrcpy-dir 目录        记住 scrcpy 的目录

    browser、apps、webgl 都可以加 --serials 127.0.0.1:5556,127.0.0.1:5557 只操作部分实例。
    run 的脚本路径可以写 automation\scripts\example_settings.py，也可以写完整路径。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
for sub in ("manager", "sync", "automation", "tools"):
    sys.path.insert(0, os.path.join(PROJECT, sub))


def _setup(argv):
    import argparse
    import envsetup as E
    ap = argparse.ArgumentParser(prog="amctl setup")
    ap.add_argument("--yes", action="store_true", help="遇到要确认的步骤（装 WSL、换内核）直接同意")
    ap.add_argument("--count", type=int, default=3, help="启动几台实例（默认 3）")
    ap.add_argument("--no-start", action="store_true", help="不启动实例")
    a = ap.parse_args(argv)

    def ask(q):
        if a.yes:
            print(q + " [自动同意]")
            return True
        return input(q + " 输入 y 回车继续：").strip().lower() in ("y", "yes", "是")
    env = E.EnvSetup(ask=ask, count=a.count)
    ok = env.run_all(start_instances=not a.no_start)
    print()
    for s in env.steps:
        print(f"  {s.title:<16} {E.STATE_TEXT[s.state]:<8} {s.detail}")
    if not ok:
        bad = next((s for s in env.steps if s.state not in (E.OK,) and s.key != "scrcpy"), None)
        if bad and bad.state == E.REBOOT:
            print("\n请重启电脑，然后再运行一次 amctl setup（或打开管理界面的“环境”页）。")
            return 3
        return 1
    print("\n环境已就绪。")
    return 0


def _status(_argv):
    import envsetup as E
    env = E.EnvSetup()
    env.check_all()
    for s in env.steps:
        print(f"  {s.title:<16} {E.STATE_TEXT[s.state]:<8} {s.detail}")
    return 0 if all(s.state == E.OK for s in env.steps if s.key != "scrcpy") else 1


def resolve_script(path):
    """第 7 版（报告 6.1）：脚本路径先按当前目录找，找不到再按程序目录找，
    所以在安装目录里写 automation\\scripts\\xxx.py 或 app\\automation\\scripts\\xxx.py 都可以。"""
    if not path or os.path.exists(path):
        return path
    rel = path.replace("\\", "/")
    for base in (PROJECT, os.path.dirname(PROJECT)):
        cand = os.path.join(base, *rel.split("/"))
        if os.path.exists(cand):
            return cand
    return path


def _browser(argv):
    import argparse
    import browser as BR
    from devices import Adb, default_scrcpy_dir, find_scrcpy, pick_default_serials
    ap = argparse.ArgumentParser(prog="amctl browser")
    ap.add_argument("action", choices=["list", "install", "open"])
    ap.add_argument("items", nargs="*", help="install：安装包文件；open：网址")
    ap.add_argument("--browser", default="auto", help="open 时用哪个浏览器：auto、builtin、chrome 或包名")
    ap.add_argument("--verify", type=float, help="open 时打开后确认几秒，0 表示不检查（默认自动）")
    ap.add_argument("--serials", help="只操作这些实例，逗号分隔")
    ap.add_argument("--adb", help="adb 路径（默认用 scrcpy 目录里的，或自带的）")
    a = ap.parse_args(argv)
    adb = Adb(a.adb or find_scrcpy(default_scrcpy_dir())[0])
    serials = a.serials.split(",") if a.serials else pick_default_serials(adb.devices())
    if not serials:
        print("没有找到已连接的实例。先启动实例并连接 adb。")
        return 1
    if a.action == "list":
        for s, info in BR.survey(adb, serials).items():
            if isinstance(info, Exception):
                print(f"  {s}  查不到：{info}")
            else:
                names = "、".join(BR.display_name(p) for p in info["browsers"]) or "没有浏览器"
                print(f"  {s}  {names}   WebView：{info['webview'] or '读不到'}")
        return 0
    if a.action == "install":
        plan = BR.plan_install(a.items) if a.items else BR.builtin_plan()
        for line in BR.describe_plan(plan):
            print("  " + line)
        res = BR.install_all(adb, serials, plan, log=print)
        bad = 0
        for s, r in res.items():
            if isinstance(r, Exception):
                print(f"  [{s}] 出错：{r}")
                bad += 1
            else:
                for pkg, why in r:
                    if why:
                        print(f"  [{s}] {BR.display_name(pkg)} 没装上：{why}")
                        bad += 1
        return 0 if not bad else 1
    if not a.items:
        print("请写要打开的网址，例如 amctl browser open example.com")
        return 2
    aliases = {"builtin": BR.BUILTIN_PKG, "chrome": "com.android.chrome"}
    res = BR.open_on_all(adb, serials, a.items[0], aliases.get(a.browser, a.browser), log=print, verify=a.verify)
    return 0 if all(not e for _, e in res.values()) else 1


def _devices(a):
    from devices import Adb, default_scrcpy_dir, find_scrcpy, pick_default_serials
    adb = Adb(a.adb or find_scrcpy(default_scrcpy_dir())[0])
    serials = a.serials.split(",") if a.serials else pick_default_serials(adb.devices())
    return adb, serials


def _apps(argv):
    """第 10 版：常用应用。"""
    import argparse
    import apps as A
    ap = argparse.ArgumentParser(prog="amctl apps")
    ap.add_argument("action", nargs="?", default="list", choices=["list", "install", "set", "clear"])
    ap.add_argument("files", nargs="*", help="set 时：常用应用的安装包")
    ap.add_argument("--serials")
    ap.add_argument("--adb")
    a = ap.parse_args(argv)
    if a.action == "set":
        missing = [f for f in a.files if not os.path.exists(f)]
        if not a.files or missing:
            print("找不到这些文件：" + "、".join(missing) if missing else "请写安装包文件")
            return 2
        files = [os.path.abspath(f) for f in a.files]
        A.save_presets(files)
        print("已记下常用应用，启动实例后会自动补装：")
    if a.action == "clear":
        A.save_presets([])
        print("已清空常用应用")
        return 0
    files, missing = A.preset_files()
    if a.action in ("list", "set"):
        if not files and not missing:
            print("还没有常用应用。用 amctl apps set 文件1.apk 文件2.apk 记下你自己准备的安装包")
        import browser as BR
        try:
            for line in BR.describe_plan(BR.plan_install(files)) if files else []:
                print("  " + line)
        except Exception as e:
            print(f"  安装包读不出来：{e}")
        for f in missing:
            print(f"  找不到：{f}")
        return 0
    if not files:
        print("没有可用的常用应用安装包" + ("（设置里的文件都找不到了）" if missing else "，先用 amctl apps set 记下"))
        return 1
    adb, serials = _devices(a)
    if not serials:
        print("没有找到已连接的实例。先启动实例并连接 adb。")
        return 1
    res = A.ensure_apps(adb, serials, files, log=print)
    for line in A.summarize(res):
        print("  " + line)
    bad = [1 for r in res.values() if isinstance(r, Exception)] + [
        1 for r in res.values() if not isinstance(r, Exception) for _, e in r if e not in (None, "已装过")]
    return 0 if not bad else 1


def _webgl(argv):
    """第 10 版：WebGL1 兼容模式。"""
    import argparse
    import apps as A
    ap = argparse.ArgumentParser(prog="amctl webgl")
    ap.add_argument("action", choices=["on", "off", "status"])
    ap.add_argument("--serials")
    ap.add_argument("--adb")
    a = ap.parse_args(argv)
    adb, serials = _devices(a)
    if not serials:
        print("没有找到已连接的实例。先启动实例并连接 adb。")
        return 1
    if a.action == "status":
        for s in serials:
            print(f"  {s}  WebGL1 兼容模式：{'开' if A.webgl_state(adb, s) else '关'}")
        return 0
    from devices import save_config
    save_config(webgl_compat="1" if a.action == "on" else "0")    # 以后启动实例时也照这个来
    res = A.set_webgl(adb, serials, a.action == "on", log=print)
    print("已经打开的应用要关掉重开才生效（例如 QQ音乐：在最近任务里划掉再打开）。")
    return 0 if all(e is None for e in res.values()) else 1


CONFIG_KEYS = {"image": "启动实例用的安卓镜像", "arm_bridge": "ARM 转译方式：none、ndk 或 houdini",
               "mirror": "下载镜像用的镜像站域名", "wsl_distro": "用哪个 WSL 发行版", "wsl_user": "WSL 里用哪个用户",
               "scrcpy_dir": "scrcpy 的目录", "browser_verify": "打开浏览器后确认几秒（不设置时自动：12 秒，Houdini 18 秒）",
               "webgl_compat": "启动实例时打开 WebGL1 兼容模式：1（默认）或 0",
               "preset_apks": "常用应用的安装包，分号隔开（用 amctl apps set 设置更方便）"}


def _config(argv):
    from devices import config_path, load_config, save_config
    cfg = load_config()
    if not argv:
        print(f"设置文件：{config_path()}")
        for k in CONFIG_KEYS:
            print(f"  {k:<11} {cfg.get(k, '（没设置）')}    {CONFIG_KEYS[k]}")
        return 0
    key = argv[0]
    if key not in CONFIG_KEYS:
        print(f"不认识的设置 {key}，可以设：{', '.join(CONFIG_KEYS)}")
        return 2
    if len(argv) == 1:
        print(cfg.get(key, "（没设置）"))
        return 0
    value = argv[1]
    if key == "arm_bridge" and value not in ("none", "ndk", "houdini", "-"):
        print("arm_bridge 只能是 none、ndk 或 houdini")
        return 2
    if key == "webgl_compat" and value not in ("0", "1", "-"):
        print("webgl_compat 只能是 1 或 0")
        return 2
    if key == "browser_verify" and value != "-":
        try:
            if not 0 <= float(value) <= 120:
                raise ValueError
        except ValueError:
            print("browser_verify 要写 0 到 120 之间的秒数")
            return 2
    allowed = "._-/:@\\ " + (";" if key == "preset_apks" else "")
    if value != "-" and not all(c.isalnum() or c in allowed for c in value):
        print("值里有不允许的字符")
        return 2
    if value == "-":
        cfg.pop(key, None)
        import json
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print(f"已删掉 {key}")
    else:
        save_config(**{key: value})
        print(f"已设置 {key} = {value}")
    if key == "webgl_compat":
        print("提示：下次点“启动实例”时生效；想马上改运行中的实例，用 amctl webgl on 或 amctl webgl off。")
    if key in ("image", "arm_bridge"):
        print("提示：已有的实例不会自动换镜像。在 Ubuntu 里运行 bash stop_instances.sh --rm 删掉旧容器"
              "（安卓里的数据在数据卷里，不会丢），再在管理界面点“启动实例”。")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "setup":
        return _setup(rest)
    if cmd == "status":
        return _status(rest)
    if cmd == "sync":
        import sync_app
        return sync_app.main(rest) or 0
    if cmd == "run":
        import run_script
        if rest and not rest[0].startswith("-"):
            rest = [resolve_script(rest[0])] + rest[1:]
        return run_script.main(rest)
    if cmd == "browser":
        return _browser(rest)
    if cmd == "apps":
        return _apps(rest)
    if cmd == "webgl":
        return _webgl(rest)
    if cmd == "diag":
        import diag
        return diag.main(rest)
    if cmd == "config":
        return _config(rest)
    if cmd in ("version", "--version"):
        from version import VERSION
        print(f"AndroidMulti {VERSION}")
        return 0
    if cmd == "bench":
        import sync_bench
        return sync_bench.main(rest) or 0
    if cmd == "scrcpy-dir" and rest:
        import envsetup as E
        E.EnvSetup().set_scrcpy_dir(rest[0])
        print("已记住：", rest[0])
        return 0
    print(f"不认识的命令 {cmd}\n" + __doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
