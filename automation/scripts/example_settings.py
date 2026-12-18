"""示例 1：打开"设置"，往下翻找到"关于手机"一类的条目点开，再回到桌面。可以用来确认自动化环境是否正常。

参数：
  max_swipes  最多往下翻几次，默认 8（第 4 版只翻 1 次，设置从顶部开始时找不到，第 5 版改成一直翻到找到为止）
"""

ABOUT_TEXTS = ("About emulated device", "About phone", "关于模拟设备", "关于手机")


def find_about(d):
    for text in ABOUT_TEXTS:
        if d(text=text).exists:
            return text
    return None


def run(d, ctx):
    ctx.log("屏幕大小", d.window_size())
    d.app_start("com.android.settings")
    ctx.sleep(2)
    info = d.info
    ctx.log("当前应用", info.get("currentPackageName"))
    max_swipes = int(ctx.params.get("max_swipes", 8))
    text = find_about(d)
    swipes = 0
    while text is None and swipes < max_swipes:
        d.swipe_ext("up", scale=0.8)
        swipes += 1
        ctx.sleep(1)
        text = find_about(d)
    if text:
        d(text=text).click()
        ctx.log(f"翻了 {swipes} 次，点开了", text)
        ctx.sleep(1.5)
    else:
        ctx.log(f"翻了 {swipes} 次还没找到“关于”条目（不算失败）")
    d.press("home")
    ctx.log("回到桌面")
