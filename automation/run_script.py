"""命令行：在多台实例上同时跑一个自动化脚本。

用法（在 Windows 命令行里，项目根目录下）：
  python automation\\run_script.py automation\\scripts\\example_settings.py
  python automation\\run_script.py 脚本.py --serials 127.0.0.1:5556,127.0.0.1:5557 --parallel 2 --repeat 3
  python automation\\run_script.py 脚本.py --param keyword=天气 --param times=5

不写 --serials 时用 adb devices 里所有设备（会去掉重复的 emulator-*）。
按 Ctrl+C 停止所有设备上的脚本。
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sync"))

from runner import ScriptRunner, DONE, NEEDS_USER  # noqa: E402
from devices import Adb, default_scrcpy_dir, pick_default_serials, find_scrcpy  # noqa: E402


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="多实例批量跑自动化脚本（uiautomator2）")
    ap.add_argument("script", help="脚本文件，里面写 run(d, ctx) 函数")
    ap.add_argument("--serials", help="逗号分隔的设备，默认 adb devices 里的全部")
    ap.add_argument("--adb", help="adb 路径，默认用 SCRCPY_DIR 里的 adb，再找不到就用 PATH 里的")
    ap.add_argument("--parallel", type=int, default=0, help="最多同时跑几台，默认全部同时")
    ap.add_argument("--repeat", type=int, default=1, help="每台跑几轮，默认 1")
    ap.add_argument("--minutes", type=float, default=0,
                    help="按时间跑：一直重复到这么多分钟（稳定性测试用，例如 60），设了就不看 --repeat。"
                         "默认到点后跑完当前这一轮再停，所以实际用时会多一轮左右")
    ap.add_argument("--hard-stop", action="store_true",
                    help="第 6 版：和 --minutes 一起用，到点立即停（脚本下一次等待或检查时停下，当前这一步会做完），算完成")
    ap.add_argument("--param", action="append", default=[], help="传给脚本的参数，格式 名字=值，可写多个")
    ap.add_argument("--include-emulators", action="store_true", help="也使用 emulator-* 设备")
    return ap.parse_args(argv)


def resolve_adb(path=None):
    if path:
        return path
    return find_scrcpy(default_scrcpy_dir())[0]


def main(argv=None, connect=None):
    args = parse_args(argv)
    adb_path = resolve_adb(args.adb)
    # 让 uiautomator2 用同一个 adb，避免两个不同版本的 adb 服务互相顶掉
    os.environ.setdefault("ADBUTILS_ADB_PATH", adb_path)
    if args.serials:
        serials = args.serials.split(",")
    else:
        serials = pick_default_serials(Adb(adb_path).devices(), args.include_emulators)
    if not serials:
        raise SystemExit("没有找到设备。先运行 windows\\connect_adb.bat。")
    params = dict(p.split("=", 1) for p in args.param if "=" in p)
    t0 = time.monotonic()

    def on_log(serial, text):
        print(f"{time.strftime('%H:%M:%S')} [{serial}] {text}", flush=True)

    r = ScriptRunner(args.script, serials, parallel=args.parallel, repeat=args.repeat,
                     params=params, connect=connect, on_log=on_log, minutes=args.minutes,
                     hard_stop=args.hard_stop).start()
    print(f"在 {len(serials)} 台上运行 {os.path.basename(args.script)}，按 Ctrl+C 停止", flush=True)
    try:
        while not r.wait(0.5):
            pass
    except KeyboardInterrupt:
        print("正在停止……", flush=True)
        r.stop()
        r.wait(15)
    used = time.monotonic() - t0
    plan = f"（计划 {args.minutes * 60:.0f} 秒）" if args.minutes > 0 else ""
    print(f"\n结束，用时 {used:.0f} 秒{plan}：")
    for s, run in r.runs.items():
        extra = f"  {run.error}" if run.error else ""
        print(f"  {s}: {run.status}，完成 {run.rounds_done} 轮{extra}")
    st = [x.status for x in r.runs.values()]
    if all(x == DONE for x in st):
        return 0
    return 2 if all(x in (DONE, NEEDS_USER) for x in st) else 1   # 2 = 有设备等你手动处理


if __name__ == "__main__":
    sys.exit(main())
