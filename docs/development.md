# 开发

环境由 [Pixi](https://pixi.sh) 管理，命令一律用 `pixi run`。结构与约定见 [CLAUDE.md](../CLAUDE.md)。

```sh
pixi run native          # 编译五个 Spine 运行时和版本转换器到 .native（首次需要联网）
pixi run samples         # 下载示例模型 Lumi
pixi run start           # 启动；加 -- --open 路径 直接打开模型
pixi run test            # 测试；加名称片段只跑一部分
pixi run -e web test web # 另含服务端地址的测试
pixi run check           # 静态检查
pixi run doctor          # 检查各渲染后端
pixi run models          # 收集公开示例模型到 .models，部分测试会用到；加 spine 或 live2d 只取一种
pixi run cli 包 目录      # 命令行解包 LPK / WPK；加 -c config.json
```

示例模型各有自己的使用条款，不随仓库分发。

## Live2D

Live2D 的 SDK 受其自身许可约束，仓库和安装包都不包含它。请自行从
[Live2D 官网](https://www.live2d.com/en/sdk/download/native/)下载 Cubism SDK for Native，
本人阅读并接受许可协议后运行：

```sh
pixi run native-live2d --sdk 路径/CubismSdkForNative-5-r.x.zip
```

CI 不设置 Live2D，因此相关测试在 CI 上跳过；改动 Live2D 部分后请在本机跑一遍测试。

## 打包

```sh
pixi run build           # 当前平台；产物在 dist/
```

需要 Flutter（首次自动下载）；macOS 需要 Xcode 26 以上，Windows 需要 Visual Studio 的 C++ 工具，Linux 所需的包见 `.github/actions/prepare/action.yml`。
脚本会检查架构与最低系统版本、确认不含 Live2D 文件，并启动成品，实际播放、转换、编辑一次 Lumi，把它放到桌面，再启动 PSD 与 MCP 子进程。
macOS 产物只有临时签名，未经公证；Windows 产物没有签名。

## CI 与发版

- `Tests`：推送到 `main` 或 PR 时，在 Windows、macOS、Linux 上编译原生库并跑测试，另构建浏览器版并在 Chrome 中启动。只改文档时不运行。
- `Build`：推送 `v*` 标签时打包所有版本并发布为预发布；手动运行只打包。

发版：改 `app/version.py` 和 `pixi.toml` 的版本，写 `docs/releases/v<版本>.md`，推送 `main`，等 `Tests` 通过后再推送标签。
试用无误后转为正式版：`gh release edit v<版本> --prerelease=false --latest`。
