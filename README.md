# Fuwamado（浮窗）

![Fuwamado](docs/fuwamado_logo.png)

用 [Flet](https://flet.dev) 和 [flet-anim](https://github.com/Moeary/flet-anim) 写的 Live2D / Spine 资源工具：解包、预览、轻编辑、PSD 改图与贴图回写。
功能对应 [LpkUnpackerGUI](https://github.com/Moeary/LpkUnpackerGUI)，核心代码移植自它的 `dev` 分支。
有桌面版、服务端版（Python 后端，用浏览器访问）和浏览器版（WebAssembly 静态网站，没有后端）。
已在 macOS（Apple Silicon）上验证，网页端用 Chrome 验证；Windows、Linux 和其他浏览器尚未验证。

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

舞台顶部的“看 / 改”在预览与编辑之间切换，动作、皮肤和视角随之延续，“看”显示编辑后的样子。编辑器在独立副本上工作，原文件不改动；有修改时定时建立恢复点。界面有简体中文、English、日本語。

限制：

- Flet 没有系统文件拖放，请用按钮选择文件。
- Spine 4.3 只能预览；4.1 / 4.2 会转换为 3.8 副本再编辑，动画效果可能略有差别。
- Unity 解包需要 AssetStudioModCLI（设置页可下载），视频导出需要 FFmpeg，RAR 和 7Z 需要 7-Zip 或 bsdtar。

## 开发

需要 [Pixi](https://pixi.sh)；macOS 还需要 Xcode 命令行工具。

```sh
pixi run native          # 编译五个 Spine 运行时和版本转换器到 .native（首次需要联网）
pixi run samples         # 下载示例模型 Lumi
pixi run start           # 启动；加 -- --open 路径 直接打开模型
pixi run test            # 测试；pixi run -e web test web 另含服务端地址的测试
pixi run check           # 静态检查
pixi run doctor          # 检查各渲染后端
pixi run models          # 收集公开示例模型到 .models，部分测试会用到
pixi run cli 包 目录      # 命令行解包 LPK / WPK；加 -c config.json
```

### Live2D

Live2D 的 SDK 受其自身许可约束，仓库和安装包都不包含它。请自行从
[Live2D 官网](https://www.live2d.com/en/sdk/download/native/)下载 Cubism SDK for Native，
本人阅读并接受许可协议后运行：

```sh
pixi run native-live2d --sdk 路径/CubismSdkForNative-5-r.x.zip
```

## 网页端

| | 服务端版 | 浏览器版 |
| --- | --- | --- |
| 运行位置 | Python 在服务器上，画面传到浏览器 | 全部在浏览器里，文件不上传 |
| Spine 预览、编辑、转换 | ✓ | ✓ |
| Live2D 预览与编辑 | ✓（服务器上须已启用 Live2D 运行时） | 试验性，须用 `--live2d` 构建并自备 Cubism Core |
| LPK / WPK 解包、PSD 工程回写 | ✓ | ✓ |
| Unity 解包、RAR / 7Z、视频导出 | ✓（需要相应程序） | —（可导出 GIF / WebP / PNG 序列） |
| 动画 MCP、官方 Spine 编辑器工程 | — | — |
| 数据保存 | 服务器的数据目录 | 本浏览器的 IndexedDB，清除网站数据会一并删除 |

两者都通过上传读取文件，结果以下载提供（文件夹打包为 ZIP）。一次性打开的文件和结果保留两天后清理，资源库里的模型保留到移除为止。

### 服务端版

```sh
pixi run serve                                 # 只在本机监听 http://127.0.0.1:8550
pixi run serve --root ~/Models --host 0.0.0.0  # 允许网页打开服务器上的文件夹，并对外监听
```

启动后用终端显示的带令牌的地址访问；环境变量 `FUWAMADO_TOKEN` 可固定令牌（至少 16 个字符）。
它面向单人或互信的小组：持有令牌的人共用同一个资源库和设置，也能读取 `--root` 指定的文件夹。
连接本身不加密，对外使用时请放在 HTTPS 反向代理之后，或走 SSH 隧道。反向代理须保留 `Host` 头并支持 WebSocket。
关闭标签页后渲染进程立即结束，会话保留 10 分钟；未保存的修改会成为恢复点。

### 浏览器版

```sh
pixi run native-wasm     # 把五个 Spine 运行时和转换器编译成 WebAssembly（首次需要联网）
pixi run build-wasm      # 生成 dist/web 和 ZIP；放在子目录时加 --base-url /目录/
```

把 `dist/web` 放到任意静态网站即可，须用 HTTPS 或 localhost，不能直接双击 `index.html`。浏览器须支持 WebGL 2。
同时打开两个标签页时，只有先打开的会保存数据，另一个会提示。

#### Live2D（试验）

默认生成的网站不含任何 Live2D 内容。需要时加上桥接库（flet-anim 的桥接代码与 Live2D 开源的 Cubism Framework）：

```sh
pixi run native-wasm --live2d   # 须已在本机接受 Live2D 协议（见上文 native-live2d）
pixi run build-wasm --live2d    # ZIP 名称带 -live2d
```

Cubism Core 不在网站里，由每位使用者自备：从 [Live2D 官网](https://www.live2d.com/en/sdk/download/web/)下载 Cubism SDK for Web，
在“设置 → 运行时与程序 → Live2D”中阅读并接受协议，再选择 `Core/live2dcubismcore.min.js`。文件只保存在自己的浏览器里，可随时移除。
公开发布带桥接库的网站前，须先向 Live2D 确认发布许可。

公开发布前请看下方的许可提醒：网站里含有 Spine 运行时和非商业许可的转换器。

## 打包

```sh
pixi run build           # 当前平台；产物在 dist/
```

需要 Flutter 和 Xcode（macOS）。脚本会检查架构、确认不含 Live2D 文件，并启动成品，实际播放、转换、编辑一次 Lumi，再启动 PSD 与 MCP 子进程。
产物只有临时签名，未经公证。

## 许可提醒

分发包含 Spine 运行时的程序须遵守 [Spine Runtimes License](https://esotericsoftware.com/spine-runtimes-license)；
公开发布支持 Live2D 的程序前，请先确认 Live2D 的发布许可条款。

内置的 Spine 版本转换器（`third_party/spine_converter`）采用 PolyForm Noncommercial 许可，**不得用于商业用途**。
LPK 解包代码源自 [ihopenot/LpkUnpacker](https://github.com/ihopenot/LpkUnpacker)，该项目没有声明许可证，公开发布前请先确认。
示例模型各有自己的使用条款，不随仓库分发。
