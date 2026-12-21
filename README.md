# Fuwamado（浮窗）

用 [Flet](https://flet.dev) 和 [flet-anim](https://github.com/Moeary/flet-anim) 写的 Live2D / Spine 模型预览软件。
目前是第一版框架：已在 macOS（Apple Silicon）上验证，Windows 和 Linux 尚未验证。

## 功能

- **资源库**：添加文件夹、扫描模型、缩略图、搜索、筛选、收藏、排序
- **预览**：Spine 3.8–4.3、Live2D Cubism 3–5；动作、皮肤 / 表情、参数、结构，缩放、平移、镜像、背景、变速、截图
- 浅色 / 深色主题；简体中文、English、日本語

## 开发

需要 [Pixi](https://pixi.sh)；macOS 还需要 Xcode 命令行工具。

```sh
pixi run native          # 编译五个 Spine 运行时到 .native（首次需要联网）
pixi run samples         # 下载示例模型 Lumi
pixi run start           # 启动；加 -- --open 路径 直接打开模型
pixi run test            # 测试
pixi run check           # 静态检查
pixi run doctor          # 检查各渲染后端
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

需要 Flutter 和 Xcode（macOS）。脚本会检查架构、确认不含 Live2D 文件，并启动成品实际播放一次 Lumi。
产物只有临时签名，未经公证。

## 许可提醒

分发包含 Spine 运行时的程序须遵守 [Spine Runtimes License](https://esotericsoftware.com/spine-runtimes-license)；
公开发布支持 Live2D 的程序前，请先确认 Live2D 的发布许可条款。
