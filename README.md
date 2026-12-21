# Fuwamado（浮窗）

用 [Flet](https://flet.dev) 和 [flet-anim](https://github.com/Moeary/flet-anim) 写的 Live2D / Spine 资源工具：解包、预览、轻编辑、PSD 改图与贴图回写。
功能对应 [LpkUnpackerGUI](https://github.com/Moeary/LpkUnpackerGUI)，核心代码移植自它的 `dev` 分支。
已在 macOS（Apple Silicon）上验证，Windows 和 Linux 尚未验证。

## 功能

| 页面 | 用途 |
| --- | --- |
| 资源库 | 添加文件夹、扫描模型、缩略图、搜索、筛选、收藏、排序 |
| 预览 | Spine 3.5–4.3（3.5–3.7 转换为 3.8 副本显示）、Live2D Cubism 3–5；直接打开 LPK / WPK、ZIP / 7Z / RAR、文件夹和图片；动作、皮肤、表情、参数、结构，截图，导出 GIF / WebP / WebM / MP4 / PNG 序列 |
| 编辑 · Live2D | 参数与动作关键帧、部件显示与命名选区、共享 UV 高亮、皮肤库、贴图外部编辑、PSD 导出 / 回写 / 对比 |
| 编辑 · Spine | 骨骼姿态与骨骼模式、动作关键帧、插槽与附件、绘制顺序、图集部件替换 |
| 解包 | LPK / WPK、Unity 资源、文件夹、Steam 创意工坊；完整内容或仅图片 |
| 工具 | Spine 版本转换、ViewerEX 点击换装包、独立 PSD 回写、供 AI 助手使用的动画 MCP |
| 设置 | 主题、语言、文字大小、输出目录、工程恢复、快捷键、外部程序 |

编辑器在独立副本上工作，原文件不改动；有修改时定时建立恢复点。界面有简体中文、English、日本語。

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
pixi run test            # 测试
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
