# 安卓多开 + 一控多 小原型

目标：在 Windows（16 GB 内存）上开 3 个安卓实例，用一个鼠标同时控制它们，验证是否流畅。

源码仓库（不公开）：https://github.com/1195584816/android-multi-prototype 。仓库里不放安装包和压缩包（超过 GitHub 单个文件 100 MB 的限制，用 `packaging/build_installer.sh` 重新生成），也不放内置浏览器的签名文件 `browser/signing.keystore`（压缩包里有，请单独保存好；丢了以后，新版内置浏览器要先卸载旧的才能装上）。

## 第 10 版改了什么

按第 9 版测试报告第 5 节做的。以前各版的改动见 `CHANGELOG.md`。

- **5.1 Houdini 镜像上不再误报“已打开”（重点）**：打开网址后改成盯 12 秒、每秒查一次，Houdini 镜像上自动延长到 18 秒；盯完再等 3 秒，每台再查一次，浏览器一直活着、在最前面才算打开。管理界面“浏览器”页、一控多的“多台一起打开网址”和 `amctl browser open` 都用这一套，日志里写“已确认稳定运行 15 秒”。确认时间可以改：`amctl config browser_verify 秒数`，或命令行 `--verify 秒数`（0 表示不检查）。
- **5.2 示例脚本在 Houdini 上更快**
  - `example_browser.py` 等加载时每轮只读一次整屏界面，以前每轮要问十几次。等待时间按真实时间算，第 9 版报告里 191.8 秒才报出的崩溃，现在几秒就能报出。
  - `example_music.py` 的开屏广告“跳过”按读到的位置直接点，按钮已经消失也不报错，接着往下走（以前会等 20 秒后报 UiObjectNotFoundError）。带倒计时的“跳过 3”也认得。
  - QQ音乐的“马上升级”弹窗：只点同一个弹窗里的“取消”，日志写“没有升级”。
- **5.2 看护三台同时记指标**：到了 30 秒的计划时间，几台同时采集，记同一个时间，不再出现 33 秒、27 秒交替。
- **3.8 WebGL1 兼容模式（默认打开）**：每次启动实例时写入 `/data/local/tmp/webview-command-line`，系统 WebView 不再屏蔽 WebGL1，QQ音乐直播间这类 H5 小游戏能加载。见下面“常用应用和 WebGL1 兼容模式”。
- **5.3 启动后桌面就有常用应用**：在管理界面点“常用应用……”选好你自己准备的安装包（例如 Chrome 137 和 QQ音乐），以后每次“启动实例”都会几台同时补装缺的应用，图标放到桌面上。见下面“常用应用和 WebGL1 兼容模式”。
- `stop_instances.sh` 只停、只删 `redroid-数字` 这几台，你另开的测试容器（例如 `redroid-houdini-test`）不会再被一起删掉。要连它们一起停：`ALL=1 bash stop_instances.sh --rm`。
- 版本号 0.10.0。

## 浏览器

**为什么不能直接内置 Google Chrome**

我查了三件事：
1. **能不能在实例里运行**：Chrome 有 x86_64 版本，和我们的实例架构一致。它不依赖谷歌服务也能正常浏览网页，只是登录谷歌账号、同步书签这类功能用不了。手机上的 Chrome 是 ARM 版本，直接拿来装在 x86_64 实例上会报架构不对（除非用带 ARM 转译的镜像）。哪些版本能用见下面“Chrome 哪个版本能用”。
2. **能不能随安装包分发**：不能。Google 服务条款里关于软件的条款写明不允许复制、修改、分发它的软件（原文是 “You may not copy, modify, distribute, sell, or lease any part of our services or software”）。Chrome 的附加条款也没有给出转发的许可。所以安装包里不带 Chrome，也不在程序里写任何下载地址，安装包从哪里来由你决定。
3. **替代办法**：
   - **内置浏览器（默认）**：我们自己的程序，基于系统 WebView（Chromium 内核），没有版权问题，装好就能用。它很简单：地址栏、前进后退、刷新，没有标签页、书签和下载。网页用的是系统 WebView 的版本，比最新的 Chrome 旧一些，个别新网站可能显示不全。
   - **你自备的 Chrome**（x86_64 的单个 APK），用“浏览器”页的“装浏览器安装包……”选上。分包版（BUNDLE）要把同版本的 Trichrome Library 一起选上，程序会先装库再装 Chrome。也支持 .apks、.xapk 这类打包文件和装着分包的文件夹。
   - **开源的 Chromium 系浏览器**：例如 Cromite（GitHub 上的 uazo/cromite 项目，GPL 许可，有 x64 版本），许可允许分发，界面和 Chrome 几乎一样。我没法从云端下载它来打包，你可以自己下载 x64 版本的 apk，用同样的方式安装。

**Chrome 哪个版本能用**（第 8 版报告实测）

| 版本 | 结果 |
| --- | --- |
| 137.0.7151.115（x86 / x86_64，单个 APK，安卓 8.0 以上） | 能装、能识别、能打开网页，**推荐用这个** |
| 159.0.8154.112（x86_64，单个 APK，安卓 10 以上） | 能装，但一打开就崩溃，不能用 |

- **Houdini 镜像上**：137 也能用（第一次打开点 Continue 后正常）。159 不是马上崩，而是打开 6 到 8 秒后才崩，所以第 10 版在 Houdini 镜像上把确认时间延长到 18 秒，再隔 3 秒复查一次。
- 159 崩溃时日志里是 `SharedMemoryRegionGetProtectionFlags failed (ENOENT)` 和 `SIGTRAP`。实例里没有 `/dev/ashmem` 和 `/dev/memfd`，可能和这个有关，但还没确认。新版 Chrome 在 redroid 上都可能这样，装新版本前先用“在所选实例里打开”试一次：第 9 版打开后会确认 Chrome 在前台，崩了直接显示“出错”。崩了就换回 137 这类旧一点的版本。
- **单个 APK 和分包（BUNDLE）**：下载页上标着 APK 的是单个安装包，直接装就行，不需要 Trichrome（137 和 159 都是这样）。标着 BUNDLE 的是分包版，需要同版本的 Trichrome Library 一起装，或者换成同版本的 APK。以前 README 说“安卓 10 以上的 Chrome 都要先装 Trichrome”，这不对。
- **“No internet connection”横幅**：Chrome 137 打开网页正常、实例也能上网时，顶部仍可能显示“No internet connection”，还会弹翻译提示。这是 Chrome 自己的联网检测在实例里不准，可以忽略。
- 第一次打开的欢迎页（“Welcome to Chrome”、Continue、接受条款）要你自己点，程序不点。

**怎么用**
- **管理界面“浏览器”页**：先在左边勾选实例，点“装内置浏览器”（几秒钟）或“装浏览器安装包……”。然后在“网址”里填网址，选用哪个浏览器（默认“自动”：有 Chrome 用 Chrome，没有就用别的），点“在所选实例里打开”，所有勾选的实例会在同一时刻打开。“检查各台浏览器”会列出每台装了哪些浏览器和系统 WebView 的版本；WebView 一栏显示“读不到”时，内置浏览器显示不了网页。redroid 镜像自带一个“系统 WebView 测试工具”，它也能打开网页，但只是测试用的，装了内置浏览器后“自动”不会再用它。
- **一控多窗口**：右侧的网址框填好后点“多台一起打开网址”，然后就可以用鼠标同时操作几台里的网页。
- **脚本**：“脚本”页示例选“浏览器：几台一起打开同一网址，再一起翻页”，或命令行 `amctl run automation\scripts\example_browser.py --param url=example.com`。参数 `browser=chrome` 指定用 Chrome，`install=1`（默认）在没有浏览器的台上自动装内置浏览器。浏览器中途崩溃或被挡住时，那台显示“出错”并留档。
- **命令行**：`amctl browser list`、`amctl browser install`（不写文件就装内置浏览器；写文件就装你的安装包，例如单个 APK `amctl browser install D:\apk\Chrome.apk`，分包版 `amctl browser install D:\apk\TrichromeLibrary.apk D:\apk\Chrome.apk`）、`amctl browser open example.com --browser chrome`。

**要你自己做的**
- Chrome 第一次打开会显示“接受并继续”（接受它的条款）以及要不要登录、同步。这些程序都不替你点，脚本遇到时那台显示“需要你操作”。最省事的做法：打开一控多窗口，在一台上点一次，几台一起完成。
- 网页上的登录、验证码、Cookie 同意也一样由你来。

**一控多操作网页时要注意**
- 几台的屏幕分辨率相同，同一个网页排版一样，所以点击位置能对上。但网页加载有快有慢，最好等几台都加载完再操作；网页里的广告、推荐内容每台可能不一样，点之前看一眼预览。
- 滚动网页和滚动列表一样会经过起步对齐，几台停的位置一致；网页自己的动画（例如轮播图）各台不同步是正常的。

## 常用应用和 WebGL1 兼容模式

**常用应用（启动后桌面就有图标）**
1. 管理界面左边点“常用应用……”，选你自己准备的安装包，可以多选（例如 Chrome 137 的单个 APK 和 QQ音乐的 APK）。程序只记下文件位置，不复制、不下载。
2. 问“现在就装到左边勾选的实例里吗”时选“是”，几台同时装。装过的会跳过。
3. 以后每次点“启动实例”，连上 adb 以后会自动补装缺的应用（比如新建的实例、换了 Houdini 镜像后的新数据卷）。进度写在“浏览器”页的日志里，最后显示新装了几个、哪些没装上。

命令行：`amctl apps set D:\apk\Chrome137.apk D:\apk\QQMusic.apk` 记下安装包，`amctl apps install` 装到每台，`amctl apps` 看现在的设置，`amctl apps clear` 清空。

说明：
- 安装时按“用户安装”登记（`--install-reason 4`），安卓 12 自带的桌面应该会把新应用的图标放到桌面第一屏。这一点我在云端没法验证，如果桌面上没出现图标，从应用列表里也能找到，请在测试报告里告诉我。
- 第一次打开 Chrome 的欢迎页、QQ音乐的隐私协议和登录，仍然要你自己点（可以在一控多里点一次，几台一起完成）。程序不会替你接受条款。
- QQ音乐这类只有 32 位 ARM 库的应用，要先换成 Houdini 镜像才能打开，见“装 ARM 应用”。

**WebGL1 兼容模式（默认打开）**
- redroid 镜像里的系统 WebView 默认屏蔽 WebGL1，用 WebGL1 的网页和应用里的 H5 小游戏会一直“加载中”（第 9 版报告 3.8：QQ音乐直播间的小游戏）。打开兼容模式后，程序在实例里写一行 `_ --ignore-gpu-blocklist` 到 `/data/local/tmp/webview-command-line`，WebView 不再屏蔽 WebGL1。
- 每次“启动实例”都会写一次，所以删掉容器、换镜像以后也会自动补上。这个文件在数据卷里，容器停了再开也还在。
- 只对之后启动的应用生效。已经开着的应用要在最近任务里划掉再打开。
- 想关掉：管理界面左边“WebGL1 兼容模式……”选“否”，或 `amctl webgl off`（马上改运行中的实例，以后启动也不再写）。`amctl webgl status` 看每台现在是开还是关。关闭时只删本程序写的那一行，你自己写的别的内容不动。
- 软件渲染下 WebGL 比较吃 CPU，小游戏可能不太流畅。

## 安装版（推荐）

**装之前你自己要做的两件事**
1. **打开 BIOS 里的虚拟化**（Intel VT-x 或 AMD SVM）。这一步程序做不了，只能你自己进 BIOS 打开。任务管理器“性能 > CPU”里显示“虚拟化：已启用”就可以。
2. 用**有管理员权限**的账号安装。电脑还没装 WSL 的话，安装程序会自动装，装完**要重启一次**。

**已经装了旧版**：直接运行新的安装包，装到原来的目录就行（第 8、9 版你装在了 `D:\AndroidMulti`，就继续选它），设置、WSL 和实例里的数据都不受影响。装完打开“环境”页点“重新检查”。如果 `C:\Program Files\AndroidMulti` 和别的目录同时有程序，以桌面图标指向的为准，旧目录可以手动删掉；不要运行旧目录里的 `uninstall.exe`，它会把新版本的开始菜单和卸载登记一起删掉。

**安装步骤**
1. 双击 `AndroidMulti-Setup-v0.10.0.exe`，Windows 问是否允许更改时选“是”。可能会先出现“Windows 已保护你的电脑”，因为这个安装包没有数字签名，点“更多信息 > 仍要运行”。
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

**文档里的 Ubuntu 命令**（`start_instances.sh`、`stop_instances.sh`、`watchdog.sh` 等）：安装版的脚本在安装目录的 `app\wsl` 里，在 Ubuntu 里先进到那里再运行，例如装在 `D:\AndroidMulti` 时是 `cd /mnt/d/AndroidMulti/app/wsl`，装在默认目录时是 `cd "/mnt/c/Program Files/AndroidMulti/app/wsl"`。

**设置文件**：`%APPDATA%\AndroidMulti\config.json`，可以填 `"wsl_distro": "Ubuntu"`（装了多个发行版时指定用哪个）、`"wsl_user"`、`"scrcpy_dir"`、`"mirror": "镜像站域名"`（下载安卓镜像慢时用）、`"image"`（换安卓镜像）、`"arm_bridge"`（`none` / `ndk` / `houdini`）、`"browser_verify"`（打开浏览器后确认几秒，不填时自动）、`"webgl_compat"`（`1` 默认 / `0`）、`"preset_apks"`（常用应用，用 `amctl apps set` 设置更方便）。不想手改文件可以用 `amctl config 名字 值`，例如 `amctl config mirror 镜像站域名`；值写 `-` 表示删掉这一项，`amctl config` 不带参数列出当前设置。

**卸载**：开始菜单里的“卸载”。WSL、Ubuntu、Docker 和里面的安卓实例不会删；想换回微软默认内核时，删掉 `.wslconfig` 里 `kernel=` 那一行再 `wsl --shutdown`。

**命令行**（在安装目录里，或把安装目录加到 PATH）：

```bat
amctl status                        :: 只检查，不改动
amctl setup --yes                   :: 一键设置，不逐项询问；返回 3 表示要先重启
amctl bench --trace                 :: 测一控多偏差，明细存成 sync_bench.csv
amctl run automation\scripts\example_settings.py --minutes 5 --hard-stop   :: 也可以写 app\automation\...
amctl browser open example.com --browser chrome   :: 打开后确认浏览器稳定运行，崩了返回 1
amctl apps install                  :: 把常用应用补装到每台
amctl webgl status                  :: 看每台的 WebGL1 兼容模式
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

x86 的实例要运行只有 ARM 版本的应用，需要 ARM 转译库。官方 redroid 镜像里只有 64 位的 `libndk_translation`，没有 32 位的。QQ音乐只带 32 位 ARM 库（`armeabi-v7a`），所以在官方镜像上装得上、打不开。换安装包、重复安装都没用，只能换一个自带 32 位转译的镜像。

**方式一：Houdini 镜像（第 8 版报告 4.8 实测能打开 QQ音乐首页）**

1. 准备一个内置 Houdini 的 redroid 12 镜像。报告 4.8 里用的是一个社区镜像，约 2.3 GB。它不是 redroid 官方做的，Houdini 本身也有自己的许可，所以程序里不写镜像名、不替你下载，用哪个、从哪里来由你决定，请先确认来源可信。
2. 告诉程序用它（安装版）：
   ```bat
   amctl config image 你准备的镜像名
   amctl config arm_bridge houdini
   ```
3. 在 Ubuntu 里删掉旧容器（安卓里的数据在数据卷里，不受影响），再在管理界面点“启动实例”：
   ```bash
   cd /mnt/d/AndroidMulti/app/wsl      # 换成你的安装目录
   bash stop_instances.sh --rm
   ```
   手动方式也可以直接 `ARM_BRIDGE=houdini IMAGE=你准备的镜像名 bash start_instances.sh 3`。
4. 确认：`docker exec redroid-1 /system/bin/getprop ro.product.cpu.abilist32` 应该包含 `armeabi-v7a`。

说明：
- `ARM_BRIDGE=houdini` 会加上报告 4.8 里实测有效的启动参数（打开 native bridge、指定 `libhoudini.so`、32 位和 64 位的 ABI 列表、虚拟 Wi‑Fi）。
- Houdini 实例用单独的数据卷 `redroid-houdini-data-*`，原来实例里的数据不受影响，也不会带过来，要重新装应用。
- 没设 `IMAGE` 就用 `houdini` 会直接报错，因为官方镜像里没有 Houdini。镜像里找不到 `/system/lib/libhoudini.so` 时会提示。
- 换回普通镜像：`amctl config arm_bridge -`、`amctl config image -`，再 `bash stop_instances.sh --rm` 后点“启动实例”。
- 镜像比官方大，实例内存本来就用到 1.9 到 2.0 GB（上限 2 GB），跑 QQ音乐可能更紧，内存不够时见“调优”。
- 启动 QQ音乐用脚本里的 `app_start` 或 `am start`，不要用 `monkey`。第一次打开的隐私协议和登录要你自己点。
- Houdini 上界面自动化比普通镜像慢很多（第 9 版报告：三台同时跑音乐示例 361 秒，单台 116 秒）。第 10 版的示例脚本每轮只读一次界面，会快一些；三台同时跑仍然比一台慢，调试脚本时可以先用 `--serials` 只跑一台。
- 第 10 版起 `stop_instances.sh --rm` 只删 `redroid-1/2/3` 这样的容器，你另开的测试容器不受影响。

**方式二：libndk_translation 镜像**

社区的 redroid-script 项目（GitHub 上的 ayasa520/redroid-script）能把谷歌的 `libndk_translation` 加进镜像。安卓 11：`python redroid.py -a 11.0.0 -n`；安卓 12 只有 64 位版本：`python redroid.py -a 12.0.0_64only -n`，**64 位版本跑不了 QQ音乐这类只有 32 位库的应用**。做好后用 `ARM_BRIDGE=ndk`（以前的 `NDK=1` 仍然可用），数据卷是 `redroid-ndk-data-*`。这个方式我没测过，redroid-script 会从网上下载别的系统文件，用不用由你决定。

转译会让 ARM 应用比原生慢、更吃 CPU。转译镜像可以和自编内核、`ANDROID_NET=1` 一起用。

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
- **ARM 应用**：官方 redroid 镜像没有 32 位 ARM 转译，只有 32 位 ARM 库的应用（比如 QQ音乐）打不开，要按“装 ARM 应用”换镜像。有模拟器检测的应用可能还是打不开。
- **声音**：实例没有声卡，能不能出声没有验证过，见“第 7 步”里的“声音”。
- **msync 用了安卓的隐藏接口**：和 scrcpy 用的是同一个（InputManager 的 injectInputEvent），安卓 12 上应该没问题，以后换高版本镜像时如果一控多没反应，先用 `--backend scrcpy`。
- **自定义内核**：以后 WSL 更新不会自动更新这个内核；需要时重新运行 `build_wsl_kernel.sh`。

## 备选方案：用现有模拟器当后端

如果 Redroid 在你电脑上跑不顺，一控多程序不用改：任何能被 `adb devices` 看到的设备都能控制。用 MuMu、雷电等模拟器的多开，在模拟器设置里打开 adb 并查看端口，用 `adb connect 127.0.0.1:端口` 连上，再运行 `sync_app.py` 即可。

## 已测试和未测试

已在云端 Linux 上测试（第 10 版）：
- 全部单元测试 144 项通过（`tests/test_v10.py` 新增 22 项）；一控多界面 `gui_smoke.py` 默认方式和 `--backend scrcpy` 都通过；管理界面 `qt_smoke.py` 23 项通过
- 5.1：模拟 Chrome 打开后过一会儿才崩溃。确认窗口比崩溃早结束时，3 秒后的复查能抓到，每台都显示“进程退出”；模拟 Houdini 镜像（`ro.dalvik.vm.native.bridge` 是 `libhoudini.so`）时确认时间自动延长，同样的晚崩溃在普通窗口里抓不到、在 Houdini 窗口里抓到；一控多“多台一起打开网址”显示“0 台已打开，3 台没打开”；`amctl browser open --verify` 返回 1，`--verify 0` 不检查；设置 `browser_verify` 优先于自动判断
- 5.2：每读一次界面要 1 秒时，`example_browser.py` 仍能在 12 秒内报出 Chrome 晚崩溃；音乐示例遇到“发现新版本 / 马上升级 / 取消”只点“取消”，“跳过 3”按位置点，点的时候按钮已经消失也不报错
- 看护：每次采集要 1 秒时，两台的指标行时间完全一样，间隔是 3 秒的整数倍
- WebGL1：启动脚本默认给每台写入 `--ignore-gpu-blocklist`，`WEBGL_COMPAT=0` 时只删本程序写的那一行；`amctl webgl on/off/status` 改运行中的实例并记进设置
- 常用应用：三台同时装，按“用户安装”登记；第二次运行全部“已装过”、没有重装；没开机的台显示“这台没开机完成”；`amctl apps set/install/clear` 走通
- `stop_instances.sh --rm` 只删 `redroid-数字`，`ALL=1` 时连其他 `redroid-*` 一起删
- 安装包重新生成（v0.10.0）

没法在云端测试、需要你在 Windows 上验证（**第 10 版请重点测**）：
- **5.1 Houdini 上的 Chrome 159**：在管理界面“浏览器”页、`amctl browser open --browser chrome --serials 127.0.0.1:5556`、一控多“多台一起打开网址”三处各试一次，都应显示“没打开：……进程退出了”，`amctl` 返回 1；Chrome 137 的台应显示“已确认稳定运行 21 秒”（Houdini 18 秒加复查 3 秒）
- **常用应用**：点“常用应用……”选 Chrome 137 和 QQ音乐，装完看桌面第一屏有没有出现图标；再“启动实例”一次，日志应显示“已装过”
- **WebGL1 兼容模式**：重新“启动实例”后，`amctl webgl status` 三台都是“开”；在三台上从直播间正常入口打开“小小仙域”，看能不能加载
- **示例脚本耗时**：Houdini 上重跑 `example_browser.py --param browser=chrome`（5556 装 159）和三台 `example_music.py`，记一下总耗时，和第 9 版的 191.8 秒、361 秒比；5558 再遇到“马上升级”时应自动点“取消”
- **看护**：跑 1 小时，三台的指标行时间应该一样、每 30 秒一行
- 以前就没测的：安装时的旧目录提醒、6.6 选“是”换内核、卸载、自动装 WSL 后重启续装、scrcpy 自动下载、Chrome 分包版、QQ音乐登录后播放、Windows 重启后再启动
