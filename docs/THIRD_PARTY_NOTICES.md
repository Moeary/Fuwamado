# 第三方声明 / Third-party notices

## 随仓库和安装包分发

| 部分 | 许可 | 位置 |
| --- | --- | --- |
| [Spine Runtimes](https://github.com/EsotericSoftware/spine-runtimes) © Esoteric Software LLC | [Spine Runtimes License](https://esotericsoftware.com/spine-runtimes-license) 与 [Spine Editor License §2](https://esotericsoftware.com/spine-editor-license) | 转换器源码在 `third_party/spine_converter/spine`。各版本的运行库与许可保存在 `native/spine/abi2/<版本>` |
| [SpineSkeletonDataConverter](https://github.com/wang606/SpineSkeletonDataConverter) © wang606 | [PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0/)，**不得用于商业用途** | `third_party/spine_converter`，许可全文与来源提交在其中；安装包的 `native/converter` 附许可 |
| [nlohmann/json](https://github.com/nlohmann/json) | MIT | `third_party/spine_converter/include` |
| [stb](https://github.com/nothings/stb) | MIT 或公有领域 | 同上 |
| LPK 解包，源自 [ihopenot/LpkUnpacker](https://github.com/ihopenot/LpkUnpacker) | 原项目未声明许可证 | `app/studio`，经 LpkUnpackerGUI 移植 |

## 安装包和网站中的其他组件

下载、安装或使用含运行时的版本，即表示用户和开发者接受相应组件的协议。请在下载前阅读对应条款。若不同意，请勿下载或使用。编辑器、应用发布和模型素材的授权仍需分别确认。

Fuwamado Android 的离线编辑器内置静态浏览器版的文件，适用相同的第三方声明。带 `-wallpaper` 的 APK 另含 [FletAnim 0.9.0](https://github.com/Moeary/flet-anim/tree/v0.9.0/android/wallpaper) 原生播放器、Android 版 Cubism Core、Cubism Native Framework 和 Spine Runtimes。预览页「许可协议」可查看各组件许可。安装包内保留 `assets/licenses.txt`、`assets/NOTICE`、`assets/NOTICE.toolchain`。Fuwamado 对预览页做了语言适配、屏幕旋转修复和编辑器内传送。基础 APK 不含 Cubism。

Windows 的可选 `Windows-standalone` 包另附 [python-build-standalone](https://github.com/astral-sh/python-build-standalone) 提供的 CPython、Flet 官方桌面客户端和由 MinGW-w64 构建的启动器与转换器。

- 标准桌面版随附 **Live2D Cubism SDK** © Live2D Inc. 的平台运行时。[Core](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html) 与 [Framework](https://www.live2d.com/eula/live2d-open-software-license-agreement_en.html) 的许可全文和版本来源在 `native/cubism`。Linux ARM64 使用上游实验版 Core。参见 [SDK 发布说明](https://www.live2d.com/en/sdk/license/)。
- 精简桌面版不含上述二进制程序。静态网页永不随附 Cubism Core，试验版可含 Framework 桥接库及其许可。仓库里的 `scripts/tools/cubism_web/Live2DCubismCore.h` 是依据公开接口编写的声明。
- 桌面版和网站均含 [flet-anim](https://github.com/Moeary/flet-anim) 的原创 **Lumi** 示例（Apache-2.0）。不附带外部 Live2D 模型或用户模型。Linux 和 Windows 桌面包的 `native/licenses` 另存 Zig、libc++、libc++abi、libunwind 及适用的 MinGW-w64 声明。

| 部分 | 许可 |
| --- | --- |
| [Python](https://www.python.org) | PSF License |
| [Flet](https://github.com/flet-dev/flet)、[flet-anim](https://github.com/Moeary/flet-anim)、[OpenCV](https://opencv.org) | Apache-2.0 |
| [Flutter](https://flutter.dev)、[NumPy](https://numpy.org) | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | MIT-CMU |
| [psd-tools](https://github.com/psd-tools/psd-tools)、[filetype](https://github.com/h2non/filetype.py)、[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT |
| [Pyodide](https://pyodide.org)（浏览器版） | MPL-2.0 |
| [Noto Sans](https://fonts.google.com/noto)（标准桌面版的手机连接与浏览器版） | SIL Open Font License 1.1 |
| [Segno](https://github.com/heuer/segno) © Lars Heuer（连接二维码） | BSD-3-Clause |

Python 包各自的许可全文随包保存在安装包内的 `*.dist-info` 中。

## 不分发，由使用者自行取得

- 完整 **Live2D Cubism SDK**、浏览器试验版使用的 Web Core 与个人模型。
- **AssetStudioModCLI**（MIT）：使用者要求时从其发布者处下载。
- **FFmpeg、7-Zip**：使用本机已安装的程序。

Fuwamado 与 Live2D Inc.、Esoteric Software LLC、Unity Technologies 和 Live2DViewerEX 均无从属、授权或赞助关系。
