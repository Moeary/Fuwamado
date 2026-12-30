# 开发

环境由 [Pixi](https://pixi.sh) 0.86 或更高版本管理，命令一律用 `pixi run`。结构与约定见 [CLAUDE.md](../CLAUDE.md)。

默认环境按平台选择 `flet-anim==0.9.0`。Windows x64、Linux x64 / ARM64 和 macOS 26 Apple Silicon / Intel 使用集成包，含五套 Spine 运行时、Cubism 运行时和 Lumi。首次安装依赖后，打开标准模型无需编译。Linux ARM64 的 Cubism Core 来自上游实验版。请先阅读[第三方声明](THIRD_PARTY_NOTICES.md)。

```sh
pixi install --locked    # 选择平台包，复用 pixi.lock
pixi run native          # 编译转换器，补齐缺少的 Spine 运行时
pixi run samples         # 可选，通用包可用此命令下载示例 Lumi
pixi run start           # 启动；加 -- --open 路径 直接打开模型
pixi run test            # 测试；加名称片段只跑一部分
pixi run -e web test web # 另含服务端地址的测试
pixi run check           # 静态检查
pixi run doctor          # 检查各渲染后端
pixi run models          # 收集公开示例模型到 .models，部分测试会用到；加 spine 或 live2d 只取一种
pixi run cli 包 目录      # 命令行解包 LPK / WPK；加 -c config.json
```

外部示例模型各有自己的使用条款，不随仓库或成品分发。macOS 14 至 15 可单独选用通用包环境，执行 `pixi run -e legacy native`、`pixi run -e legacy samples`、`pixi run -e legacy start`。网页开发对应 `legacy-web`。在新版 Mac 上模拟旧环境时，以实际安装的 wheel 为准。

### 与 FletAnim 联调

两个仓库并排放在同一目录。FletAnim 提供通用播放器和渲染接口，工作台的编辑器、文件格式、命令搜索和音视频工具都在 Fuwamado。普通 `start`、`test` 和打包使用锁定的 `flet-anim==0.9.0`。以下命令都在 Fuwamado 运行。

```sh
pixi run --locked studio-native                 # 仅需构建一次，桥接源码更新后重建
pixi run --locked studio-live2d --sdk /path/to/CubismSdkForNative-5-r.5.zip   # 可选，需本人接受协议
pixi run --locked studio                        # 等价于 local-anim start
pixi run --locked local-anim --repo /path/to/FletAnim test test_ui
pixi run --locked check
pixi run --locked -e web test                   # 锁定版，含服务端测试
pixi run --locked -e web local-anim test        # 本地源码，同一组测试
```

`scripts/tools/local_anim.py` 只为本次进程与渲染子进程设置 `PYTHONPATH`。配套的五个 Spine 桥接库在 `.native/paired/<源码指纹>/abi2`，与常规构建分开。已有完整源码缓存时可以用 `pixi run --locked studio-native --offline --jobs 6`。配套库齐备且没有指定 `FLET_SPINE_HOME` 时，启动输出会包含 `Local Spine`。否则仍可使用常规库，扩展能力以运行时上报的 `seek_overlays`、`local_pose` 为准。

Live2D 联调库独立构建到 `.native/paired/cubism-<源码指纹>`，启动时显示 `Local Live2D`。指定了 `FLET_ANIM_LIVE2D_HOME` 时优先使用指定目录。桥接库支持 `reset_dynamics` 时，反复定位会清空旧动作的计时、呼吸相位和物理积分状态。仅在本人授权的环境构建、使用，切勿把 SDK、Core 或构建目录提交到仓库。

用本地模型依次做实窗验收，运行中保持窗口可见。每条命令都可加 `--compact`。需要保留截图时用 `FUWAMADO_SHOTS` 指定一个新目录，同名文件不会被覆盖。

```sh
pixi run --locked live2d-test
pixi run --locked spine-test --compact
pixi run --locked workbench-test               # 需要支持壁纸层的桌面会话，结束后收回测试模型
pixi run --locked workbench-test --compact
pixi run --locked library-test                 # 需要支持壁纸层的桌面会话，使用隔离数据目录
pixi run --locked library-test --compact
pixi run --locked resident-test                # 使用真实托盘，需有可用的图形桌面
pixi run --locked resident-test --compact
pixi run --locked local-anim library-test      # 用同级 FletAnim 源码再查库与布局恢复
pixi run --locked local-anim live2d-test --compact
pixi run --locked local-anim spine-test
pixi run --locked -e web image-test             # 本机 Chrome，也可用 --channel msedge
```

`workbench-test` 使用随包的 Lumi，打开真实窗口，检查不同动作的双角色站位、切换标签时的播放位置、未填完的字段、循环预览、跨断点缩放、快速重入、工具返回和独立桌面播放器。转换器可用时还检查后台转换和预览新结果。本机已有可用的 Haru 时会再放置一个 Live2D 模型。普通无界面检查可运行 `pixi run --locked -e web test test_workbench test_desktop test_android_apk`。

工作台由 `app/ui/routes.py` 决定当前版本的入口。编排页依附于当前查看或编辑舞台，保留原播放器。命令行可用 `pixi run --locked start --route tools` 或 `pixi run --locked start --route arrange --open 模型路径`。网页构建后可用 `pixi run --locked -e web python scripts/tools/web_smoke.py --workbench` 测试手机布局，另加 `--desktop` 检查宽屏，`--server` 改测本地服务。

`library-test` 通过两个进程验证复制、原文件不可用时播放、位置图、多套布局、动作与编排记忆。宽屏从设置创建的备份启动，窄屏搬迁整个数据目录后启动。有 Haru 时会同时检查两种引擎。详见[资源库与备份](library.md)。

```sh
pixi run --locked -e web test test_library_storage test_model_memory test_desktop
pixi run --locked -e web python scripts/tools/web_smoke.py --library --workbench --desktop
pixi run --locked -e web python scripts/tools/web_smoke.py --library --workbench --webkit --android
```

静态站点同时使用 `--library` 和 `--workbench` 时，测试会导入 ZIP、编辑别名和标签、编排角色与动作，然后断网重载，确认已经保存的片段和播放位置。桌面视口还会核对两名角色的画面。

`resident-test` 在隔离目录中播放 Lumi，检查关闭主窗口后继续绘制、再次启动唤回和托盘故障时恢复主窗口。仅终止测试自身的托盘子进程。登录项的单元测试使用临时文件和模拟注册表，不会修改当前账户的启动项。

新建数据表或升级资源库时，同时更新 `app/core/library_schema.py`、旧数据库迁移测试和备份恢复测试。编排和桌面布局按库内模型编号关联，移动链接目录时要保留该编号。使用浏览器版时，写事务结束后通知持久化层同步。

`spine-test` 需要 `.models/spine/3.8/spineboy/spineboy-pro.json` 与可用的 Spine 运行时。它会检查播放、混合、IK 与约束、骨架和网格、序列帧、图集重排、姿态保存以及回到预览的状态。测试还用临时色块从零生成一个骨架，重新打开并检查权重。两种模型共用 `check_stage.py`，覆盖点击规则、镜头、参考图、时间线、重定向、布景、动作串联、批量导出和逐帧对照。

`image-test` 使用合成帧，交给浏览器解码 GIF、WebP、APNG，检查循环次数、透明区域、重复帧、时长与尾帧。它和服务端测试都可在没有模型的情况下运行。图集与视频还有独立测试。视频编码检查按本机 FFmpeg 支持的编码器执行。

有本地运行时和示例模型时，`test_sources` 会用 Haru 对比指定起点的预览帧与 PNG 序列首帧，并分别验证保留、释放手调参数。`test_editor` 覆盖镜像点选、关键帧撤销、物理预热和当前姿态导出。`test_ui` 检查紧凑窗口、原始渲染尺寸和输入校验。

导出预览与文件共用渲染路径。`animation_render.export` 和 `export_poses` 接收 `target=None` 时默认返回处理过背景、裁切与视频尺寸规则的首帧。指定 `Inspection(index, replay)` 可检查某一输出帧，并在返回前关闭渲染器。测试还覆盖了预览中途返回、保存后重开、自定义动作定位和恢复点中的有效手调参数。

试播用 `options.sample_clip()` 生成独立参数，`target=None` 配合 `on_frame` 回调接收采样画面。客户端循环播放内存中的透明 WebP。试播最长 4 秒、最多 60 帧，原始像素约 24 MiB 以内。单帧仍按原始目标尺寸检查。实窗测试会从试播直接导出，再解码核对原定尺寸与播放时长。

`live2d-test` 需要已安装的 Live2D 运行时和本地 `.models/live2d/Haru/Haru.model3.json`，不会下载模型或安装 SDK。它打开独立测试窗口，走完预览、逐帧定位、编辑、PNG 裁切、无损 WebP 导出、打帧、撤销、重做和切回预览的流程。随后保存并重开一个带单键、贝塞尔和阶梯曲线的模型，直接用 SDK 对照 13 个位置、3 项参数。加上 `--compact` 检查窄窗口。请逐个运行并保持窗口可见。测试使用临时数据目录，结束后自动清理。

运行时按模型、参数、部件透明度的顺序读取曲线。单键轨道在模型中写成恒定线段，原时间与数值按类别留在工程的 `single_keys`、`single_part_keys` 和 `single_model_keys` 中。外部工具改动线段后以实际动作文件为准。受限贝塞尔使用等分时间，启用自由控制柄时会把其余曲线原来隐含的时间坐标写明。前台与后台导出使用相同的转换，原始动作文件保持不变。

## Live2D

标准桌面版直接加载集成包的 Core 与 Framework 桥接库。只在通用包环境自行编译时需要 CMake、C++ 编译器和 [Cubism SDK for Native](https://www.live2d.com/en/sdk/download/native/)。确认许可后可指定本地 SDK。

```sh
pixi run -e legacy native-live2d --sdk 路径/CubismSdkForNative.zip
```

源码调试可设置 `FLET_ANIM_LIVE2D_HOME`、`FLET_ANIM_CUBISM_CORE`、`FLET_SPINE_HOME`。编译标准包时请清掉这些覆盖项。CI 验证运行时初始化，依赖外部模型的用例在本机补测。试验性 Web 桥接库另见[网页端说明](web.md)。

## 打包

```sh
pixi run --locked native converter  # 首次打包前运行
pixi run --locked build             # 当前平台的标准包，产物在 dist/
pixi run --locked build --slim      # 单独生成 -slim.zip，保留 Spine 与桌面播放
pixi run --locked build --deb       # 在 Ubuntu 另生成 .deb，支持与 --slim、--no-zip 组合
pixi run --locked build --macos-arch x86_64 --no-smoke  # 在 Apple Silicon 上生成 Intel Mac 包
pixi run --locked build --smoke-wallpaper --smoke-resident --smoke-live2d .models/live2d/Haru/Haru.model3.json
```

需要 Flutter（首次自动下载）。macOS 需要 Xcode 26 以上，Windows 需要 Visual Studio 的 C++ 工具，Linux 所需的包见 `.github/actions/prepare/action.yml`。

`anim_package.py` 从已安装的平台包核对文件记录和 CPU，按清单复制运行时、来源、许可与 Lumi。Flet 的嵌入式 Python 层只安装固定哈希的通用包，避免重复携带原生文件。标准版还包含手机访问服务和本地字体。精简版排除 Cubism 与手机服务，遇到不完整的集成包时不会自动改用开发机上的 SDK。两个版本分别保存在 `build/flet-out/<平台>` 和 `build/flet-out/<平台>-slim`。

打包检查会启动成品、实际播放 Lumi、打开浮窗、转换模型、编辑副本并启动 PSD 与 MCP 子进程。标准版另检查 Cubism 和仅监听回环地址的手机服务。可选的 `--smoke-wallpaper` 需要真实桌面会话，裸 Xvfb 需另启支持桌面图层的窗口管理器。与 `--smoke-live2d` 合用可检查两种模型同时播放，指定的模型只用于测试。macOS 使用临时签名，未经公证，Windows 未签名。

`--smoke-resident` 需要能接收图标的系统托盘，在成品里核对关闭、继续出帧、唤回与退出。Ubuntu X11 的虚拟显示可在 Openbox、xcompmgr 之外启动 trayer，命令见 [CI 环境准备](../.github/actions/prepare/action.yml)。Linux 桌面已有托盘时无需再启动 trayer。没有可用托盘时应检查应用的退出回退，不能把这种环境用作成功常驻的验收。

### Mac 交叉构建

默认按本机架构生成。指定 `--macos-arch x86_64` 或 `--macos-arch arm64` 切换目标时，脚本从 `pixi.lock` 找到另一套运行时并核对 SHA-256，单独编译对应架构的转换器。成品位于 `build/flet-out/macos-<架构>`，精简版另带 `-slim`。两个架构不共用编译出的运行时文件。命令一次构建一个架构。

开发环境按照上游 wheel 的 macOS 26 标签解析依赖。打包时根据实际随附的动态库设置部署目标，标准版为 15.7（Cubism Core），精简版为 14.0。构建脚本在签名前将目标传给 Xcode，随后核对 `Info.plist`、主程序和各原生库。此检查只验证二进制声明，发布前还应在目标系统上运行成品。

主机无法运行目标架构时可用 `--no-smoke`。该选项仍校验包内文件、主程序、框架、原生库的目标架构、最低系统版本和签名，实际启动与壁纸播放需另在目标系统验收。CI 的两个 Mac 任务各自原生构建并启动成品。

在同一台 Mac 上共用 Pub 缓存时，请依次构建标准版、精简版与不同 CPU 架构。当前版本的 `serious_python_darwin` 会把应用与依赖同步到插件的共享目录。即使 Flet 的输出目录不同，并行构建也可能让不同版本的资源相互覆盖。

### Windows x64

在 Windows 上执行 `pixi run --locked build` 可得到与 CI 相同的原生版。另有实验性的便携构建，可在 Ubuntu 使用 CMake、uv 和 MinGW-w64 交叉编译。系统需提供 `g++-mingw-w64-x86-64-posix`、`gcc-mingw-w64-x86-64-posix` 和 `binutils-mingw-w64-x86-64`。

```sh
pixi run --locked python scripts/tools/windows_portable.py
pixi run --locked python scripts/tools/windows_portable.py --slim
```

工作目录为 `build/windows-portable`。文件名带有 `Windows-standalone-amd64`，解压整个 ZIP 后双击 `Fuwamado.exe`。启动器使用相邻的隔离 Python 和官方 Flet 客户端。脚本核对下载摘要、运行时清单及二进制架构。发布前应在 Windows 实机验证标准版的两种模型、精简版的 Lumi、中文路径、手机连接以及资源管理器下的壁纸层。

便携版的 Flet 时区插件依赖系统 `icu.dll`，请使用 Windows 10 1903 或更高版本。旧系统缺少该组件时，客户端可能在主窗口出现前退出。详见 [Microsoft 对 Windows ICU 版本的说明](https://learn.microsoft.com/en-us/windows/win32/intl/international-components-for-unicode--icu-#version-1903-may-2019-update)。

### Ubuntu 安装包

在 Ubuntu 24.04 上用系统安装器打开对应架构的 `.deb`，也可以在下载目录执行下面的命令。x64 电脑用 `amd64`，ARM64 电脑用 `arm64`。

```sh
sudo apt install ./Fuwamado-Linux-amd64-v0.3.0.deb
fuwamado
```

安装时由系统处理 GTK 3、EGL、OpenGL、Zenity、xdg-utils 和 gtk-layer-shell 等依赖。需要带图形加速或 Mesa 软件渲染的图形桌面。便携 ZIP 需事先装好这些依赖，解压后保留整个目录，运行 `./Fuwamado`。Wayland 壁纸层还取决于合成器是否支持 layer-shell。

安装包推荐 `fonts-noto-cjk` 以完整显示中文和日文。使用便携版或跳过推荐包安装时，如果文字显示为方框，请安装这套字体并重启应用。

`scripts/tools/linux_deb.py` 以通过检查的应用目录为输入，比对 ELF 架构，用 `dpkg-deb` 在普通账号下打包。标准版 `fuwamado` 和精简版 `fuwamado-slim` 共用 `/opt/fuwamado`、`/usr/bin/fuwamado` 和应用菜单入口，一次装其中一种。模型库放在用户数据目录。安装包不运行自定义安装脚本。

## Android 离线版与壁纸模型包

离线编辑器复用静态浏览器版。在已有 WebAssembly 运行时、JDK 17 和 Android SDK 35 的环境运行 `pixi run --locked -e web build-android` 生成基础测试 APK。加 `--wallpaper ../FletAnim` 会另行集成原生的 Live2D 与 Spine 壁纸播放器。详细依赖和验收步骤见 [Android 说明](../android/README.md)。离线编辑支持 Spine，编辑 Live2D 时用手机浏览器连接标准桌面版。

`app/core/android_model.py` 以 FletAnim 0.9.0 的 [ModelArchive](https://github.com/Moeary/flet-anim/blob/v0.9.0/android/wallpaper/src/dev/fletanim/wallpaper/ModelArchive.java) 为准，从临时副本提取所需文件。Spine 将选中动作写为 `idle`，Live2D 将动作放入 `Idle` 组，并复用桌面桥接库对动作、物理和姿势 JSON 的处理。升级 flet-anim 时请复核压缩包、读取次数、像素限制和 Cubism 的数值格式。

```sh
pixi run --locked test android
pixi run --locked -e web python scripts/tools/web_smoke.py --android
pixi run --locked -e web python scripts/tools/web_smoke.py --server --android
```

第二条命令需要已生成的网站。浏览器版和服务端版都应能实际下载仅有一个动作的 ZIP。再将自己的 Live2D 和 Spine 模型分别导入 Android 播放器，确认主屏上的动作确实更新。先按 [FletAnim 构建说明](https://github.com/Moeary/flet-anim/tree/v0.9.0/android/wallpaper#从仓库构建) 在对应版本的仓库内生成通用 APK。Fuwamado 壁纸版复用其中的原生库，单独编译预览页和系统服务。升级上游版本时复核 `scripts/tools/android_wallpaper.py` 中的源码摘要和预览页接口。

## CI 与发版

- `Tests` 在 Windows x64、macOS arm64 / x64、Ubuntu x64 / ARM64 上检查平台包并跑测试，网页任务使用 Chrome 检查触屏操作、旋转、离线重开、服务端登录与 Android 模型包下载。只改文档时不运行。
- `Build` 在推送版本标签时打包标准桌面版与静态网站。发布任务核对版本、更新说明和同一提交的测试结果，检查五个桌面 ZIP、两个 DEB 和一个网页 ZIP，再创建带校验清单的 GitHub Release **草稿**。Linux 在 Xvfb、Openbox、xcompmgr 和 trayer 上检查壁纸层与关窗续播，并检查 DEB 的菜单入口。
- 手动运行 `Build` 只生成工作流附件。勾选 `slim` 可构建精简桌面版，勾选 `android` 可另取测试签名的离线 APK。

## Android 签名与发布

将 `app/version.py` 与 `pixi.toml` 设为同一版本，更新下载链接与 `docs/releases/v<版本>.md`，推送 `main`。确认 `Tests` 通过后，在该提交上创建并推送带注释的版本标签。等待 `Build` 创建草稿，签名完成前请保持草稿私有。

### 签名配置

`Sign Android` 只接受版本标签。GitHub 的 `android-release` 环境只允许标签 `v*.*.*`，其中保存两个 Actions Secrets。只有调用 `apksigner` 的步骤读取它们。

| 名称 | 内容 |
| --- | --- |
| `FUWAMADO_ANDROID_KEYSTORE_B64` | Base64 编码的 PKCS#12 发布密钥库，别名 `fuwamado-release` |
| `FUWAMADO_ANDROID_KEYSTORE_PASSWORD` | 密钥库密码 |

发布人本机的 `.env` 采用相同变量名，文件只允许本人读写。请将其视为私钥，单独安全备份，不要提交、打印或上传为工作流附件。保持已有证书不变，签名流程会核对[公开的证书指纹](../android/README.md#安装与签名)。普通开发和测试不需要这些变量。

### 发布步骤

使用与标签一致的干净源码和[匹配的 FletAnim 壁纸构建](../android/README.md#构建)。本机准备两个未签名 APK，保留 FletAnim 的 SDK、开发密钥和测试素材在本地。以下示例在项目根目录执行，需已登录 `gh`。

```sh
set -eu
tag=v0.3.0
test "$(git rev-parse HEAD)" = "$(git rev-parse "$tag^{commit}")"
test "$(gh release view "$tag" --json isDraft --jq .isDraft)" = true
pixi run --locked -e web build-android --unsigned
pixi run --locked -e web build-android --unsigned --reuse-site --wallpaper ../FletAnim
base="dist/Fuwamado-Android-$tag-unsigned.apk"
wall="dist/Fuwamado-Android-$tag-wallpaper-unsigned.apk"
pixi run --locked -e web python scripts/tools/check_android_ui.py "$base" "$wall"
gh release upload "$tag" "$base" "$wall"
gh workflow run sign-android.yml --ref "$tag" \
  -f basic_sha256="$(cut -d' ' -f1 "$base.sha256")" \
  -f wallpaper_sha256="$(cut -d' ' -f1 "$wall.sha256")"
```

工作流核对来源摘要、应用标识、版本号和架构，再使用 GitHub Secrets 签名。通过证书与对齐检查后，工作流更新草稿，移除未签名文件，生成涵盖十个成品的 `SHA256SUMS.txt`。若流程中断，请先核对草稿资产，再补齐缺失文件重试。

等 `Sign Android` 成功后，将草稿下载到一个空目录。确认清单只有十个成品，目录中没有调试包或未签名包，校验全部通过并完成试用，再发布为最新版。

```sh
check=$(mktemp -d)
gh release download "$tag" -D "$check"
(cd "$check" && shasum -a 256 -c SHA256SUMS.txt)
gh release edit "$tag" --draft=false --prerelease=false --latest
```
