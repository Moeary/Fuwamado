# Fuwamado（浮窗）

![Fuwamado](docs/fuwamado_logo.png)

Live2D / Spine 资源工具：解包、预览、轻编辑、PSD 改图与贴图回写。用 [Flet](https://flet.dev) 和 [flet-anim](https://github.com/Moeary/flet-anim) 写成。
功能对应 [LpkUnpackerGUI](https://github.com/Moeary/LpkUnpackerGUI)，核心代码移植自它的 `dev` 分支。界面有简体中文、English、日本語。

![舞台](docs/screenshot.png)

## 下载

在 [Releases](https://github.com/Moeary/Fuwamado/releases) 取对应的 ZIP，解压到单独的文件夹后运行：

| 平台 | 文件 | 说明 |
| --- | --- | --- |
| Windows x86-64 | `Fuwamado-Windows-amd64-….zip` | 运行 `Fuwamado.exe`。没有代码签名，SmartScreen 可能提示，选“更多信息 → 仍要运行” |
| macOS 14 及以上，Apple Silicon | `Fuwamado-macOS-arm64-….zip` | 未经 Apple 公证，首次打开被拦下时，到“系统设置 → 隐私与安全性”选“仍要打开” |
| Linux x86-64 | `Fuwamado-Linux-amd64-….zip` | 在 Ubuntu 24.04 上构建；需要 GTK 3、libmpv 和 OpenGL |
| 任意静态网站 | `Fuwamado-Web-….zip` | 浏览器版，文件不上传，见[网页端说明](docs/web.md) |

各平台的安装包都由 CI 构建，并在 CI 上实际启动，播放、转换、编辑过一次 Spine 示例模型；人手试用目前只在 macOS 上做过，网页端用 Chrome 试过。
另有[服务端版](docs/web.md#服务端版)：Python 在自己的服务器上运行，用浏览器访问。

**播放 Live2D 需自行启用。** 安装包不含 Live2D 的任何文件：请从 [Live2D 官网](https://www.live2d.com/en/sdk/download/native/)下载 Cubism SDK for Native，
在“设置 → 运行时与程序”中点“启用”，本人阅读并接受许可协议。目前这一步还需要本机有 CMake 和 C++ 编译器。Spine 无需设置。

## 功能

| 页面 | 用途 |
| --- | --- |
| 资源库 | 添加文件夹、扫描模型、缩略图、搜索、筛选、收藏、排序 |
| 舞台 · 看 | Spine 3.5–4.3（3.5–3.7 转换为 3.8 副本显示）、Live2D Cubism 3–5；直接打开 LPK / WPK、ZIP / 7Z / RAR、文件夹和图片；易读的动作名、点击互动、皮肤与表情、参数方案、眨眼 / 呼吸 / 物理开关；`F` 只看模型，`←` `→` 换模型，可展开缩略图条；截图，导出 GIF / WebP / WebM / MP4 / PNG 序列 |
| 舞台 · 看 · 放到桌面 | 模型以透明小窗置顶于桌面，最多 6 个：拖动、滚轮缩放、点击反应、不透明度、鼠标穿透；仅桌面版，随软件一同退出 |
| 舞台 · 改 · Live2D | **做动作**：参数、关键帧与曲线；**改贴图**：模型与贴图并排，点一边另一边标出同一部件，PSD 导出 → 绘制 → 回写三步，拖动对比改前改后，皮肤库；**调部件**：显示、隐藏、透明度、命名选区、共享 UV |
| 舞台 · 改 · Spine | **做动作**：骨骼姿态、关键帧与曲线；**改贴图**：模型与图集并排、替换部件、PSD 往返；**调部件**：插槽、附件、绘制顺序 |
| 资源库 · 导入 | 解包 LPK / WPK、Unity 资源、文件夹、Steam 创意工坊（完整内容或仅图片）；批量转换 Spine 版本；批量回写 PSD；ViewerEX 点击换装工程 |
| 设置 | 主题、语言、文字大小、输出目录、工程恢复、快捷键、运行时与外部程序、供 AI 助手使用的动画 MCP |

界面随窗口调整：宽窗口的面板在右侧，窄窗口移到舞台下方，可拖动高度或收起；手机宽度时导航移到底部。

舞台顶部的“看 / 改”在预览与编辑之间切换，动作、皮肤和视角随之延续，“看”显示编辑后的样子。编辑器在独立副本上工作，原文件不改动；有修改时定时建立恢复点。

限制：

- Flet 没有系统文件拖放，请用按钮选择文件。
- Spine 4.3 只能预览；4.1 / 4.2 会转换为 3.8 副本再编辑，动画效果可能略有差别。
- Unity 解包需要 AssetStudioModCLI（设置页可下载），视频导出需要 FFmpeg，RAR 和 7Z 需要 7-Zip 或 bsdtar。
- 手机宽度的网页端没有双指缩放。

请只处理自己有权使用的模型。解包所得的素材仍受原作者的条款约束。

## 开发

需要 [Pixi](https://pixi.sh) 和 C++ 编译器（macOS 为 Xcode 命令行工具，Windows 为 Visual Studio 的 C++ 工具）：

```sh
pixi run native          # 编译 Spine 运行时和版本转换器（首次需要联网）
pixi run samples         # 下载示例模型 Lumi
pixi run start           # 启动
```

其余命令、打包与发版见 [docs/development.md](docs/development.md)。

## 许可

本项目自身的代码尚未选定许可证。随附的第三方部分各有条款，完整清单见 [docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md)，其中要紧的是：

- **不得用于商业用途**：内置的 Spine 版本转换器采用 PolyForm Noncommercial 许可。
- **Spine Runtimes**：© Esoteric Software，使用者须持有自己的 [Spine Editor 许可](https://esotericsoftware.com/spine-runtimes-license)。
- **Live2D**：不随仓库和安装包分发，由使用者自行取得并接受其许可。本项目与 Live2D Inc.、Esoteric Software 均无从属关系。
- LPK 解包代码源自 [ihopenot/LpkUnpacker](https://github.com/ihopenot/LpkUnpacker)，该项目没有声明许可证。
