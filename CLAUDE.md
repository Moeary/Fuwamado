# Fuwamado

Flet 1.1（声明式）+ flet-anim 的 Live2D / Spine 解包、预览与编辑软件，结构沿用 IwaraTool，功能对应 LpkUnpackerGUI 的 dev 分支。命令见 docs/development.md，一律用 `pixi run`。

## 结构

- `main.py`：入口与开发参数（`--open --add-folder --route --viewport --theme --lang --shot`）
- `app/core`：扫描、资源库（SQLite）、缩略图、运行时状态；不得导入 flet 或 ui
- `app/edition.py`：区分桌面版、服务端版、浏览器版；界面差异都问它，不另设判断
- `app/server`：服务端版（`pixi run serve`）：令牌守卫、上传下载地址、发送文件夹的 `send.html`
- `app/wasm`：浏览器版入口、WebGL 适配、进程内渲染、IndexedDB 存储；只在 Pyodide 中导入。`live2d.js` 用使用者自备的 Web Core 实现 Cubism Core 的 C 接口，并把 OpenGL 转到 WebGL
- `app/studio`：从 LpkUnpackerGUI 移植的核心（无 Qt），保持原样以便对照上游；ruff 规则放宽
- `app/live2d`、`app/spine`：编辑器用的渲染器，由 flet-anim 在独立进程按模块路径载入
- `app/presentation`：纯计算（筛选排序、视图变换）；不得导入 flet
- `app/ui`：`shell.py` 统筹，`viewing.py` / `editing.py` 是预览 / 编辑的操作与按键，`stores/` 存状态，`pages/` 与 `components/` 只负责呈现
- `scripts/tools`：`native.py` 编译 Spine 和版本转换器（`third_party/spine_converter`），`build.py` 打包，`make_icon.py` 由 `docs/fuwamado_icon.png` 生成各处图标；`wasm_native.py`、`wasm.py`、`web_fonts.py` 生成浏览器版
- `android/` 在离线 WebView 运行标准浏览器版，`android_apk.py` 构建 APK。文件选择和分块保存由系统处理。可选 `--wallpaper` 仅从本地 flet-anim 0.9.0 工程和已构建的通用 APK 取原生播放组件，保留许可，不改变上游源码。
- `scripts/tools/anim_package.py` 核对平台包。Mac 交叉构建由 `macos_target.py` 单独准备目标架构的库，Ubuntu 的 `.deb` 由 `linux_deb.py` 从已检查的目录制作。
- `scripts/tests`：先调用 `isolation.isolate()`，不得碰真实数据目录
- `docs`：`web.md` 网页端，`development.md` 命令、打包与发版，`releases/` 发布说明，`THIRD_PARTY_NOTICES.md` 随成品分发；新增第三方内容时一并更新
- `.github`：`actions/prepare` 准备原生库与无屏绘图，检查五个平台的 Spine 与 Cubism，`actions/site` 构建并启动浏览器版。CI 不下载私人模型

## 约定

- 图标只在 `app/ui/icons.py` 引用 `ft.Icons`；颜色只在 `app/ui/tokens.py`（预览背景除外）。测试会检查。
- 状态用元组和 frozen dataclass：`@ft.observable` 会复制列表和字典。
- 窗口尺寸只经 `LayoutState`；启动初期 `page.width` 和 `page.window.width` 都可能是客户端旧值。
- 响应式断点只在 `app/ui/layout.py`：`compact`（底部导航）、`side_panel`（面板在右侧，否则在舞台下方）、`toolbar`、`narrow_stage`、`short`。舞台与面板经 `components/workbench.py` 按坐标摆放，跨断点只改数字，播放器不挪位置；改动后跑 `test_every_window_size`。
- 提示条一律用 `Shell.notify`，它会避开手机上的底部导航。
- 界面文字用 `tr(英, 中, 日)`。

## 容易踩的坑

- 播放器跨渲染保留在 `ViewerStore`。它和它的面板必须放在 `controls` 列表里：Flet 1.1.4 对 `content`
  这类单值字段中保留的同一控件不更新父引用，旧父控件回收后播放器会报 “Control must be added to the page first”。会自行重绘的组件（如 `Pair`）
  收到的控件同样如此。
- `Shell.close` 先回收桌面模型和手机连接，再用 flet-anim 0.9 的 `close_desktop` 卸载 `page.render` 根组件。
- 隐藏预览页的面板用 `visible=False`，不要从树中拿掉：播放器换了位置就会重启进程。
- 被别的窗口完全遮住的窗口不绘制，播放器便等不到第一帧：用真窗口测试时逐个运行。
- 隐藏的 ArtMesh、插槽写不进导出的模型：编辑后的预览经 `doc.unsaved_look()` / `dress()` 交给播放器。
- 播放器创建后不能改渲染尺寸：预览在舞台变大时用 `scale` 放大（`Stage.stretch`）；编辑器则另建一个播放器（`EditorStore._refit`），两个播放器各占固定位置（`players`），新的出画面后旧的才退场。
- 编辑器按任务分面板与布局（`stores/tasks.py`，当前任务在 `EditorState.task`）；贴图视图 `components/texture_view.py` 由 Live2D 与 Spine 共用。
- 组件渲染时抛出的异常只会让页面停止刷新，不会写日志；改完界面要让测试把每种状态都画一遍。
- 桌面端每个播放器有独立的渲染进程。编排是当前舞台的子页面，在 `app/ui/app.py` 中保留下层播放器的挂载和位置，交给 `Trial` 暂停与恢复。其余页面切换按 `Shell` 的导航规则释放播放器。
- 标准桌面版只从锁定的 flet-anim 平台包复制运行时、许可和来源记录，不复制开发机 SDK 或模型。精简版 `--slim` 排除 Cubism、手机连接及网页字体。不得代用户写入许可记录。
  `build-wasm --live2d`（试验）可含桥接库与开源 Framework，绝不含 Core。
- macOS 开发环境按 wheel 的 26 标签选包。成品按 `build.py` 的 `MACOS_STANDARD`（15.7）和 `MACOS_SLIM`（14.0）设置 Xcode 部署目标并检查主程序、库和 Info.plist。CMake 不指明时会取本机版本。
- Android 基础包只嵌入标准静态站点。壁纸版另从同版本 FletAnim 工程校验并集成原生播放器、Lumi 和声明，入口见 `android/README.md`。两个 APK 使用相同包名。
- `pixi.toml` 与 `scripts/tools/build.py` 里 `PYPROJECT` 的依赖版本要一起改。
- 组件返回的控件会被 Flet 冻结：跨渲染保留并更新的控件须继承 `components/kept.py` 的 `Kept`，用 `refresh()` 更新。
- 从事件打开对话框用 `services/dialogs.component_content(组件, *参数)`，内容才能有自己的状态。
- 绑定某个模型的组件要接收 `doc`，在 `store.doc is not doc` 时返回空容器。
- `ft.Text(selectable=True, max_lines=N)` 总占 N 行高，不要并用；`page.on_keyboard_event` 不报告单独的修饰键。
- 打包后的 Python 子命令经 `app/studio/paths.py` 的 `python_command` 和 `app_command` 启动，成品的可执行文件不认 `-m`。
- 网页端没有本机路径：选文件、选文件夹、选输出、显示结果一律经 `services/pickers.py` 和 `Shell.saved/reveal`。
- 服务端每个标签页有自己的 `Shell`；不要用模块级变量存界面状态，取当前的用 `use_shell()`。
- 浏览器版没有 `ssl`、子进程和线程：这些模块在函数内导入，`asyncio.to_thread` 被换成原地执行。
- Pyodide 里给 C 调用的 JS 函数用 `addFunction` 登记，签名须与 C 声明逐个一致（`f` 与 `i` 不可混），否则调用即陷入异常。
- 浏览器版在同一 Worker 内按引擎共用 WebGL 上下文，每个播放器独享帧缓冲。切换 Spine 播放器时须恢复程序、顶点数组和缓冲绑定。改渲染流程后用 `web_smoke.py --workbench --desktop` 复查双角色画面与返回后的动作，另加 `--webkit` 检查 WebKit。
- Pyodide 里 JS 的 `null` 是 `jsnull`，不是 `None`，用真假判断。
- Flutter 网页版不能用系统字体，中日韩字形由 `web_fonts.py` 下载后随站点提供。
- 网页端的临时结果用 `core/results.py` 的 `results_dir`；写进数据目录的内容会占用浏览器存储。
- 桌面浮窗（`stores/desktop.py`）是预览播放器的副本，窗口由 `flet_anim.pet` 提供：隐藏时不产帧，取景期间以近乎全透明显示；编辑后或临时的模型另存一份文件。打包后浮窗由成品自身绘制（`services/own_client.py`），否则 flet-desktop 会去下载客户端。
- macOS / Linux 成品中 Flutter 占用进程主线程，壁纸层的原生窗口由 `services/wallpaper.py` 统一管理。升级 flet-anim 后须验证多窗口切换与退出清理。
- 手机连接只在用户开启时监听私网地址，用独立数据目录。测试限于回环，勿记录链接或二维码。
- macOS 的字体名只写系统自带的：写到可下载的字体（如 Osaka），系统会弹窗询问并停住程序。
- 打包后的子进程只经 `PYTHONPATH` 找包，`.pth` 由 `python_command` 的启动代码处理（Windows 的 pywin32 靠它）。
- Stack 里的画布要写 left/top/right/bottom=0。
