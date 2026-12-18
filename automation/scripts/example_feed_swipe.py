"""示例 2：打开一个应用，像真人一样上滑浏览若干次，每次停留时间随机。

参数（--param 或管理界面里的"脚本参数"）：
  package  应用包名，默认 com.android.settings（换成你要刷的应用，例如浏览器或短视频）
  times    滑几次，默认 10
  min_wait / max_wait  每次停留的秒数范围，默认 2 到 5
各台的停留时间不同，避免所有实例动作完全一样。
"""
import random


def run(d, ctx):
    pkg = ctx.params.get("package", "com.android.settings")
    times = int(ctx.params.get("times", 10))
    lo = float(ctx.params.get("min_wait", 2))
    hi = float(ctx.params.get("max_wait", 5))
    rnd = random.Random(f"{ctx.serial}-{ctx.round}")
    d.app_start(pkg)
    ctx.sleep(3)
    for i in range(times):
        ctx.check()
        d.swipe_ext("up", scale=rnd.uniform(0.6, 0.85))
        wait = rnd.uniform(lo, hi)
        ctx.log(f"第 {i + 1}/{times} 次上滑，停留 {wait:.1f} 秒")
        ctx.sleep(wait)
    d.press("home")
