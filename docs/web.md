# 网页端

| | 服务端版 | 浏览器版 |
| --- | --- | --- |
| 运行位置 | Python 在服务器上，画面传到浏览器 | 全部在浏览器里，文件不上传 |
| Spine 预览、编辑、转换 | ✓ | ✓ |
| 导出 Android 动态壁纸模型 ZIP | ✓ | ✓（Live2D 需要试验构建和 Web Core） |
| Live2D 预览与编辑 | ✓（标准桌面包内置运行时） | 试验性，须用 `--live2d` 构建并自备 Web Core |
| LPK / WPK 解包、PSD 工程回写 | ✓ | ✓ |
| Unity 解包、RAR / 7Z、视频导出 | ✓（需要相应程序） | —（可导出 GIF / WebP / APNG / PNG 序列 / 精灵图集） |
| 动画 MCP、官方 Spine 编辑器工程 | — | — |
| 数据保存 | 服务器的数据目录 | 本浏览器的 IndexedDB，清除网站数据会一并删除 |

两者都从浏览器选择文件，结果以下载提供，文件夹会打包为 ZIP。服务端版会把选中的文件传到提供连接的电脑。静态浏览器版在本机处理。一次性打开的文件和结果保留两天后清理，资源库里的模型保留到移除为止。

把要重复使用的模型以 ZIP 加入[资源库](library.md)，即可收藏、编辑显示名称和标签，下次在同一份库里继续播放或编排。临时打开适合快速试播。浏览器无法持续读取原文件夹，移除上传的模型会在确认后删除库内对应的文件。请自己保留原包。

## 手机与平板

浏览器版和服务端版都提供「资源库、舞台、工具、设置」。竖屏用底栏，横屏用侧栏。浏览器不会操作服务器的桌面。用 Android 主屏播放模型，请安装[壁纸版](../android/README.md)。

在舞台选中动作后点「编排」。宽屏下预览和参数并排，窄屏下可以在画面下方滚动参数。用「多角色」摆放模型，用「动作串联」剪辑片段和转场。点左上角回到原来的播放位置。可用的模型类型与当前网页版本一致。

工具首页显示本次会话中正在处理的任务和结果。可以离开工具子页，随后返回查看进度。关闭浏览器之前请下载所需结果和编排清单。

**用电脑带动 Live2D 或 Spine**

1. 手机和电脑接入同一个可信局域网。打开标准桌面版的「设置 → 通用 → 桌面播放 → 连接手机」，点「开启连接」。精简版没有这项服务。
2. 用 Android 或 iOS 的相机扫码，打开浏览器。二维码不能识别时可复制完整链接，单独输入不带令牌的地址会要求登录。手机上先点「试播 Lumi」即可确认画面。上传自己的模型时建议将模型描述、纹理与动作按原目录压成一个 ZIP。
3. 手机的资源库保存在电脑数据目录的 `phone/` 下。它与桌面资源库分开，切换网页不会同步电脑当前打开的项目。持有本次链接的设备共用手机资源库。桌面端可点导航上的绿色二维码重新查看或停止。
4. 退出桌面程序或停止连接后链接失效，下次开启会生成新链接。已经上传到资源库的模型会保留，删除时请在手机资源库移除相应文件夹。

默认不会监听局域网。开启后只绑定一个私网 IPv4 地址和临时端口，连接使用明文 HTTP。请勿公开二维码、转发端口或在公共网络使用。若无法连接，请检查是否为同一局域网、路由器是否隔离设备，以及防火墙是否允许该应用接收本地连接。多网卡时可从命令行明确指定地址。

**在手机上独立使用 Spine**

用浏览器打开部署好的静态网站，等首次资源缓存完成后可断网重开。可用浏览器的「添加到主屏幕」或「安装应用」入口。横屏时工具面板会移到一侧，窄屏时位于舞台下方。浏览器清理缓存、隐私浏览或存储不足都可能影响离线使用，重要工程请下载保存。

Android 还可使用 [Fuwamado 离线 APK](../android/README.md)。安装包中已有网站、字体、Python 和 Spine，第一次打开也不依赖网络。资源库独立存放在应用内，清除应用数据或卸载时会一起删除。请用系统文件选择器保存想保留的结果。需要 Live2D 编辑时，用外部浏览器扫码连接标准桌面版。

**在 Android 主屏继续播放**

在编辑页面选择一个动作，从右上角「更多」选择「Android 壁纸模型 ZIP」。下载后在 Fuwamado 壁纸版打开「壁纸 → 打开壁纸播放器 → 导入 ZIP」，也可用独立的 FletAnim 播放器导入。按[操作说明](studio.md#android-动态壁纸)确认系统预览。此后关闭网页或停止电脑服务都不会中断壁纸。iPhone 和 iPad 只提供浏览器里的播放与编辑。

## 服务端版

```sh
pixi run --locked -e web serve                     # 只在本机监听 http://127.0.0.1:8550
pixi run --locked -e web serve --lan --no-open     # 选取私网地址，交互终端显示二维码
pixi run --locked -e web serve --host 192.168.1.8 --port 8550 --root ~/Models  # 换成本机地址和要开放的目录
```

启动后用终端显示的带令牌的地址访问。命令行版默认使用独立的 `server/` 数据目录，可用 `--data` 指定其他位置。环境变量 `FUWAMADO_TOKEN` 可固定命令行版的令牌（至少 16 个字符）。
它面向单人或互信的小组：持有令牌的人共用同一个资源库和设置，也能读取 `--root` 指定的文件夹。
连接本身不加密，对外使用时请放在 HTTPS 反向代理之后，或走 SSH 隧道。反向代理须保留 `Host` 头并支持 WebSocket。
关闭标签页后渲染进程立即结束，会话保留 10 分钟；未保存的修改会成为恢复点。

### Linux 无显示器的服务端

手机连接时，模型由服务器渲染。没有 X11 显示服务时，flet-anim 会通过 EGL 创建离屏 OpenGL 上下文。若出现 `PyOpenGL found no EGL library`，请在服务器上安装图形运行库。Ubuntu 24.04 可用下面的命令安装 Mesa 并检查 Spine 是否能画出一帧。

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  libegl1 libegl-mesa0 libgl1 libgl1-mesa-dri libglx-mesa0 libgles2 libglu1-mesa libopengl0
EGL_PLATFORM=surfaceless PYOPENGL_PLATFORM=egl LIBGL_ALWAYS_SOFTWARE=1 \
  pixi run --locked -e web python -m flet_anim doctor --probe --backend spine --strict
```

检测命令仅在本次运行时使用软件渲染，服务器可以使用已安装的兼容显卡驱动。只部署静态网站时不需要配置服务器图形驱动。

## 浏览器版

发布页的 `Fuwamado-Web-….zip` 解压即是网站，供放在网站根目录使用。自行生成：

```sh
pixi install --locked -e wasm -e binaryen -e web
pixi run --locked -e web native-wasm  # 编译五套 Spine 运行时和转换器
pixi run --locked -e web build-wasm   # 生成 dist/web 和 ZIP，子目录部署可加 --base-url /fuwamado/
pixi run --locked -e web python scripts/tools/web_smoke.py --workbench  # 触控、编排、旋转、工具返回和离线重开
```

把 `dist/web` 放到任意静态网站即可，须用 HTTPS 或 localhost，不能直接双击 `index.html`。浏览器须支持 WebGL 2。静态包保留通用和 Chromium 两种 CanvasKit 实现，离线缓存会跳过未启用的渲染器。
用 `python -m http.server 8000 --bind 127.0.0.1 --directory dist/web` 可在本机打开默认根路径构建。离线缓存按站点路径和内容哈希区分，只缓存构建时列出的静态资源。部署新版本后请关闭旧标签页再重新打开。模型和编辑内容保存在当前站点的 IndexedDB，同时打开两个标签页时只有先打开的会保存数据。

验收脚本可加 `--desktop` 检查宽屏，或加 `--server` 在回环地址检查登录与退出。手机视口可加 `--android` 验证从编辑器下载的模型包。安装 Playwright WebKit 后可加 `--webkit` 模拟 iPhone 视口。这类检查不能代替实体设备测试。

### Live2D（试验）

默认生成的网站不带 Live2D 运行库。试验构建只加入 flet-anim 的桥接代码与 Cubism Framework。

```sh
pixi run --locked -e web native-wasm --live2d   # 首次编译试验桥接库时由开发者本人确认协议
pixi run --locked -e web build-wasm --live2d    # ZIP 名称带 -live2d
```

Cubism Core 不在网站里，由每位使用者自备：从 [Live2D 官网](https://www.live2d.com/en/sdk/download/web/)下载 Cubism SDK for Web，
在“设置 → 运行时与程序 → Live2D”中阅读并接受协议，再选择 `Core/live2dcubismcore.min.js`。文件只保存在自己的浏览器里，可随时移除。
公开发布带桥接库的网站前，须先向 Live2D 确认发布许可。

网站里含有 Spine 运行时和非商业许可的转换器，公开前请看[第三方声明](THIRD_PARTY_NOTICES.md)。
