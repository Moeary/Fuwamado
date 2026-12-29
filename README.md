<p align="center">
  <img src="docs/fuwamado_logo.png" width="216" alt="Fuwamado 2D Animation Studio">
</p>

<h1 align="center">Fuwamado · 浮窗</h1>

<p align="center">
  让 Live2D 和 Spine 角色在桌面上实时播放，也可以为它们编排动作、制作透明动画。
</p>

<p align="center">
  <a href="#下载"><strong>下载 v0.2.0</strong></a> ·
  <a href="#试播-lumi">试播 Lumi</a> ·
  <a href="#桌面播放">桌面播放</a> ·
  <a href="docs/studio.md">编辑手册</a> ·
  <a href="docs/library.md">备份与迁移</a> ·
  <a href="docs/releases/v0.2.0.md">更新说明</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/cast-dark.png">
    <img src="docs/screenshots/cast-light.png" width="940" alt="多角色编排页。两只 Lumi 分别待机和挥手，右侧选择动作，下方时间轴显示站位关键帧。">
  </picture>
</p>

## 下载

**标准桌面版已内置 Live2D 和 Spine 运行时。** 解压或安装后即可试播内置角色 Lumi，无需另装 Python、SDK 或编译器。界面支持简体中文、English 和日本語。

下载前请阅读[第三方声明](docs/THIRD_PARTY_NOTICES.md)。下载、安装或使用含运行时的版本，即表示用户和开发者接受相应组件的协议。

| 平台 | v0.2.0 下载 | 如何启动 |
| --- | --- | --- |
| Windows | [x64 ZIP][windows] | 完整解压，打开 `Fuwamado.exe`。程序未签名 |
| macOS 15.7 及以上 | [Apple Silicon][mac-arm] · [Intel][mac-intel] | 解压后打开 `Fuwamado.app`。应用未经 Apple 公证 |
| Ubuntu 24.04 | [x64 DEB][deb-x64] · [ARM64 DEB][deb-arm] | 用系统安装器打开，在应用菜单中启动 |
| Linux 便携版 | [x64 ZIP][linux-x64] · [ARM64 ZIP][linux-arm] | 解压后运行 `./Fuwamado`。按 Ubuntu 24.04 构建，见[系统依赖](docs/development.md#ubuntu-安装包) |
| 静态网站 | [Web ZIP][web] | 解压到[网站根目录](docs/web.md#浏览器版)，在浏览器本地运行 Spine |

[全部发行文件](https://github.com/Moeary/Fuwamado/releases/tag/v0.2.0) · [SHA-256 校验值][checksums] · [手机与平板](#手机与平板) · [精简版构建](docs/development.md#打包)

Linux ARM64 的 Cubism Core 为实验版。精简构建保留 Spine、Lumi 和桌面播放，省去 Cubism 与手机连接。**从 v0.1.x 升级**时，建议先退出旧版并[备份整个数据目录](docs/library.md#旧版升级)，再打开新版。

## 试播 Lumi

1. 在「资源库」点「试播 Lumi」，进入「舞台 → 看」。从动作列表选择 `wave`，Lumi 就会挥手。
2. 想让它陪在桌面上，点「放到壁纸层」。想制作下面的动图，点「编排」，选一个示例试试。
3. 打开对应的 JSON 文件页，点击右上角的下载按钮保存原文件。按表中的路径载入，点播放，再用「预览与导出」保存成透明 WebP。

| 多角色 · 3.2 秒 | 动作串联 · 3.7 秒 |
| :---: | :---: |
| ![两只 Lumi，一只待机，另一只挥手两次](docs/examples/Lumi-duet.webp) | ![Lumi 从待机过渡到挥手，再回到待机](docs/examples/Lumi-hello.webp) |
| [Lumi-duet.cast.json](docs/examples/Lumi-duet.cast.json) | [Lumi-hello.montage.json](docs/examples/Lumi-hello.montage.json) |
| 「多角色 → 打开舞台清单」 | 「动作串联 → 载入串联清单」 |

两段动图都由 Fuwamado 从上面的清单导出。可在画面上拖动角色，或在时间轴上改片段和转场。清单只保存编排，换成自己的模型时请一并保留原始素材。详见[编排手册](docs/studio.md#编排)。

## 桌面播放

**壁纸层**把角色放在系统壁纸上方、普通应用下方。鼠标可以穿过角色操作桌面。退出 Fuwamado 后角色随即收回，系统壁纸保持原样。

- 在「舞台 → 看 → 更多」还可以选择**普通窗口**或**置顶浮窗**。浮窗支持拖动、滚轮缩放和点击互动。
- 在「桌面」点「添加模型」，最多同时放置 **6 个角色**。在位置图上拖动角色，分别设置图层、大小、透明度、动作和速度。
- 点「保存布局」记住位置与动作。可以另存多套布局。勾选「启动时恢复」后，下次打开 Fuwamado 会恢复所选布局，默认关闭。

<details>
<summary>查看桌面布局和窄屏编排界面</summary>

<p align="center">
  <img src="docs/screenshots/layout.png" width="70%" alt="桌面位置图中分别放置蓝色和粉色 Lumi">
  <img src="docs/screenshots/sequence-compact.png" width="28%" alt="窄屏的动作串联页，预览下方可调整片段起止与转场">
</p>

</details>

壁纸层在 Windows 上需要资源管理器桌面。Linux 的 X11 环境需要支持桌面窗口和透明合成，Wayland 环境需要 `libgtk-layer-shell` 及支持 layer-shell 的合成器。[查看桌面实拍与兼容性说明](docs/studio.md#桌面播放)

## 导入自己的模型

可打开 Live2D Cubism 3–5、Spine 3.5–4.3、文件夹、图片，以及 ZIP、LPK、WPK 等资源包。打开模型时请保留贴图、图集、动作文件和原有目录结构。

| 在资源库中选择 | 适合什么情况 | 文件在哪里 |
| --- | --- | --- |
| 添加文件夹 | 已经整理过，或还要用其他软件编辑 | 读取原文件，记录文件夹位置和模型相对路径 |
| 复制文件入库 / 复制文件夹入库 | 打算移走下载包、拔掉移动硬盘，或以后要换机 | 将模型与引用的资源复制到库内 `vault/`，相同内容可复用 |
| 打开文件 | 临时试播，比较不同版本 | 保持原位置。喜欢的话可在舞台选「复制当前模型入库」 |

资源库可以按别名、标签和原名搜索，并记住每个模型的播放设置。`library.db` 保存收藏、模型资料、编排草稿和桌面布局，`config.json` 保存全局偏好。[本机备份](docs/library.md#备份和换机)包含库内副本，**外部链接的模型和编辑工程需单独备份**。

## 编辑与导出

在舞台用「看 / 改」切换预览与编辑。编辑在副本上进行，想下次接着改，请用「保存工程副本」。按 `Ctrl+Shift+P`（macOS 用 `⌘⇧P`）可搜索工具、模型对象，或输入 `30f`、`1.2s` 跳到指定位置。

| 想做的事 | 从这里开始 |
| --- | --- |
| 给角色做动作 | [多轨关键帧与曲线](docs/studio.md#关键帧动作与重用)、镜头、洋葱皮、拖动录制、[CSV / TSV 表演数据](docs/studio.md#表演数据表) |
| 调整 Live2D | [表情、口型、物理与姿势](docs/studio.md#live2d)，编辑动作、部件、调色与 PSD。保留现有 `.moc3` 的网格与绑定 |
| 修改 Spine | [从图层或序列帧新建模型](docs/studio.md#spine)，编辑骨骼、IK、插槽、网格和权重，重排图集。3.5–3.7 会转换为 3.8 副本，部分 4.3 测试版可能有差异 |
| 制作表情包或视频 | [逐帧预览与批量导出](docs/studio.md#保存与交付)。透明动图可选 WebP / APNG，视频可选 MP4、WebM 或 ProRes 4444 MOV，也支持 GIF、PNG 序列与精灵图集 |
| 处理素材 | [工具页](docs/studio.md#工具)可解包资源、转换 Spine 版本、回写 PSD 和制作 ViewerEX 换装工程。桌面版还可查看本机 Steam 创意工坊内容 |

视频导出需要 FFmpeg，桌面声音试听需要 ffplay，RAR / 7Z 解包需要 7-Zip 或 bsdtar，Unity 解包需要 AssetStudioModCLI。请只处理自己有权使用的素材。

## 手机与平板

- **用手机操作 Live2D 或 Spine**。手机和电脑连入同一可信局域网。在标准桌面版「设置 → 通用 → 桌面播放 → 连接手机」开启连接，用手机扫码。模型上传到电脑上独立的手机资源库，由电脑渲染。连接使用明文 HTTP，请保管好二维码，用完停止连接。[连接说明](docs/web.md#手机与平板)
- **在浏览器本地使用 Spine**。打开已部署的静态网站，文件留在浏览器内。首次加载并完成缓存后，可在支持的浏览器中离线重开。[网页版本对比](docs/web.md)
- **在 Android 主屏播放**。可[自行构建 Android 试用版](android/README.md)。离线编辑器支持 Spine，壁纸版还能在手机本地播放 Live2D 和 Spine。可从舞台导出「Android 壁纸模型 ZIP」传给手机。[动态壁纸图解](docs/studio.md#android-动态壁纸)有完整步骤。测试签名 APK 不随本次发行提供。

## 从源码运行

使用 [Pixi](https://pixi.sh) 0.86 或更高版本。默认环境自动选择 flet-anim 0.9.0 平台包。旧版 Spine 转换和桌面打包另需 C++ 编译器。macOS 源码环境默认使用 26 及以上版本，较旧的系统见[兼容环境](docs/development.md)。

```sh
git clone https://github.com/Moeary/Fuwamado.git
cd Fuwamado
pixi run --locked start
```

需要转换旧版 Spine 时先运行 `pixi run --locked native converter`。

[开发、测试与打包](docs/development.md) · [与 FletAnim 联调](docs/development.md#与-fletanim-联调) · [报告问题](https://github.com/Moeary/Fuwamado/issues)

Fuwamado 使用 [Flet](https://flet.dev) 和 [flet-anim](https://github.com/Moeary/flet-anim) 构建，核心代码移植自 [LpkUnpackerGUI](https://github.com/Moeary/LpkUnpackerGUI) 的 `dev` 分支。

## 许可

项目自身的代码尚未选定许可证。第三方组件与模型各自适用其许可，详见[第三方声明](docs/THIRD_PARTY_NOTICES.md)。

- 内置的 Spine 版本转换器采用 PolyForm Noncommercial 1.0.0，**不得用于商业用途**。Spine Runtimes 的使用者须持有自己的 [Spine Editor 许可](https://esotericsoftware.com/spine-runtimes-license)。
- 标准桌面版和 Android 壁纸版附带 Live2D 运行时与许可。精简桌面版、静态网站和 Android 基础版不含 Cubism Core。
- 示例角色 Lumi 来自 flet-anim，采用 Apache-2.0。LPK 解包代码源自 [ihopenot/LpkUnpacker](https://github.com/ihopenot/LpkUnpacker)，原项目未声明许可证。
- Fuwamado 与 Live2D Inc.、Esoteric Software、Unity Technologies 和 Live2DViewerEX 均无从属关系。

[windows]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-Windows-amd64-v0.2.0.zip
[mac-arm]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-macOS-arm64-v0.2.0.zip
[mac-intel]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-macOS-amd64-v0.2.0.zip
[deb-x64]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-Linux-amd64-v0.2.0.deb
[deb-arm]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-Linux-arm64-v0.2.0.deb
[linux-x64]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-Linux-amd64-v0.2.0.zip
[linux-arm]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-Linux-arm64-v0.2.0.zip
[web]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/Fuwamado-Web-v0.2.0.zip
[checksums]: https://github.com/Moeary/Fuwamado/releases/download/v0.2.0/SHA256SUMS.txt
