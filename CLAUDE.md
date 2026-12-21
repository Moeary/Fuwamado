# Fuwamado

Flet 1.1（声明式）+ flet-anim 的 Live2D / Spine 解包、预览与编辑软件，结构沿用 IwaraTool，功能对应 LpkUnpackerGUI 的 dev 分支。命令见 README.md，一律用 `pixi run`。

## 结构

- `main.py`：入口与开发参数（`--open --add-folder --route --viewport --theme --lang --shot`）
- `app/core`：扫描、资源库（SQLite）、缩略图、运行时状态；不得导入 flet 或 ui
- `app/studio`：从 LpkUnpackerGUI 移植的核心（无 Qt），保持原样以便对照上游；ruff 规则放宽
- `app/live2d`、`app/spine`：编辑器用的渲染器，由 flet-anim 在独立进程按模块路径载入
- `app/presentation`：纯计算（筛选排序、视图变换）；不得导入 flet
- `app/ui`：`shell.py` 统筹，`stores/` 存状态，`pages/` 与 `components/` 只负责呈现
- `scripts/tools`：`native.py` 编译 Spine 和版本转换器（`third_party/spine_converter`），`build.py` 打包，`make_icon.py` 画占位图标
- `scripts/tests`：先调用 `isolation.isolate()`，不得碰真实数据目录

## 约定

- 图标只在 `app/ui/icons.py` 引用 `ft.Icons`；颜色只在 `app/ui/tokens.py`（预览背景除外）。测试会检查。
- 状态用元组和 frozen dataclass：`@ft.observable` 会复制列表和字典。
- 窗口尺寸只经 `LayoutState`；启动初期 `page.width` 和 `page.window.width` 都可能是客户端旧值。
- 界面文字用 `tr(英, 中, 日)`。

## 容易踩的坑

- 播放器跨渲染保留在 `ViewerStore`。它和它的面板必须放在 `controls` 列表里：Flet 1.1.4 对 `content`
  这类单值字段中保留的同一控件不更新父引用，旧父控件回收后播放器会报 “Control must be added to the page first”。
- flet-anim 0.8.0 的 `close_desktop` 不认识 `page.render` 的根组件，`Shell.close` 先换成空列表。
- 播放器创建后不能改渲染尺寸；舞台变大时用 `scale` 放大（`Stage.stretch`），重新打开才按新尺寸渲染。
- 每个播放器是一个独立进程；离开预览页即结束，返回时恢复。
- Live2D 许可必须由用户本人接受，任何脚本不得代为接受；打包不得包含 Live2D 文件。
- `pixi.toml` 与 `scripts/tools/build.py` 里 `PYPROJECT` 的依赖版本要一起改。
- 组件返回的控件会被 Flet 冻结：跨渲染保留并更新的控件须继承 `components/kept.py` 的 `Kept`，用 `refresh()` 更新。
- 从事件打开对话框用 `services/dialogs.component_content(组件, *参数)`，内容才能有自己的状态。
- 绑定某个模型的组件要接收 `doc`，在 `store.doc is not doc` 时返回空容器。
- `ft.Text(selectable=True, max_lines=N)` 总占 N 行高，不要并用；`page.on_keyboard_event` 不报告单独的修饰键。
- 打包后子进程只能经 `app/studio/paths.python_command` 启动：成品的可执行文件不认 `-m`。
- Stack 里的画布要写 left/top/right/bottom=0。
