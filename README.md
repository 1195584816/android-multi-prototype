# 安卓多开 + 一控多 小原型

目标：在 Windows（16 GB 内存）上开 3 个安卓实例，用一个鼠标同时控制它们，验证是否流畅。

源码仓库（不公开）：https://github.com/1195584816/android-multi-prototype 。仓库里不放安装包和压缩包（超过 GitHub 单个文件 100 MB 的限制，用 `packaging/build_installer.sh` 重新生成），也不放内置浏览器的签名文件 `browser/signing.keystore`（压缩包里有，请单独保存好；丢了以后，新版内置浏览器要先卸载旧的才能装上）。

## 第 8 版改了什么

这一版先和 Gemini 讨论了项目的规划、技术栈、界面和 Windows 上的易用性，纪要在 `docs/第8版-与Gemini讨论纪要.md`，里面写了它的建议、我采纳了哪些、为什么。再结合第 7 版的测试报告做了这一轮优化。以前各版的改动见 `CHANGELOG.md`。

**按第 7 版报告修的**
- **6.1 装好的内置浏览器检测不到（重点）**：redroid 镜像把自带的 WebView 测试工具（`org.chromium.webview_shell`）设成了默认浏览器，第 7 版用的不带包名的查询只返回默认浏览器。现在对每个认识的浏览器和你自己装的每个应用逐个按包名检查，再补一次不带包名的查询。自动选择的顺序是：Chrome 等常用浏览器、不认识的其他浏览器、内置浏览器，最后才是镜像自带的测试工具。指定“内置浏览器”时直接按包名查，`example_browser.py` 不会再每次重装。
- **6.2 名字和按钮**：镜像自带的测试工具显示为“系统 WebView 测试工具（镜像自带）”。确认框的按钮固定写“是 / 否”。管理界面和一控多窗口还加载了 Qt 自带的中文翻译，文件对话框等标准按钮也显示中文。
- **6.3 示例脚本的日志**：“完成”只记一次；遇到认不出加载进度的浏览器时，日志里写明“固定等了 8 秒”，不再把 8 秒当成加载用时。

**采纳 Gemini 建议做的**
- **脚本失败现场留档**：某台出错或停在“需要你操作”时，自动保存那台的截图、界面结构、最近 300 行系统日志和出错信息，放在 `%LOCALAPPDATA%\AndroidMulti\runs\时间-脚本名\设备\`，每次运行一个文件夹。日志里会写保存位置，“脚本”页新增“打开现场留档”按钮。
- **看护记录崩溃前的指标**（为了查第 5 版报告里跑 15 分钟后图形服务崩溃的原因）：`watchdog.sh` 每 30 秒左右记一行指标到 `~/redroid-crash-logs/metrics-实例名.csv`，内容包括宿主机可用内存、实例内存用量、surfaceflinger 打开的文件数和内存、图形内存分配服务的进程号和文件数。出事保存日志时，把出事前 60 条指标、`dumpsys SurfaceFlinger`、`dumpsys meminfo` 一起存下，并写一份 `metrics-summary.txt`，判断更像“内存不够”还是“图形服务自己泄漏”。
- **一键导出诊断包**：“环境”页新增“导出诊断包”，命令行是 `amctl diag`。它把环境检查结果、设置、每台设备的信息（安卓版本、CPU 架构、触摸重采样、装了哪些浏览器）、WSL 里最近 3 次看护日志和指标、最近 3 次脚本失败留档打成一个 zip，默认放在桌面。导出前会把 Windows 用户名和用户目录换成 `<user>`。以后测试出问题时，发这一个文件就行。
- 版本号统一放在 `sync/version.py`，窗口标题和 `amctl version` 都会显示。

**还没做的 Gemini 建议**（原因见纪要）：首次设置向导、托盘、实例布局预设、资源看板、单台暂停的三种状态，留到中期再做；输入限流不需要；msync 降级已经能手动选。

## 浏览器

**为什么不能直接内置 Google Chrome**

我查了三件事：
1. **能不能在实例里运行**：Chrome 有 x86_64 版本，和我们的实例架构一致。它不依赖谷歌服务也能正常浏览网页，只是登录谷歌账号、同步书签这类功能用不了。Android 10 以上的 Chrome 分成两个安装包：先要装同版本的 **Trichrome Library**（共享库），再装 Chrome 本身，少了前一个会装不上。手机上的 Chrome 是 ARM 版本，直接拿来装在 x86_64 实例上会报架构不对（除非用带 ARM 转译的镜像）。这些我在云端没法实际运行验证。
2. **能不能随安装包分发**：不能。Google 服务条款里关于软件的条款写明不允许复制、修改、分发它的软件（原文是 “You may not copy, modify, distribute, sell, or lease any part of our services or software”）。Chrome 的附加条款也没有给出转发的许可。所以安装包里不带 Chrome，也不在程序里写任何下载地址，安装包从哪里来由你决定。
3. **替代办法**：
   - **内置浏览器（默认）**：我们自己的程序，基于系统 WebView（Chromium 内核），没有版权问题，装好就能用。它很简单：地址栏、前进后退、刷新，没有标签页、书签和下载。网页用的是系统 WebView 的版本，比最新的 Chrome 旧一些，个别新网站可能显示不全。
   - **你自备的 Chrome**（x86_64 版本 + 同版本的 Trichrome Library），用“浏览器”页的“装浏览器安装包……”一起选上，程序会先装库再装 Chrome。也支持 .apks、.xapk 这类打包文件和装着分包的文件夹。
   - **开源的 Chromium 系浏览器**：例如 Cromite（GitHub 上的 uazo/cromite 项目，GPL 许可，有 x64 版本），许可允许分发，界面和 Chrome 几乎一样。我没法从云端下载它来打包，你可以自己下载 x64 版本的 apk，用同样的方式安装。

**怎么用**
- **管理界面“浏览器”页**：先在左边勾选实例，点“装内置浏览器”（几秒钟）或“装浏览器安装包……”。然后在“网址”里填网址，选用哪个浏览器（默认“自动”：有 Chrome 用 Chrome，没有就用别的），点“在所选实例里打开”，所有勾选的实例会在同一时刻打开。“检查各台浏览器”会列出每台装了哪些浏览器和系统 WebView 的版本；WebView 一栏显示“读不到”时，内置浏览器显示不了网页。redroid 镜像自带一个“系统 WebView 测试工具”，它也能打开网页，但只是测试用的，装了内置浏览器后“自动”不会再用它。
- **一控多窗口**：右侧的网址框填好后点“多台一起打开网址”，然后就可以用鼠标同时操作几台里的网页。
- **脚本**：“脚本”页示例选“浏览器：几台一起打开同一网址，再一起翻页”，或命令行 `amctl run automation\scripts\example_browser.py --param url=example.com`。参数 `browser=chrome` 指定用 Chrome，`install=1`（默认）在没有浏览器的台上自动装内置浏览器。
- **命令行**：`amctl browser list`、`amctl browser install`（不写文件就装内置浏览器；写文件就装你的安装包，例如 `amctl browser install D:\apk\TrichromeLibrary.apk D:\apk\Chrome.apk`）、`amctl browser open example.com --browser chrome`。

**要你自己做的**
- Chrome 第一次打开会显示“接受并继续”（接受它的条款）以及要不要登录、同步。这些程序都不替你点，脚本遇到时那台显示“需要你操作”。最省事的做法：打开一控多窗口，在一台上点一次，几台一起完成。
- 网页上的登录、验证码、Cookie 同意也一样由你来。

**一控多操作网页时要注意**
- 几台的屏幕分辨率相同，同一个网页排版一样，所以点击位置能对上。但网页加载有快有慢，最好等几台都加载完再操作；网页里的广告、推荐内容每台可能不一样，点之前看一眼预览。
- 滚动网页和滚动列表一样会经过起步对齐，几台停的位置一致；网页自己的动画（例如轮播图）各台不同步是正常的。

## 安装版（推荐）

**装之前你自己要做的两件事**
1. **打开 BIOS 里的虚拟化**（Intel VT-x 或 AMD SVM）。这一步程序做不了，只能你自己进 BIOS 打开。任务管理器“性能 > CPU”里显示“虚拟化：已启用”就可以。
2. 用**有管理员权限**的账号安装。电脑还没装 WSL 的话，安装程序会自动装，装完**要重启一次**。

**已经装了旧版**：直接运行新的安装包，装到原来的目录（第 7 版默认是 `C:\Program Files\AndroidMulti`）就行，设置、WSL 和实例里的数据都不受影响。装完打开“环境”页点“重新检查”，如果内核一行显示“待处理”，见上面 6.6。

**安装步骤**
1. 双击 `AndroidMulti-Setup-v0.8.0.exe`，Windows 问是否允许更改时选“是”。可能会先出现“Windows 已保护你的电脑”，因为这个安装包没有数字签名，点“更多信息 > 仍要运行”。
2. 按提示下一步。“没有 WSL 时自动安装 WSL”默认勾着。
3. 装完：
   - 这次装了 WSL 的，完成页会让你重启。重启后程序会自己打开，并进入“环境”页。
   - 已经有 WSL 的，勾着“现在打开”点完成，程序打开后也会进入“环境”页。
4. 在“环境”页点“一键设置”。它会按顺序做这些事，每一步都会在表格里显示结果：
   - 没有 Linux 发行版时安装 Ubuntu 24.04（从微软下载）。程序用 root 身份操作它，不用你设用户名和密码。已经有 Ubuntu 的就直接用。
   - 换内核：把自带的内核复制到 `C:\wsl-kernel`，改好用户目录下的 `.wslconfig`（改之前会备份旧的），然后重启 WSL 并确认新内核已经在用。会先问你一次。
   - 在 Ubuntu 里装 Docker，并打开 systemd 让 Docker 随 WSL 自动启动。
   - 准备安卓镜像：从 Docker Hub 下载约 800 MB。下载慢的话可以在设置文件里填镜像站（见下面）。
   - scrcpy：从 scrcpy 的 GitHub 发布页下载 Windows 版，核对官方给的校验值后解压到 `%LOCALAPPDATA%\AndroidMulti`。下载不了也没关系，点“选 scrcpy 目录”指向你自己解压好的文件夹；没有 scrcpy 时一控多和缩略图照常能用（用自带的 adb 和截图预览），只是双击缩略图打不开单独的投屏窗口。
   - 启动 3 个实例。
5. 全部显示“好了”之后，回到“实例”“画面”“一控多”“脚本”各页，用法和以前一样。以后直接双击桌面上的图标就行。

**文档里的 Ubuntu 命令**（`start_instances.sh`、`stop_instances.sh`、`watchdog.sh` 等）：安装版的脚本在安装目录的 `app\wsl` 里，在 Ubuntu 里先 `cd "/mnt/c/Program Files/AndroidMulti/app/wsl"` 再运行。

**设置文件**：`%APPDATA%\AndroidMulti\config.json`，可以填 `"wsl_distro": "Ubuntu"`（装了多个发行版时指定用哪个）、`"wsl_user"`、`"scrcpy_dir"`、`"mirror": "镜像站域名"`（下载安卓镜像慢时用）。

**卸载**：开始菜单里的“卸载”。WSL、Ubuntu、Docker 和里面的安卓实例不会删；想换回微软默认内核时，删掉 `.wslconfig` 里 `kernel=` 那一行再 `wsl --shutdown`。

**命令行**（在安装目录里，或把安装目录加到 PATH）：

```bat
amctl status                        :: 只检查，不改动
amctl setup --yes                   :: 一键设置，不逐项询问；返回 3 表示要先重启
amctl bench --trace                 :: 测一控多偏差，明细存成 sync_bench.csv
amctl run automation\scripts\example_settings.py --minutes 5 --hard-stop   :: 也可以写 app\automation\...
```

**自己重新打包**（一般不需要）：在 Linux 上装好 mingw-w64、nsis、python3.12，准备 Windows 版 Python 3.12（NuGet 上的 python 包）和 win_amd64 的依赖（`pip download --platform win_amd64 --python-version 3.12 --only-binary=:all: -r requirements.txt`），再运行 `bash packaging/build_installer.sh --python ... --wheels ... --kernel ...`。加 `--scrcpy 解压目录或zip` 可以把 scrcpy 直接打进安装包，加 `--image redroid.tar` 可以把安卓镜像打进去（约 800 MB，免下载）。

## 手动方式（开发和排查用）

下面第 1 到第 7 步是以前的手动做法，安装版已经替你做了第 1 到第 3 步。改代码或排查问题时还可以照着做。手动方式需要 Python 3.11 或更新版本和 `pip install -r requirements.txt`。

```
android-multi-prototype/
├── wsl/                    在 WSL2 的 Ubuntu 里运行
│   ├── build_wsl_kernel.sh   编译带 binder 的 WSL 内核（Redroid 必需）
│   ├── check_kernel.sh       检查内核是否满足要求
│   ├── setup_docker.sh       安装 Docker
│   ├── start_instances.sh    启动 N 个 Redroid 实例（默认 3 个）
│   ├── stop_instances.sh     停止实例
│   ├── watchdog.sh           看护实例：崩溃时保存日志并自动重启；第 8 版记录崩溃前指标
│   └── check_netstats.sh     查看实例里网络统计相关的报错（排查待机崩溃）
├── windows/                在 Windows 上运行
│   ├── wslconfig.example     WSL 内存、CPU、内核设置
│   ├── install_kernel.bat    关闭 WSL 并换上新编译的内核
│   ├── start_watchdog.bat    在最小化窗口里启动看护脚本
│   ├── connect_adb.bat       adb 连接所有实例
│   ├── start_scrcpy.bat      每个实例开一个低码率投屏窗口
│   └── start_manager.bat     打开管理界面
├── server/                 第 5 版的注入服务 msync（Java，在实例里运行）
│   ├── msync-inject.jar      编好的文件，一控多会自动推送到实例里
│   ├── src/msync/            源代码（Core.java 是核心，可以在电脑上测试）
│   ├── test/msync/           电脑上的测试
│   └── build.sh              重新编译（一般不需要）
├── sync/                   一控多程序（Python）
│   ├── sync_app.py           主程序：窗口 + 鼠标广播（第 6 版改用 PySide6）
│   ├── devices.py            adb、msync 和 scrcpy 控制通道、广播
│   ├── msync_proto.py        msync 消息格式
│   ├── preview.py            主控实例的实时画面
│   ├── gestures.py           滚轮拖动、停稳松手、拖动起步对齐（第 6 版）
│   ├── browser.py            第 7 版：装浏览器、读安装包信息、多台同时打开网址
│   ├── version.py            第 8 版：版本号
│   └── scrcpy_proto.py       scrcpy 协议编码
├── manager/                管理界面（PySide6）
│   ├── manager_app.py        主窗口：实例列表、画面网格、一控多、脚本、浏览器、环境
│   ├── envsetup.py           第 6 版：环境检查和一键设置
│   ├── amctl.py              第 6 版：命令行入口（安装版里是 amctl.exe）
│   ├── diag.py               第 8 版：导出诊断包
│   └── instances.py          通过 WSL 调用 docker 和 wsl/ 里的脚本
├── automation/             自动化脚本层（uiautomator2）
│   ├── runner.py             每台一个线程运行脚本
│   ├── run_script.py         命令行入口
│   └── scripts/              示例脚本和模板（example_music.py 音乐测试，example_browser.py 浏览器）
├── browser/                第 7 版：内置浏览器（Java，基于系统 WebView）
│   ├── am-browser.apk        编好的安装包，“浏览器”页一键装到实例
│   ├── src/、res/            源代码
│   └── build.sh              重新编译（一般不需要）
├── tools/
│   └── sync_bench.py         第 6 版：自动测一控多偏差
├── packaging/              第 6 版：打包成安装程序
│   ├── build_installer.sh    在 Linux 上生成 AndroidMulti-Setup-*.exe
│   ├── installer.nsi         安装程序脚本（NSIS）
│   ├── launcher.c            AndroidMulti.exe 和 amctl.exe 的源代码
│   ├── make_icon.py          生成图标
│   └── THIRD_PARTY.txt       自带的第三方软件和许可证
├── docs/                   第 8 版：与 Gemini 讨论纪要
├── requirements.txt        所有 Python 依赖
├── CHANGELOG.md            以前各版的改动
└── tests/                  测试（在 Linux 上跑，不需要真设备）
```

## 工作原理

- **实例**：Redroid 是跑在 Docker 里的安卓，每个实例就是一个容器，没有完整的虚拟机，所以比模拟器省内存。
- **一控多**：程序给每个实例启动一个很小的注入服务 msync（第 5 版之前用的是 scrcpy 的控制通道）。你在窗口里点击或拖动时，坐标先换算成比例（0 到 1），再按每个实例的分辨率换算成像素，连同电脑上的发送时间一起发给所有实例。每条消息 20 字节左右，发给 3 个实例总共不到 1 毫秒。实例按发送时间的间隔把事件交给安卓，所以哪台忙、哪台闲，安卓看到的手指动作都一样。
- **画面**：窗口里显示第一个实例的实时画面（scrcpy 视频流 + PyAV 解码）。想同时看 3 个实例，就再用 `start_scrcpy.bat` 开投屏窗口，或看管理界面里的缩略图。
- **四层结构**：最底层是 Redroid 实例；往上是 adb 和 scrcpy 控制通道；再往上分两路，一控多（`sync/`）实时转发鼠标，自动化（`automation/`）用 uiautomator2 按脚本操作；最外层是管理界面（`manager/`），把这些串在一个窗口里。

## 准备

1. BIOS 里打开虚拟化（Intel VT-x 或 AMD-V）。任务管理器的“性能 > CPU”里显示“虚拟化：已启用”就可以。
2. 管理员 PowerShell 运行 `wsl --install -d Ubuntu`，重启后打开 Ubuntu，设好用户名和密码。
3. 下载 scrcpy 5.1 的 Windows 版（GitHub 上 Genymobile/scrcpy 的 Releases 页，文件 `scrcpy-win64-v5.1.zip`），解压到 `C:\tools\scrcpy-win64-v5.1`。里面已经带了 adb。
4. 安装 Python 3.11 或更新版本，再 `pip install -r requirements.txt`。第 6 版起一控多也用 PySide6，不再需要 Tk。
5. 把这个文件夹放到 `C:\android-multi-prototype`。在 Ubuntu 里它的路径是 `/mnt/c/android-multi-prototype`。

## 第 1 步：编译 WSL 内核（只做一次）

微软自带的 WSL 内核没有打开 binder，Redroid 跑不起来（我核对了最新的 6.18 版配置，确实没有）。所以要自己编一个：

```bash
# 在 Ubuntu 里
cd /mnt/c/android-multi-prototype/wsl
bash build_wsl_kernel.sh
```

脚本会自动用和你当前 WSL 同版本的内核源码，只在微软官方配置上做最少的改动：打开 binder 和 dma_heap，把 Docker 网络需要的网桥、防火墙选项编进内核，改用 zstd 压缩。编译后复制到 `C:\wsl-kernel\bzImage-redroid.new`（WSL 运行时内核文件被占用，不能直接覆盖）。

然后在 Windows 上：
1. 第一次需要把 `windows\wslconfig.example` 复制成 `C:\Users\你的用户名\.wslconfig`。
2. 运行 `windows\install_kernel.bat`：它会关闭 WSL，把旧内核改名成 `bzImage-redroid.old`，换上新内核。
3. 打开 Ubuntu 检查：

```bash
bash /mnt/c/android-multi-prototype/wsl/check_kernel.sh   # 两项都显示 [好] 才能继续
```

新内核启动不了（比如报 `RPC_S_SERVER_UNAVAILABLE`）时：`wsl --shutdown`，把 `bzImage-redroid.old` 改回 `bzImage-redroid`；或者在 `.wslconfig` 的 `kernel=` 那行前面加 `#`，先用回自带内核。

> 如果运行 .sh 时报 `$'\r': command not found`，说明文件被改成了 Windows 换行，运行一次 `sed -i 's/\r$//' *.sh` 即可。

## 第 2 步：启动 3 个实例

```bash
cd /mnt/c/android-multi-prototype/wsl
bash setup_docker.sh          # 第一次需要；装完按提示重开 Ubuntu
bash start_instances.sh 3     # 第一次要下载约 800 MB 的镜像，解压后占约 2.8 GB
bash watchdog.sh              # 建议另开一个 Ubuntu 窗口一直运行（或在 Windows 上双击 windows\start_watchdog.bat）
```

默认每个实例：720x1280、20 fps、最多 2 核、2 GB 内存（加交换最多 3 GB），adb 端口 5556、5557、5558。

Docker Hub 下载超时的话，可以用你能访问的镜像站：`MIRROR=镜像站域名 bash start_instances.sh 3`，脚本会从镜像站下载再改回原来的名字。

## 第 3 步：在 Windows 上连接和投屏

```bat
cd C:\android-multi-prototype\windows
set SCRCPY_DIR=C:\tools\scrcpy-win64-v5.1
connect_adb.bat
start_scrcpy.bat
```

`adb devices` 里应该看到 3 个 `127.0.0.1:555x  device`。

## 第 4 步：运行一控多

```bat
cd C:\android-multi-prototype
pip install -r requirements.txt
python sync\sync_app.py --scrcpy-dir C:\tools\scrcpy-win64-v5.1
```

- 左键点击、拖动：所有勾选的实例同时点击、滑动
- 滚轮：每格慢速拖动屏幕高度的 10%，1 秒内连滚几格算一次连续拖动；右键：同时返回
- 右侧每个实例后面显示状态：绿色“正常”、红色“失联重连中”（鼠标停在上面看原因）、黄色“刚连上”（1 秒后开始同步）。失联的实例不会收到操作，恢复后自动接上
- 右侧可以取消勾选某个实例，还有返回、主页、最近任务按钮
- 右侧“注入：晚到 N 次，最晚 M 毫秒”：实例比预定时间晚处理的次数。它只说明实例忙，不影响各台一致；最晚超过 300 毫秒时那一下会重新对表
- “测试：同时下拉通知栏”：3 个实例同时从顶部下滑，用来肉眼看是否同步

也可以在管理界面的“一控多”页里点“打开一控多窗口”，效果一样。

常用参数：`--backend msync|scrcpy|adb` 发送方式（默认 msync，scrcpy 是第 4 版的方式，用来对比）；`--buffer-ms 50` msync 的缓冲时间，实例很忙、右侧“注入：晚到”次数多时可以加到 100；`--max-size 480 --max-fps 15` 预览大小和帧率（默认值）；`--release auto|steady|natural` 松手方式（见上面“第 3 版改了什么”）；`--wheel scroll` 滚轮改回安卓原生滚轮事件；`--serials 127.0.0.1:5556,127.0.0.1:5557` 只控制部分实例；`--main` 选预览哪个；`--preview screencap` 不装 PyAV 时用截图预览；`--preview none` 不显示画面，各台最一致；`--include-emulators` 不去掉 emulator-* 设备。

## 第 5 步：管理界面

```bat
cd C:\android-multi-prototype
pip install -r requirements.txt
set SCRCPY_DIR=C:\tools\scrcpy-win64-v5.1
python manager\manager_app.py --scrcpy-dir %SCRCPY_DIR%
```

或者双击 `windows\start_manager.bat`（先在文件里改好 scrcpy 的路径，或者提前设置 SCRCPY_DIR）。

- **左边实例列表**：每 10 秒自动刷新一次。勾选的实例才会出现在画面里、参与一控多和脚本；“已开机”之前的实例会先跳过，开机后自动加入。“启动实例”会运行 `wsl/start_instances.sh`（第一次要下载镜像，按钮会灰几分钟）；“停止所选”“重启所选”只对勾选的实例生效；“连接 adb”把运行中的实例都连上。
- **画面**：每台一个缩略图，默认 2 秒截一次图。截图会占一点实例的 CPU，觉得卡就把间隔调大，或取消“自动刷新画面”。双击缩略图打开那一台的 scrcpy 窗口单独操作。
- **一控多**：选主控实例（预览哪一台）、预览方式、滚轮和松手方式、发送方式（默认 msync）和缓冲时间，点“打开一控多窗口”。一控多窗口是单独的程序，关掉它不影响管理界面；要换同步的实例，在左边重新勾选后再打开一次。
- **脚本**：见下一步。“示例”下拉框选一项会填好脚本路径和参数。
- **浏览器**（第 7 版）：给勾选的实例装浏览器，在几台里同时打开同一网址，见“浏览器”一节。
- **环境**（第 6 版）：检查和一键设置运行环境，见“安装版”一节。

界面通过 `wsl -e docker ...` 管理实例，用的是默认的 WSL 发行版。装了多个发行版时，先 `set WSL_DISTRO=Ubuntu`（名字用 `wsl -l` 查）再启动。读不到 Docker 时，界面会改为列出 `adb devices` 里的设备，这时仍能看画面、一控多和跑脚本，只是不能启停实例（用 MuMu、雷电等模拟器当后端时就是这种情况）。

## 第 6 步：自动化脚本

脚本是一个普通的 Python 文件，写一个 `run(d, ctx)` 函数。`d` 是 uiautomator2 的设备对象，`ctx` 提供设备名、第几台、参数、日志和可以被“停止”打断的等待。复制 `automation\scripts\template.py` 改就行，里面列了常用写法。

```python
def run(d, ctx):
    d.app_start("com.android.settings")
    ctx.sleep(2)                      # 等待请用 ctx.sleep，点“停止”能马上停下
    if d(text="About phone").exists:
        d(text="About phone").click()
    ctx.log("完成")
```

在管理界面的“脚本”页选好脚本，填参数（每行一个 `名字=值`），设置同时运行几台、每台几轮，点“开始运行”。表格里看每台的状态，下面是日志。

命令行也可以跑：

```bat
python automation\run_script.py automation\scripts\example_settings.py
python automation\run_script.py automation\scripts\example_feed_swipe.py --param package=com.android.settings --param times=5 --parallel 2 --repeat 3
```

示例：
- `example_settings.py`：打开设置、点开“关于手机”、回到桌面。用来确认环境是否正常，建议先跑它。
- `example_feed_swipe.py`：打开一个应用，上滑浏览若干次，每台每次的停留时间都不同，避免所有实例动作完全一样。
- `example_music.py`：安装音乐软件，搜同一首歌，一起播放，见第 7 步。

表格里的状态除了“完成”“出错”，还有“需要你操作”：脚本遇到该你决定的事（登录、同意协议、系统权限）会停下，不替你点。命令行跑完时，全部完成返回 0，有“需要你操作”的返回 2，有出错的返回 1。

稳定性测试可以按时间跑：`--minutes 60` 一直循环 60 分钟，不看 `--repeat`。

要提前知道的：
- 每台第一次连接时，uiautomator2 会往实例里装一个辅助应用（它的安装包随 uiautomator2 一起下载，不用另外联网），之后再连就快了。
- 查控件的文字和 id：`pip install uiautodev` 后运行 `uiautodev`，在浏览器里点选控件。
- 脚本和一控多可以同时开，但两边会同时操作同一台，一般不要这样用。
- 16 GB 内存下建议“同时运行”不超过 3 到 4 台。

## 第 7 步：多台同时装音乐软件、播放同一首歌

默认测 QQ音乐（包名 `com.tencent.qqmusic`）。**先看下面三件事，第一件不解决装不上**：

1. **QQ音乐只有 ARM 版本**。我查到的 QQ音乐安装包只带 arm64-v8a（手机用的 ARM 64 位）的程序库，没找到 x86 版本；我们的实例是 x86_64 的，官方 redroid 镜像不带 ARM 转译，直接装会报 `INSTALL_FAILED_NO_MATCHING_ABIS`。脚本在推送前会先检查，遇到这种情况直接说明原因，不白白推送。要先按“装 ARM 应用”做一个带转译的镜像。不想折腾转译的话，可以先用有 x86 版本的音乐软件试整个流程，改 `package` 和 `apk` 两个参数即可。
2. **安装包要你自己准备**。实例里没有应用商店。从 QQ音乐官网下载安卓安装包（.apk）放到电脑上，参数写 `apk=C:\下载\qqmusic.apk`；也可以写你信得过的下载地址，脚本在电脑上下载一次，所有实例共用。我没有在脚本里放任何下载地址。只支持单个 .apk 文件，不支持 .xapk、.apks 这类分包。
3. **协议、登录、权限由你来**。第一次打开会弹用户协议和隐私政策，很多歌要登录或会员才能完整播放，有时会弹系统权限请求。这些脚本都不替你点：遇到时那台停下，状态显示“需要你操作”，其他台照常继续。处理方法：打开一控多窗口，在一台上点一次，所有实例会一起点（登录也可以这样一起操作，但每台都要能登录，同一个账号在多台同时登录可能被挤下线，这点我没法确认）；然后再跑一次脚本，已经装好的会跳过安装。

**在管理界面里跑**：“脚本”页的示例选“音乐：安装 QQ音乐，搜同一首歌一起播放”，参数框里把 `apk=` 后面填上安装包路径，`song=` 改成想测的歌，点“开始运行”。

**用命令行跑**：

```bat
python automation\run_script.py automation\scripts\example_music.py --param apk=C:\下载\qqmusic.apk --param "song=晴天 周杰伦" --param listen=60
```

脚本做的事（每台一个线程）：检查是否已安装，没装就推送安装包并安装 → 打开应用，点掉开屏广告、升级提示这类“跳过 / 以后再说” → 先试安卓的“按名字播放”接口（语音助手用的，音乐软件支持的话不用点界面）→ 不支持就点搜索、输入歌名、回车 → **等所有台都搜到结果后一起点第一条** → 从系统的媒体播放状态确认真的在播放 → 继续观察 `listen` 秒，中途停了会报出来。界面上出现“试听 / 会员”字样时日志会提示可能只播放片段。

其他参数：`package` 换别的音乐软件；`method=ui` 跳过“按名字播放”接口；`sync=0` 各播各的；`stop=1` 结束时暂停。

**声音**：redroid 实例没有声卡，我没能确认声音能不能放出来，也没法在云端测试。脚本判断“在播放”用的是系统的媒体播放状态，不靠声音。想听一台的声音可以试 scrcpy 自带的声音转发（安卓 11 以上支持）：`scrcpy -s 127.0.0.1:5556 --no-video`，它会把那台的声音转到电脑上播放。注意它默认会让实例本身不出声，而且同时只建议开一台，不然几台的声音叠在一起。`start_scrcpy.bat` 和管理界面打开的投屏窗口都关了声音（`--no-audio`），不受影响。

**界面对不上时**：不同版本的 QQ音乐界面不一样，脚本是按通用的方式找搜索框和结果的。卡在哪一步日志会写清楚（比如“找不到搜索入口”），截一张那台的画面发给我，我按实际界面改。

## 装 ARM 应用（QQ音乐等）

x86 的实例要运行只有 ARM 版本的应用，需要 ARM 转译库。redroid 官方文档说可以用 `libndk_translation`（谷歌的转译库）、`libhoudini` 或 QEMU 来做，但官方镜像里没有，要自己把转译库加进镜像。社区常用的是 GitHub 上的 redroid-script 项目（ayasa520/redroid-script），它从其他安卓系统里取出 `libndk_translation` 加进镜像。按它的说明：

- 安卓 11 是唯一确认能用的版本：`python redroid.py -a 11.0.0 -n`，做出的镜像名是 `redroid/redroid:11.0.0_ndk` 这一类（以脚本输出为准）。
- 安卓 12 要用只有 64 位的版本：`python redroid.py -a 12.0.0_64only -n`，镜像名 `redroid/redroid:12.0.0_64only-ndk`。

做好镜像后，在 Ubuntu 里重建实例（会用新的数据卷 `redroid-ndk-data-*`，原来实例里的数据不受影响，也不会带过来）：

```bash
cd /mnt/c/android-multi-prototype/wsl
bash stop_instances.sh --rm
NDK=1 IMAGE=redroid/redroid:12.0.0_64only-ndk bash start_instances.sh 3   # 镜像名换成你做出来的
docker exec redroid-1 /system/bin/getprop ro.product.cpu.abilist          # 应该包含 arm64-v8a
```

`NDK=1` 会自动加上转译需要的启动参数（取自 redroid-script 的说明）。要换回普通镜像：`bash stop_instances.sh --rm` 后不带 `NDK` 直接 `bash start_instances.sh 3`。

要提前知道：redroid-script 是第三方项目，它会从网上下载别的系统文件，用不用由你决定；转译会让 ARM 应用比原生慢，也更吃 CPU；我在云端没法做镜像，也没法跑起来验证，这一节完全没测过。转译镜像也可以和我们的自编内核、`ANDROID_NET=1` 一起用，它们互不影响。

## 测试方法

1. 给每个实例打开“显示点按操作反馈”，点击位置会有白点，方便看同步：
   `C:\tools\scrcpy-win64-v5.1\adb.exe -s 127.0.0.1:5556 shell settings put system show_touches 1`（3 个端口各运行一次）
2. 在一控多窗口里点开“设置”，上下拖动列表，看 3 个投屏窗口是否同时动。
3. 点“测试：同时下拉通知栏”，3 个实例的通知栏应该同时拉下来。
4. 看资源：Ubuntu 里运行 `docker stats`；Windows 任务管理器里看 `VmmemWSL` 的内存和 CPU。
5. 右侧“最近一次广播耗时”应该在 1 毫秒以内。
6. 滚轮：在设置列表上滚 1 格、再连着滚 3 格，3 个实例应该停在同一个位置。
   注意：安卓 12 不少页面顶部有会跟着收起的大标题或搜索栏，列表刚从顶部开始滚时，它们收起一半可能会自动弹回或收起，几十像素的差别会被放大。测对齐时最好先往下滚过顶部，再比较。
7. 掉线恢复：Ubuntu 里 `docker restart redroid-3`，右侧第三台应在几秒内变红，开机后（约 30 到 60 秒）自动变回绿色，然后继续同步。

**用工具量偏差**：先重建实例让触摸重采样关掉（`bash stop_instances.sh --rm` 后 `bash start_instances.sh 3`）。打开设置的“应用 > 全部应用”，右上角菜单里打开“显示系统应用”（Show system，列表才够长；重启设置后要重新打开），滚回顶部，然后运行 `amctl bench --trace`（手动方式：`python tools\sync_bench.py --trace`）。它会对每台做 3 种手势、每种 3 遍，最后打印每种组合的最大偏差，明细存到 `sync_bench.csv`。默认会把起步对齐（150）和第 5 版的方式（0）各测一遍。表格里“有效”一列是“否”的行是列表没动（多半到底了），不算偏差；工具连续两遍遇到这种情况会停下提示。

**偏差为什么跟着预览那台走，第 5 版怎么修的**：scrcpy 在把事件交给安卓时才写时间，忙的那台事件挤在一起，安卓算出的速度不同，惯性距离就不同；关掉预览时那台不忙，所以偏差为 0。第 5 版改用 msync，事件时间由电脑统一给，实例忙不忙都一样。**第 5 版请重点测**：默认设置（有预览、默认 msync）下单格、连滚 3 格（间隔 0.3 秒）、稳定拖动，3 台是否都是 0 偏差；再用 `--backend scrcpy` 测一遍做对比。测之前先 `wsl --shutdown` 重开一次，让 3 台从同样的状态开始。如果 msync 下还有偏差，把右侧“注入：晚到”那行的数字一起告诉我，并试一次 `--buffer-ms 100`。

**关于预览帧率**：画面不动时安卓不发新画面，显示 0 是正常的。你的 i5-1235U 没有独立显卡，3 个实例都在用 CPU 画画面，拖动时预览大概 10 到 20 帧，这是这台电脑的正常水平；操作本身是同步的，不受预览帧率影响。想更流畅可以少开一个实例，或者不开 `start_scrcpy.bat` 的投屏窗口。

**算通过的标准**：拖动列表时 3 个实例跟手、没有明显先后；停下再松手、滚轮后 3 个实例停在同一位置；重启一个实例后能自动接上；Windows 和其他软件不卡。

**长时间稳定性测试（还没做）**：开着看护脚本，用命令行按时间跑 60 分钟，加 `--hard-stop` 到点就停：
`amctl run automation\scripts\example_feed_swipe.py --param package=com.android.settings --param times=20 --minutes 60 --hard-stop`（手动方式把 `amctl run` 换成 `python automation\run_script.py`）
结束时会列出每台完成了几轮、有没有出错。再看 `~/redroid-crash-logs/` 里有没有新文件夹：没有就说明这段时间没崩；有的话把文件夹发给我，特别是里面的 `netstats-errors.txt`。如果已经换了 `ANDROID_NET=1` 的内核，也请顺便说一下。

### 在 Linux 上运行测试（不需要真设备）

在 WSL 的 Ubuntu 里：

```bash
sudo apt install python3-pil default-jdk-headless libegl1 libxkbcommon0 libgl1
pip install av pyside6 uiautomator2        # 或者用 python3 -m venv 建虚拟环境后安装
cd /mnt/c/android-multi-prototype
python3 -m unittest discover -s tests -p 'test_*.py'                    # 106 项
QT_QPA_PLATFORM=offscreen python3 tests/gui_smoke.py                    # 一控多界面
QT_QPA_PLATFORM=offscreen python3 tests/gui_smoke.py --backend scrcpy   # 对比旧方式
QT_QPA_PLATFORM=offscreen python3 tests/qt_smoke.py                     # 管理界面，23 项
```

没装 PyAV 时视频预览那项会跳过，不算失败。第 6 版起一控多界面也用 PySide6，不需要 Tk 和 xvfb。`default-jdk-headless` 是给 msync 的 Java 测试用的，没装 Java 时那 3 项会自动跳过。不再需要 ImageMagick。

## 调优

| 现象 | 调整 |
| --- | --- |
| 实例画面卡、CPU 满 | 降帧率：`FPS=15 bash start_instances.sh`（默认已经是 20）。启动参数在创建时固定，要先 `bash stop_instances.sh --rm` 删容器（数据保留）再启动 |
| 内存不够 | `MEM=1536m MEM_SWAP=2560m` 降到 1.5 GB；`.wslconfig` 里的 `memory` 同步调整。不建议把 `MEM_SWAP` 设得和 `MEM` 一样，那等于不让用交换，内存一紧安卓进程就会被杀 |
| 某个实例拖慢整机 | `CPUS=1.5` 限制每个实例的 CPU |
| 投屏窗口占 CPU | `set MAX_SIZE=480`、`set BITRATE=1M`、`set MAXFPS=20` 后再运行 `start_scrcpy.bat`，或者干脆不开投屏，只看一控多窗口 |
| 一控多预览卡 | 默认已是 `--max-size 480 --max-fps 15`，还卡就 `--max-size 400 --max-fps 12`，或 `--preview none` 看管理界面的缩略图 |
| 预览那台和别的有偏差 | 先确认用的是默认的 msync；右侧“注入：晚到”很多时 `--buffer-ms 100`。`MAIN_CPUS=3` 在第 4 版报告里没有稳定效果，现在一般不需要 |
| 管理界面截图占 CPU | “画面”页把间隔调大，或取消“自动刷新画面” |
| adb 连不上 | `.wslconfig` 打开 `networkingMode=mirrored`，再 `wsl --shutdown` |

## 实例崩溃怎么办

**第 3 版报告里的待机崩溃（NetworkStats）**：这次不是内存问题（没被杀、没用交换）。报错是安卓的流量统计服务 NetworkStats 抛出异常，接着整个 system_server 退出。redroid 项目里有人遇到过同类报错，原因是内核缺安卓流量统计要用的网络功能（参考 github.com/remote-android/redroid-doc 的 issue 537 和 382）。我核对了我们编出来的内核配置：这些功能（PF_KEY、xfrm、BPF 流量匹配、owner、quota 等 iptables 匹配）在微软配置里都是“模块”，而自编内核加载不了模块，所以等于没有。是不是它导致崩溃，还要你那边确认：

1. 先看现在有没有这类报错：`bash check_netstats.sh`。“相关日志行数”很多，或者有 `Operation not permitted`、`TrafficController`、`PF_KEY` 字样，说明内核缺功能的可能性大。
2. 想试修复：重新编内核，加开关 `ANDROID_NET=1 bash build_wsl_kernel.sh`（约 25 分钟），再运行 `windows\install_kernel.bat`。新内核启动不了的话，按“第 1 步”最后的办法换回 `.old`。
3. 换内核后再跑 `bash check_netstats.sh`，报错应明显减少；然后做 1 小时稳定性测试。
4. 看护脚本照常开着：就算还会崩，也会自动保存日志并重启，一控多和管理界面会自动接上。

我在云端用 6.18.64.2 源码加 `ANDROID_NET=1` 完整编译通过了，但云端没法启动这个内核跑安卓，所以它能不能启动、能不能减少崩溃，要在你电脑上验证。

**更早的两种崩溃**：测试里看到的两种崩溃（`system_server` 在 `disableAutoSuspend` 段错误；`ITelephony` 调用失败后 `IWifi` 服务一直找不到）有个共同点：安卓的系统服务找不到它依赖的底层服务进程。我的推测是这些底层进程被杀掉了，最可能的原因是容器内存上限太紧（原来交换上限等于内存上限，相当于不能用交换）或 CPU 太满。这只是推测，我这边没有 binder 环境，复现不了。

**怎么判断是不是崩了**
- 一控多右侧变红，原因写着“adb shell 超时”或“system_server 不在运行”。
- Ubuntu 里 `docker exec redroid-3 /system/bin/pidof system_server` 没有输出。
- 是否被内存上限杀掉：`docker inspect --format '{{.State.OOMKilled}}' redroid-3`，以及 `sudo dmesg | grep -iE "oom|killed process"`。
- 崩溃记录：`docker exec redroid-3 /system/bin/logcat -b crash -d`。

**怎么恢复**
- `docker restart redroid-3`，等 30 到 60 秒开机。一控多会自动重新连上，不用重启程序。
- 一直开着 `bash watchdog.sh`（或 `windows\start_watchdog.bat`）的话，它会自动做这件事，并把上面这些日志存到 `~/redroid-crash-logs/`，下次崩溃时把那个文件夹发给我就能看到原因。

**减少崩溃可以试的办法**（按顺序）
1. 用新的默认值重建实例：`bash stop_instances.sh --rm`，再 `bash start_instances.sh 3`（帧率 20，允许交换；安卓里的数据保留）。
2. 还崩的话，减少到 2 个实例，或 `CPUS=1.5`，看是不是负载太高。
3. 待机崩溃先按上面 NetworkStats 那几步试。
4. 换镜像版本做对比：`IMAGE=redroid/redroid:11.0.0-latest` 或 `redroid/redroid:13.0.0-latest`。换版本要用新的数据卷，先 `docker volume rm redroid-data-1 redroid-data-2 redroid-data-3`（会清掉安卓里的数据）。

## 要提前知道的限制

- **没有显卡加速**：WSL2 里的显卡是微软的虚拟驱动提供的，Redroid 用不上，只能用 CPU 软件渲染。所以实例数主要看 CPU 核数，8 GB 显存帮不上忙。3 个实例建议至少 6 核。
- **ARM 应用**：（第 4 版这里写错了）官方 redroid 镜像不带 ARM 转译，只有 ARM 版本的应用（比如 QQ音乐）装不上，要按“装 ARM 应用”自己做镜像。有模拟器检测的应用可能还是打不开。
- **声音**：实例没有声卡，能不能出声没有验证过，见“第 7 步”里的“声音”。
- **msync 用了安卓的隐藏接口**：和 scrcpy 用的是同一个（InputManager 的 injectInputEvent），安卓 12 上应该没问题，以后换高版本镜像时如果一控多没反应，先用 `--backend scrcpy`。
- **自定义内核**：以后 WSL 更新不会自动更新这个内核；需要时重新运行 `build_wsl_kernel.sh`。

## 备选方案：用现有模拟器当后端

如果 Redroid 在你电脑上跑不顺，一控多程序不用改：任何能被 `adb devices` 看到的设备都能控制。用 MuMu、雷电等模拟器的多开，在模拟器设置里打开 adb 并查看端口，用 `adb connect 127.0.0.1:端口` 连上，再运行 `sync_app.py` 即可。

## 已测试和未测试

已在云端 Linux 上测试（第 8 版）：
- 全部单元测试 106 项通过（`tests/test_v8.py` 新增 10 项）；一控多界面 `gui_smoke.py` 默认方式和 `--backend scrcpy` 都通过，“多台一起打开网址”三台都打开；管理界面 `qt_smoke.py` 23 项通过
- 6.1：模拟第 7 版报告里的镜像（系统默认浏览器是 WebView 测试工具，不带包名的查询只返回它）。装好内置浏览器后，能查到“内置浏览器、系统 WebView 测试工具”，“自动”和指定内置浏览器都用内置浏览器打开；有 Chrome 和不认识的浏览器时顺序正确；示例脚本用同一套检测，装过就不再重装
- 6.2：确认框只有“是”和“否”两个按钮，点“是”返回是；镜像自带测试工具显示中文名
- 失败现场留档：一台出错、一台“需要你操作”时，各自保存出错信息、截图、界面结构和系统日志，出错的那台带完整的出错位置；全部成功时什么都不存；可以关掉
- 看护指标：用假的 docker 命令跑 9 轮，每轮每台记一行指标；第二台截图连续出错时只重启它，崩溃目录里有出事前的指标、SurfaceFlinger 和内存信息；模拟“文件数一直涨、内存有余量”时，判断写的是“图形服务自己的问题”
- 诊断包：包含环境检查、设备信息、看护日志、脚本失败留档；文本里的用户名和用户目录已替换成 `<user>`；WSL 里没有看护日志时会写明。管理界面“导出诊断包”按钮也走通
- 安装包重新生成（v0.8.0）

没法在云端测试、需要你在 Windows 上验证（**第 8 版请重点测**）：
- **浏览器检测**：在“浏览器”页点“检查各台浏览器”，装过内置浏览器的台应显示“内置浏览器、系统 WebView 测试工具”；“自动”打开网址应进入内置浏览器；`example_browser.py` 不再每次重装、不再固定等 8 秒
- **长时间运行和看护指标**：开着 `watchdog.sh` 跑 1 小时（`amctl run automation\scripts\example_feed_swipe.py --param package=com.android.settings --param times=20 --minutes 60 --hard-stop`），看 `~/redroid-crash-logs/metrics-*.csv` 有没有每 30 秒一行；如果又出现图形服务崩溃，把那个崩溃文件夹（特别是 `metrics-summary.txt`）发给我
- **诊断包**：在“环境”页点“导出诊断包”，看桌面上的 zip 能不能打开、里面有没有你的用户名
- **现场留档**：跑一次会停在“需要你操作”的脚本（例如不带 apk 的音乐示例），点“打开现场留档”，看截图和界面结构是否正确
- 中文按钮：环境页换内核的确认框是否显示“是 / 否”
- 以前就没测的：6.6 选“是”换内核后 WSL 能否启动、真实 Chrome、ARM 转译镜像和 QQ音乐、卸载、自动装 WSL 后重启续装、scrcpy 自动下载
