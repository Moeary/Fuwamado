<p align="center">
  <img src="docs/fuwamado_logo.png" width="180" alt="Fuwamado 2D Animation Studio">
</p>

<h1 align="center">Fuwamado · 浮窗</h1>

<p align="center">
  让 Live2D 和 Spine 角色在电脑桌面和 Android 主屏上实时播放。<br>
  也可以编排动作、编辑模型，把喜欢的片段做成透明动图。
</p>

<p align="center">
  <a href="#下载"><strong>下载 v0.3.0</strong></a> ·
  <a href="#试播-lumi">试播 Lumi</a> ·
  <a href="#桌面播放">桌面常驻</a> ·
  <a href="#android-动态壁纸">Android 动态壁纸</a> ·
  <a href="docs/studio.md">编辑手册</a> ·
  <a href="docs/releases/v0.3.0.md">更新说明</a>
</p>

<p align="center">
  <img src="docs/screenshots/desktop-queue.png" width="69%" alt="电脑上的桌面播放页。Lumi 在壁纸层按顺序播放动作，可拖动站位并保存布局。">
  <img src="docs/screenshots/android-home.png" width="26%" alt="Android 主屏上的 Lumi 在应用图标后实时播放">
</p>

## 下载

**第一次用，选自己的系统下载一个包即可。** 标准桌面版内置 Live2D 和 Spine 运行时，手机上想设动态壁纸就选 Android 壁纸版。两端都有示例角色 Lumi，无需另装 Python 或 SDK。界面支持简体中文、English 和日本語。

下载前请阅读[第三方声明](docs/THIRD_PARTY_NOTICES.md)。下载、安装或使用含运行时的版本，即表示用户和开发者接受相应组件的协议。

| 平台 | v0.3.0 安装包 | 安装与启动 |
| --- | --- | --- |
| Windows | [x64 ZIP][windows] | 完整解压，打开 `Fuwamado.exe`。程序未签名 |
| macOS 15.7 及以上 | [Apple Silicon][mac-arm] · [Intel][mac-intel] | 解压后打开 `Fuwamado.app`。应用未经 Apple 公证 |
| Ubuntu 24.04 | [x64 DEB][deb-x64] · [ARM64 DEB][deb-arm] | 用系统安装器打开，在应用菜单中启动 |
| Linux 便携版 | [x64 ZIP][linux-x64] · [ARM64 ZIP][linux-arm] | 解压后运行 `./Fuwamado`。按 Ubuntu 24.04 构建，见[系统依赖](docs/development.md#ubuntu-安装包) |
| Android 9 及以上 | **[壁纸版 APK][android-wallpaper]** | 支持 ARM64 和 x86_64。含离线 Spine 编辑器及 Live2D / Spine 动态壁纸 |
| Android 9 及以上 | [基础版 APK][android] | 仅需离线查看和编辑 Spine 时选这个包 |
| 浏览器 | [静态网站 ZIP][web] | 解压到[网站根目录](docs/web.md#浏览器版)，在浏览器本地运行 Spine |

[全部发行文件][release] · [SHA-256 校验值][checksums] · [Android 签名与升级](android/README.md#安装与签名) · [精简桌面版构建](docs/development.md#打包)

> **升级前请备份。** 电脑上先[备份资源库](docs/library.md#备份和换机)，另存外部模型和编辑工程，完全退出旧版再替换。Android 两个安装包共用应用标识，只装一个。以前装过本地调试版的用户请先导出数据，正式版使用独立签名，无法直接覆盖调试版。

Linux ARM64 的 Cubism Core 为实验版。桌面精简构建保留 Spine、Lumi 和桌面播放，省去 Cubism 与手机连接。

## 试播 Lumi

1. 在「资源库」点「试播 Lumi」，进入「舞台 → 看」，选择 `wave` 让它挥手。
2. 想把它放在屏幕上，在电脑点「放到壁纸层」，在 Android 壁纸版点「预览动态壁纸」。
3. 想做动图，先从下表下载一份 JSON 原文件。在「舞台 → 编排」按表中路径打开它，点播放，再用「预览与导出」保存为透明 WebP。

| 多角色 · 3.2 秒 | 动作串联 · 3.7 秒 |
| :---: | :---: |
| ![两只 Lumi，一只待机，另一只挥手两次](docs/examples/Lumi-duet.webp) | ![Lumi 从待机过渡到挥手，再回到待机](docs/examples/Lumi-hello.webp) |
| [Lumi-duet.cast.json](docs/examples/Lumi-duet.cast.json) | [Lumi-hello.montage.json](docs/examples/Lumi-hello.montage.json) |
| 「多角色 → 打开舞台清单」 | 「动作串联 → 载入串联清单」 |

两段动图都由 Fuwamado 从上面的清单导出。可在画面上拖动角色，或在时间轴上改片段和转场。清单只保存编排，换成自己的模型时请一并保留原始素材。详见[编排手册](docs/studio.md#编排)。

<details>
<summary>查看多角色编排与窄屏动作串联界面</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/cast-dark.png">
    <img src="docs/screenshots/cast-light.png" width="69%" alt="两只 Lumi 分别待机和挥手，右侧选择动作，下方时间轴显示站位关键帧">
  </picture>
  <img src="docs/screenshots/sequence-compact.png" width="26%" alt="窄屏编排页，预览下方可以调整片段起止与转场">
</p>

</details>

## 桌面播放

**壁纸层**把角色放在系统壁纸上方、普通应用下方。点击会穿过角色，桌面图标仍能使用。完全退出 Fuwamado 后角色收回，原来的系统壁纸保持不变。

| 想要的效果 | 在哪里设置 |
| --- | --- |
| 拖动角色、点击互动 | 在「舞台 → 看 → 更多」选择普通窗口或置顶浮窗 |
| 多个角色一起播放 | 在「桌面 → 添加模型」放置最多 6 个角色。拖动位置图分别调整站位、大小、透明度和图层 |
| 只循环一段，或轮流播几个动作 | 在舞台标记 A–B 区间再放到桌面。也能给每个角色单独选一次、循环、顺序或随机播放 |
| **关窗后继续播放** | 在「桌面 → 齿轮」开启「关闭主窗口后继续播放」。等菜单栏或托盘图标出现，再关主窗口 |
| 登录后自动恢复 | 先「保存布局」，再勾选「启动时恢复」和「登录时启动」。切换布局前会等新角色画出首帧，失败时保留原布局 |
| 临时隐藏或暂停 | 从菜单栏或托盘控制角色。可选全屏时暂停、电池供电时限制到 15 帧/秒 |

常驻后，再次打开应用即可找回主窗口。需要完全退出时，从菜单选「退出 Fuwamado」。启用全局显隐快捷键后，Mac 用 `Control + Option + H`，Windows 和 Linux X11 用 `Ctrl + Alt + H`。

<details>
<summary>查看多角色布局、常驻设置和系统要求</summary>

<p align="center">
  <img src="docs/screenshots/layout.png" width="69%" alt="桌面位置图中分别放置蓝色和粉色 Lumi">
  <img src="docs/screenshots/resident-compact.png" width="26%" alt="桌面常驻设置，已开启关闭主窗口后继续播放">
</p>

Windows 壁纸层需要资源管理器桌面。Linux X11 需要支持桌面窗口和透明合成。Wayland 需要 `libgtk-layer-shell` 及支持 layer-shell 的合成器，目前没有全局快捷键和全屏检测。没有可用托盘时，关闭窗口仍会退出。参见[壁纸层实拍](docs/studio.md#桌面播放)与[常驻手册](docs/studio.md#桌面常驻)。

</details>

## Android 动态壁纸

安装[壁纸版 APK][android-wallpaper]，手机可以独立播放，不用连接电脑。需要较新的 Android System WebView、WebGL 2 和支持动态壁纸的系统桌面。

1. 在「壁纸 → 打开壁纸播放器」试用 Lumi，或用「导入 ZIP」打开一个完整的 Live2D / Spine 模型包。
2. 在「播放设置」选择动作、速度、帧率和省电策略。点「设为动态壁纸」，在系统预览中确认。
3. 返回主屏看效果。主屏每次播放一个模型，离开编辑器后仍可继续播放。也能从电脑导出「Android 壁纸模型 ZIP」，传到手机后直接导入。

<p align="center">
  <img src="docs/screenshots/android-landscape.png" width="74%" alt="横屏壁纸预览。左侧播放 Lumi，右侧调整大小、高度和壁纸设置">
  <img src="docs/screenshots/android-motion.png" width="19%" alt="播放设置中选择挥手动作、倍速、帧率和省电">
</p>

完整 Live2D 和 Spine JSON 模型包可以选择动作。从舞台发送或导出的壁纸副本只含所选动作。离线编辑器支持 Spine，编辑 Live2D 请用桌面版或[手机扫码连接](#手机与平板)。[Android 使用与升级指南](android/README.md)

## 导入自己的模型

可打开 Live2D Cubism 3–5、Spine 3.5–4.3、文件夹、图片，以及 ZIP、LPK、WPK 等资源包。打开模型时请保留贴图、图集、动作文件和原有目录结构。

| 在资源库中选择 | 适合什么情况 | 文件在哪里 |
| --- | --- | --- |
| 添加文件夹 | 已经整理过，或还要用其他软件编辑 | 读取原文件，记录文件夹位置和模型相对路径 |
| 复制文件入库 / 复制文件夹入库 | 打算移走下载包、拔掉移动硬盘，或以后要换机 | 将模型与引用的资源复制到库内 `vault/`，相同内容可复用。复制时可将已有桌面布局改用库内副本 |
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

[windows]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Windows-amd64-v0.3.0.zip
[mac-arm]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-macOS-arm64-v0.3.0.zip
[mac-intel]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-macOS-amd64-v0.3.0.zip
[deb-x64]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Linux-amd64-v0.3.0.deb
[deb-arm]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Linux-arm64-v0.3.0.deb
[linux-x64]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Linux-amd64-v0.3.0.zip
[linux-arm]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Linux-arm64-v0.3.0.zip
[web]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Web-v0.3.0.zip
[android-wallpaper]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Android-v0.3.0-wallpaper.apk
[android]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/Fuwamado-Android-v0.3.0.apk
[release]: https://github.com/Moeary/Fuwamado/releases/tag/v0.3.0
[checksums]: https://github.com/Moeary/Fuwamado/releases/download/v0.3.0/SHA256SUMS.txt
