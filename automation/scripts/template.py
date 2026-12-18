"""脚本模板：复制这个文件改名，在 run 里写你的步骤。

常用的 uiautomator2 写法（d 是设备）：
  d.app_start("包名")              打开应用          d.app_stop("包名")   关闭应用
  d(text="登录").click()           点有这段文字的控件
  d(resourceId="com.xx:id/btn").click(timeout=10)   按控件 id 点击，最多等 10 秒
  d(text="搜索").exists            控件是否存在
  d.click(0.5, 0.8)                按屏幕比例点击（横 50%，竖 80%）
  d.swipe_ext("up", scale=0.8)     上滑
  d.send_keys("要输入的文字")       在当前输入框输入
  d.press("back") / d.press("home")
  d.screenshot("文件名.png")        截图
查看控件的文字和 id：pip install uiautodev 后运行 uiautodev，在浏览器里点选控件。

ctx 的用法见 automation/runner.py 开头的说明。等待请用 ctx.sleep，点"停止"才能马上停下。
"""


def run(d, ctx):
    ctx.log("开始，第", ctx.index + 1, "台，共", ctx.total, "台")
    # 在这里写步骤
    ctx.sleep(1)
