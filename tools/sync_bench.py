"""第 6 版：一控多偏差测量工具（不开窗口，按固定的手势自动跑，按界面元素量偏差）。

第 5 版报告用“对比截图”估偏差，有两个问题：各台起点本来就不一样（避开顶部的基准就差 0、5、24 像素），
而且截图比较受动画影响。这里改成：
  1. 手势前后各取一次每台的界面结构（uiautomator dump），找出前后都在、文字唯一的元素，
     算出每台“这次手势让列表移动了多少像素”。起点不同不影响结果；
  2. 偏差 = 各台移动距离的最大差值；
  3. 每种组合（注入方式、缓冲时间、拖动起步对齐开或关、预览开或关）各跑几遍，打印表格并存成 CSV；
  4. 用 msync 时可以加 --trace，取回设备上的注入记录，看实际注入时刻比计划晚多少。

用法（Windows，先打开所有实例，进入同一个有长列表的页面，比如设置里的“应用”列表）：
    amctl bench                                   （安装版）
    python tools\\sync_bench.py --scrcpy-dir C:\\tools\\scrcpy-win64-v5.1
    python tools\\sync_bench.py --buffers 0,50,100,150 --takeover 150,0 --gestures wheel1,wheel3,drag --repeats 3
    python tools\\sync_bench.py --backends msync,scrcpy --preview none,video --trace
注意：
  - 每次手势都会让列表往下滚，列表要足够长：每种组合 3 种手势各 3 遍，大约要滚 2500 像素。
    设置里“应用 > 全部应用”默认只能滚 900 多像素，不够用；在它右上角菜单里打开“显示系统应用”
    （Show system）就够长了（重启设置后要重新打开）。测之前把列表滚回顶部。
  - 第 7 版：某一遍各台都没动（多半是滚到底了）会标成“无效”，不算进偏差；连续两遍无效就停下并提示，
    不会再把没动记成 0。有的台动了、有的台几乎没动时标成“可疑”。
  - uiautomator dump 和正在运行的自动化脚本（uiautomator2）会抢同一个服务，测量时先停掉脚本。
"""
import argparse
import csv
import heapq
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "sync"))

import scrcpy_proto as P  # noqa: E402
import gestures as G  # noqa: E402
import sync_app  # noqa: E402
from devices import log, parse_trace, trace_remote_path, trace_summary  # noqa: E402

GESTURES = ("wheel1", "wheel3", "drag", "fling")


class RealClock:
    """不开窗口时的 after(ms, fn)：在调用 run() 的线程里按真实时间执行。"""

    def __init__(self):
        self._q = []
        self._n = 0

    def after(self, ms, fn):
        self._n += 1
        heapq.heappush(self._q, (time.perf_counter() + max(0, ms) / 1000.0, self._n, fn))

    def run(self, timeout=30.0):
        end = time.perf_counter() + timeout
        while self._q and time.perf_counter() < end:
            due, _, fn = self._q[0]
            wait = due - time.perf_counter()
            if wait > 0.002:
                time.sleep(wait - 0.0015)
                continue
            while time.perf_counter() < due:
                pass
            heapq.heappop(self._q)
            fn()


def run_gesture(kind, touch, takeover_ms, size):
    """用和一控多窗口相同的组件（TouchShaper、WheelDragger、SteadyRelease）做一次手势。"""
    c = RealClock()
    sh = G.TouchShaper(c.after, touch, size=lambda: size, hold_ms=takeover_ms)
    extra = G.WHEEL_TAKEOVER_EXTRA if sh.enabled else 0.0
    if kind in ("wheel1", "wheel3"):
        w = G.WheelDragger(c.after, sh.touch, takeover_extra=extra)
        n = 1 if kind == "wheel1" else 3
        for k in range(n):
            c.after(k * 300, lambda: w.notch(0.5, 0.6, -1))
    elif kind in ("drag", "fling"):
        rel = G.SteadyRelease(c.after, sh.touch)
        sh.touch(P.ACTION_DOWN, 0.5, 0.75)
        steps = 25 if kind == "drag" else 10
        for i in range(1, steps + 1):
            c.after(i * 16, lambda i=i: sh.touch(P.ACTION_MOVE, 0.5, 0.75 - 0.3 * i / steps))
        if kind == "drag":
            c.after((steps + 1) * 16 + 300, lambda: rel.start(0.5, 0.45))   # 停住再停稳松手
        else:
            c.after((steps + 1) * 16, lambda: sh.touch(P.ACTION_UP, 0.5, 0.45))  # 甩动松手，有惯性
    else:
        raise ValueError(kind)
    c.run()


# ---- 界面结构 ----
BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def parse_nodes(xml_text):
    """返回 {元素标识: 纵向中心}，只要文字或描述不为空、在这次结构里唯一的元素。"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}
    seen = {}
    for n in root.iter("node"):
        text = n.get("text") or ""
        desc = n.get("content-desc") or ""
        if not (text or desc):
            continue
        m = BOUNDS.match(n.get("bounds") or "")
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        key = (text, desc, n.get("resource-id") or "", n.get("class") or "", x1, x2)
        seen.setdefault(key, []).append((y1 + y2) / 2)
    return {k: v[0] for k, v in seen.items() if len(v) == 1}


class ListEnd(Exception):
    """连续几遍各台都没动：列表到底了。"""


def judge(moved, still_px=5.0, share=0.2):
    """第 7 版（报告 6.2）：判断这一遍能不能用来算偏差。返回 (能用, 说明)。
    - 各台都几乎没动：不能用（多半是列表到底了，记成 0 会是假 0）
    - 有的台动了很多、有的几乎没动：能用但可疑（可能其中一台先到底了），表格里会标出来"""
    vals = [abs(v) for v in moved.values() if v is not None]
    if not vals:
        return True, ""
    top = max(vals)
    if top < still_px:
        return False, "各台都没动，可能已经滚到底"
    if min(vals) < max(still_px, top * share):
        return True, "有一台几乎没动，可能那台先到底了"
    return True, ""


def displacement(before, after):
    """前后都在的元素，纵向移动的中位数（像素，往上滚为正）。没有可比的元素时返回 None。"""
    common = [before[k] - after[k] for k in before if k in after]
    if not common:
        return None
    moved = [d for d in common if abs(d) >= 1]
    if len(moved) >= 3:
        return statistics.median(moved)
    return statistics.median(common)


class Dumper:
    """取界面结构：先用系统的 uiautomator dump，不行再试 uiautomator2。"""

    def __init__(self, adb):
        self.adb = adb
        self.u2 = {}

    def dump(self, serial):
        path = "/data/local/tmp/sync-bench.xml"
        try:
            out = self.adb.run("shell", f"uiautomator dump {path} >/dev/null 2>&1 && cat {path}",
                               serial=serial, timeout=20, check=False)
            if "<hierarchy" in out:
                return out[out.index("<?xml") if "<?xml" in out else out.index("<hierarchy"):]
        except subprocess.TimeoutExpired:
            pass
        try:
            import uiautomator2 as u2
            dev = self.u2.get(serial) or u2.connect(serial)
            self.u2[serial] = dev
            return dev.dump_hierarchy()
        except Exception as e:
            log(f"[{serial}] 取界面结构失败：{e}")
            return ""


def summarize_trace(adb, serials):
    out = {}
    tmp = tempfile.mkdtemp()
    for s in serials:
        local = os.path.join(tmp, s.replace(":", "_") + ".txt")
        try:
            adb.run("pull", trace_remote_path(s), local, serial=s, timeout=20)
            with open(local, encoding="utf-8", errors="replace") as f:
                out[s] = trace_summary(parse_trace(f.read()))
        except Exception as e:
            out[s] = {"count": 0, "error": str(e)}
    return out


def parse_list(v, conv=str):
    return [conv(x) for x in v.split(",") if x.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(description="一控多偏差测量（第 6 版）")
    ap.add_argument("--scrcpy-dir", default=sync_app.default_scrcpy_dir())
    ap.add_argument("--adb")
    ap.add_argument("--server")
    ap.add_argument("--version")
    ap.add_argument("--serials", help="逗号分隔；默认用所有已连接的实例")
    ap.add_argument("--backends", default="msync", help="逗号分隔：msync,scrcpy（默认 msync）")
    ap.add_argument("--buffers", default="0,50,100,150", help="msync 缓冲时间（毫秒），逗号分隔")
    ap.add_argument("--takeover", default=f"{G.TAKEOVER_HOLD_MS},0",
                    help="拖动起步对齐停顿（毫秒），0 = 关闭（第 5 版的做法）。逗号分隔")
    ap.add_argument("--preview", default="none", help="none,video：测的同时打开主控实例的视频预览（加重负担）")
    ap.add_argument("--gestures", default="wheel1,wheel3,drag", help="wheel1,wheel3,drag,fling")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--settle", type=float, default=2.0, help="手势结束后等多久再取界面（秒）")
    ap.add_argument("--trace", action="store_true", help="msync 记录每个事件的实际注入时刻并汇总")
    ap.add_argument("--out", default=None, help="明细表格保存位置，默认当前目录下的 sync_bench.csv")
    args = ap.parse_args(argv)

    rows = []
    gestures = parse_list(args.gestures)
    for g in gestures:
        if g not in GESTURES:
            raise SystemExit(f"不认识的手势 {g}，可选：{', '.join(GESTURES)}")
    combos = []
    for backend in parse_list(args.backends):
        for buf in (parse_list(args.buffers, int) if backend == "msync" else [0]):
            for tk in parse_list(args.takeover, int):
                for pvmode in parse_list(args.preview):
                    combos.append((backend, buf, tk, pvmode))
    log(f"共 {len(combos)} 种组合 x {len(gestures)} 种手势 x {args.repeats} 遍")

    invalid_total = 0
    stopped_early = False
    for backend, buf, tk, pvmode in combos:
        if stopped_early:
            break
        sargs = ["--scrcpy-dir", args.scrcpy_dir, "--backend", backend, "--buffer-ms", str(buf),
                 "--preview", pvmode]
        for k in ("adb", "server", "version", "serials"):
            if getattr(args, k):
                sargs += [f"--{k}", getattr(args, k)]
        if args.trace and backend == "msync":
            sargs.append("--trace")
        sa = sync_app.parse_args(sargs)
        b, preview, size, monitor, _pf, _main = sync_app.build(sa)
        adb = monitor.adb
        dumper = Dumper(adb)
        serials = [s.serial for s in b.slots]
        label = f"{backend}" + (f" 缓冲{buf}ms" if backend == "msync" else "") + \
                f" 起步对齐{'关' if tk == 0 else str(tk) + 'ms'} 预览{'开' if pvmode != 'none' else '关'}"
        try:
            time.sleep(1.0)
            invalid_run = 0
            for g in gestures:
                for r in range(args.repeats):
                    before = {s: parse_nodes(dumper.dump(s)) for s in serials}
                    run_gesture(g, b.touch, tk, size)
                    time.sleep(args.settle)
                    after = {s: parse_nodes(dumper.dump(s)) for s in serials}
                    moved = {s: displacement(before[s], after[s]) for s in serials}
                    vals = [v for v in moved.values() if v is not None]
                    spread = (max(vals) - min(vals)) if len(vals) == len(serials) else None
                    valid, note = judge(moved)
                    if not valid:
                        spread = None            # 第 7 版（报告 6.2）：没动的这一遍不算偏差，不再记成 0
                        invalid_run += 1
                        invalid_total += 1
                    else:
                        invalid_run = 0
                    row = {"组合": label, "手势": g, "第几遍": r + 1,
                           "偏差px": "" if spread is None else round(spread, 1),
                           "有效": "是" if valid and not note else ("否：" + note if not valid else "可疑：" + note)}
                    row.update({f"{s} 移动px": "" if moved[s] is None else round(moved[s], 1) for s in serials})
                    rows.append(row)
                    if not valid:
                        shown = f"无效（{note}）"
                    elif spread is None:
                        shown = "无法比较（有实例取不到界面或没有共同元素）"
                    else:
                        shown = f"{row['偏差px']} px" + (f"（可疑：{note}）" if note else "")
                    log(f"{label} | {g} 第 {r + 1} 遍 | 偏差 {shown} | "
                        + ", ".join(f"{s}:{row[f'{s} 移动px']}" for s in serials))
                    if invalid_run >= 2:
                        raise ListEnd()
        except ListEnd:
            stopped_early = True
            log("连续两遍各台都没动：列表多半已经滚到底了，后面的测试都没有意义，先停下。"
                "请在各台把列表滚回顶部，或换一个更长的列表（见 README），再重新测。")
        finally:
            monitor.stop()
            if preview is not None:
                preview.stop()
            b.close()
        if args.trace and backend == "msync":
            time.sleep(1.0)
            for s, st in summarize_trace(adb, serials).items():
                if st.get("count"):
                    log(f"  注入记录 {s}：{st['count']} 条，实际比计划晚 平均 {st['late_avg']:.1f} ms、"
                        f"最多 {st['late_max']} ms，单次注入最长 {st['cost_max']} ms，"
                        f"事件间隔和电脑上最多差 {st['gap_max']} ms")
                else:
                    log(f"  注入记录 {s}：没有取到（{st.get('error', '空')}）")

    if rows:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        out = args.out
        if not out:
            try:
                out = os.path.join(os.getcwd(), "sync_bench.csv")
            except OSError:
                out = "sync_bench.csv"
        try:
            f = open(out, "w", newline="", encoding="utf-8-sig")
        except OSError:  # 例如在 Program Files 里运行：改存到“文档”
            out = os.path.join(os.path.expanduser("~"), "Documents", os.path.basename(out))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            f = open(out, "w", newline="", encoding="utf-8-sig")
        with f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
        print("\n汇总（每种组合、每种手势的最大偏差，像素）：")
        groups = {}
        for r in rows:
            if r["偏差px"] != "":
                groups.setdefault((r["组合"], r["手势"]), []).append(r["偏差px"])
        for (label, g), v in groups.items():
            print(f"  {label:<36} {g:<7} 最大 {max(v):>5}  平均 {sum(v) / len(v):>5.1f}  ({len(v)} 遍)")
        print(f"\n明细已存到 {out}")
    if invalid_total:
        print(f"\n有 {invalid_total} 遍各台都没动（多半是列表到底了），这些遍不算进上面的偏差。")
    if stopped_early:
        print("测试提前停止了：列表到底。滚回顶部或换更长的列表后重测，结果才有意义。")
        return 3


if __name__ == "__main__":
    sys.exit(main())
