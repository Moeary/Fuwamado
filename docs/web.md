# 网页端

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

## 服务端版

```sh
pixi run serve                                 # 只在本机监听 http://127.0.0.1:8550
pixi run serve --root ~/Models --host 0.0.0.0  # 允许网页打开服务器上的文件夹，并对外监听
```

启动后用终端显示的带令牌的地址访问；环境变量 `FUWAMADO_TOKEN` 可固定令牌（至少 16 个字符）。
它面向单人或互信的小组：持有令牌的人共用同一个资源库和设置，也能读取 `--root` 指定的文件夹。
连接本身不加密，对外使用时请放在 HTTPS 反向代理之后，或走 SSH 隧道。反向代理须保留 `Host` 头并支持 WebSocket。
关闭标签页后渲染进程立即结束，会话保留 10 分钟；未保存的修改会成为恢复点。

## 浏览器版

发布页的 `Fuwamado-Web-….zip` 解压即是网站，供放在网站根目录使用。自行生成：

```sh
pixi run native-wasm     # 把五个 Spine 运行时和转换器编译成 WebAssembly（首次需要联网）
pixi run build-wasm      # 生成 dist/web 和 ZIP；放在子目录时加 --base-url /目录/
```

把 `dist/web` 放到任意静态网站即可，须用 HTTPS 或 localhost，不能直接双击 `index.html`。浏览器须支持 WebGL 2。
同时打开两个标签页时，只有先打开的会保存数据，另一个会提示。

### Live2D（试验）

默认生成的网站不含任何 Live2D 内容。需要时加上桥接库（flet-anim 的桥接代码与 Live2D 开源的 Cubism Framework）：

```sh
pixi run native-wasm --live2d   # 须已在本机接受 Live2D 协议（见 development.md 的 native-live2d）
pixi run build-wasm --live2d    # ZIP 名称带 -live2d
```

Cubism Core 不在网站里，由每位使用者自备：从 [Live2D 官网](https://www.live2d.com/en/sdk/download/web/)下载 Cubism SDK for Web，
在“设置 → 运行时与程序 → Live2D”中阅读并接受协议，再选择 `Core/live2dcubismcore.min.js`。文件只保存在自己的浏览器里，可随时移除。
公开发布带桥接库的网站前，须先向 Live2D 确认发布许可。

网站里含有 Spine 运行时和非商业许可的转换器，公开前请看[第三方声明](THIRD_PARTY_NOTICES.md)。
