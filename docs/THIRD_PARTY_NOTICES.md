# 第三方声明 / Third-party notices

## 随仓库和安装包分发

| 部分 | 许可 | 位置 |
| --- | --- | --- |
| [Spine Runtimes](https://github.com/EsotericSoftware/spine-runtimes) © Esoteric Software LLC | [Spine Runtimes License](https://esotericsoftware.com/spine-runtimes-license)：每位使用者须持有自己的 Spine Editor 许可，再分发须保留许可与版权声明 | 源码在 `third_party/spine_converter/spine`；安装包的 `native/spine` 含编译后的库与许可全文 |
| [SpineSkeletonDataConverter](https://github.com/wang606/SpineSkeletonDataConverter) © wang606 | [PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0/)，**不得用于商业用途** | `third_party/spine_converter`，许可全文与来源提交在其中；安装包的 `native/converter` 附许可 |
| [nlohmann/json](https://github.com/nlohmann/json) | MIT | `third_party/spine_converter/include` |
| [stb](https://github.com/nothings/stb) | MIT 或公有领域 | 同上 |
| LPK 解包，源自 [ihopenot/LpkUnpacker](https://github.com/ihopenot/LpkUnpacker) | 原项目未声明许可证 | `app/studio`，经 LpkUnpackerGUI 移植 |

## 只在安装包或网站中

| 部分 | 许可 |
| --- | --- |
| [Python](https://www.python.org) | PSF License |
| [Flet](https://github.com/flet-dev/flet)、[flet-anim](https://github.com/Moeary/flet-anim)、[OpenCV](https://opencv.org) | Apache-2.0 |
| [Flutter](https://flutter.dev)、[NumPy](https://numpy.org) | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | MIT-CMU |
| [psd-tools](https://github.com/psd-tools/psd-tools)、[filetype](https://github.com/h2non/filetype.py)、[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT |
| [Pyodide](https://pyodide.org)（浏览器版） | MPL-2.0 |
| [Noto Sans](https://fonts.google.com/noto)（浏览器版） | SIL Open Font License 1.1 |

Python 包各自的许可全文随包保存在安装包内的 `*.dist-info` 中。

## 不分发，由使用者自行取得

- **Live2D Cubism SDK** © Live2D Inc.：仓库和安装包都不含它的文件。使用者从官网下载，并亲自接受其许可。
  `scripts/tools/cubism_web/Live2DCubismCore.h` 是本项目依照公开的 API 文档自行写的声明，不含 Live2D 的代码。
- **AssetStudioModCLI**（MIT）：使用者要求时从其发布者处下载。
- **FFmpeg、7-Zip**：使用本机已安装的程序。

Fuwamado 与 Live2D Inc.、Esoteric Software LLC、Unity Technologies 和 Live2DViewerEX 均无从属、授权或赞助关系。
