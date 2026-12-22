"""Extraction: the queue of packages, options and the log; Steam's Workshop as a second source."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...config import app_config
from ...i18n import tr
from ...studio import tool_install
from ...studio.extract.models import ExtractSourceType
from ...studio.extract.planner import ExtractTaskPlan
from ..components.form import badge, card, choice, note, path_input, reveal_look
from ..components.page_frame import message, page_frame
from ..icons import AppIcon
from ..stores import extract as store_module
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space

FILES, WORKSHOP = "files", "workshop"


def content_label(plan: ExtractTaskPlan) -> str:
    """What the quick look found inside; the planner's own texts are in Chinese only."""
    kinds = {"live2d": "Live2D", "spine": "Spine", "mixed": "Live2D + Spine"}
    if plan.content_kind in kinds:
        return kinds[plan.content_kind]
    if not plan.runnable:
        if plan.source_type == ExtractSourceType.FOLDER or plan.path.suffix == ".json":
            return tr("Nothing to extract", "无需解包", "展開不要")
        return tr("Not supported", "不支持", "未対応")
    if plan.source_type == ExtractSourceType.UNITY:
        return tr("Checked while extracting", "解包时识别", "展開時に判定")
    return tr("Unknown content", "内容未知", "内容不明")


def status_label(status: str) -> tuple[str, str]:
    return {
        store_module.READY: (tr("Waiting", "待处理", "待機中"), "info"),
        store_module.RUNNING: (tr("Running", "处理中", "処理中"), "info"),
        store_module.DONE: (tr("Done", "完成", "完了"), "success"),
        store_module.FAILED: (tr("Failed", "失败", "失敗"), "error"),
        store_module.SKIPPED: (tr("Skipped", "已跳过", "スキップ"), "warning"),
    }[status]


def _task_row(shell, task: store_module.Task) -> ft.Control:
    store, run = shell.extract, shell.page.run_task
    plan, locked = task.plan, store.busy
    label, kind = status_label(task.status)
    details = f"{plan.source_type.value} · {content_label(plan)}"
    if task.checked:
        details += " · " + {
            store_module.CHECKED_LIVE2D: tr("contains Live2D", "含 Live2D", "Live2D あり"),
            store_module.CHECKED_NONE: tr("no Live2D inside", "不含 Live2D", "Live2D なし"),
            store_module.CHECK_FAILED: tr("check failed", "检查失败", "確認失敗"),
        }[task.checked]
    texts = [ft.Text(plan.path.name, style=text_style(TYPE.body), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                     tooltip=str(plan.path)), note(shell, details, lines=1)]
    if task.message and task.status == store_module.FAILED:
        texts.append(ft.Text(task.message, style=text_style(TYPE.meta, color=palette_for(shell.page).danger.fg),
                             max_lines=3, overflow=ft.TextOverflow.ELLIPSIS, tooltip=task.message))
    controls: list[ft.Control] = [
        ft.Checkbox(value=task.enabled, disabled=locked or not plan.runnable,
                    on_change=lambda e: store.toggle(plan.path, bool(e.control.value))),
        ft.Column(expand=True, tight=True, spacing=0, controls=texts), badge(shell, label, kind)]
    if task.output is not None:
        controls += [
            ft.IconButton(icon=AppIcon.MODEL, tooltip=tr("Show in the library", "加入资源库查看", "ライブラリで表示"),
                          on_click=lambda _e: run(store.show_in_library, task.output)),
            ft.IconButton(**reveal_look(), on_click=lambda _e: run(shell.reveal, task.output))]
    controls.append(ft.IconButton(icon=AppIcon.REMOVE, disabled=locked, tooltip=tr("Remove", "移除", "削除"),
                                  on_click=lambda _e: store.remove(plan.path)))
    return ft.Row(key=str(plan.path), spacing=Space.SM, controls=controls)


def _add_buttons(shell) -> list[ft.Control]:
    run, busy = shell.page.run_task, shell.extract.busy
    return [
        ft.OutlinedButton(tr("Add folder", "添加文件夹", "フォルダーを追加"), icon=AppIcon.ADD_FOLDER, disabled=busy,
                          on_click=lambda _e: run(shell.pick_package_folder)),
        ft.FilledTonalButton(tr("Add files", "添加文件", "ファイルを追加"), icon=AppIcon.OPEN_FILE, disabled=busy,
                             on_click=lambda _e: run(shell.pick_packages)),
    ]


def _queue(shell) -> ft.Control:
    store = shell.extract
    state = store.state
    if not state.tasks:
        return card(shell, [message(
            shell, AppIcon.PACKAGE, tr("Nothing to extract yet", "还没有待解包内容", "パッケージがありません"),
            tr("Add LPK or WPK packages, Unity files, or a folder that holds them.",
               "添加 LPK、WPK 资源包、Unity 资源文件，或包含它们的文件夹。",
               "LPK・WPK パッケージ、Unity ファイル、またはそれらを含むフォルダーを追加してください。"),
            actions=_add_buttons(shell))], expand=True)
    unity = any(t.plan.source_type == ExtractSourceType.UNITY for t in state.tasks)
    head = ft.Row(spacing=Space.SM, controls=[
        ft.Text(tr(f"{len(state.tasks)} item(s)", f"{len(state.tasks)} 项", f"{len(state.tasks)} 件"), expand=True,
                style=text_style(TYPE.subtitle)),
        ft.TextButton(tr("Look for Live2D", "检查是否含 Live2D", "Live2D を確認"), icon=AppIcon.CHECK, visible=unity,
                      disabled=store.busy, on_click=lambda _e: shell.page.run_task(store.deep_check)),
        ft.TextButton(tr("Clear", "清空", "クリア"), icon=AppIcon.CLEAR, disabled=store.busy,
                      on_click=lambda _e: store.clear())])
    return card(shell, [head, ft.ListView(expand=True, spacing=Space.XS,
                                          controls=[_task_row(shell, t) for t in state.tasks])], expand=True)


def _tools_banner(shell) -> ft.Control | None:
    store = shell.extract
    if edition.in_browser():
        return card(shell, [ft.Row(spacing=Space.MD, controls=[ft.Icon(AppIcon.INFO, size=Size.ICON_LG), ft.Text(
            tr("Unity files can only be extracted in the desktop app or the server edition.", "Unity 文件只能在桌面版或服务端版中解包。",
               "Unity ファイルの展開はデスクトップ版またはサーバー版でのみ行えます。"), expand=True, style=text_style(TYPE.body))])]) if store.has_unity() else None
    part = store.state.installing
    if part is None and not store.needs_tools():
        return None
    size = sum(item.size for _name, item in tool_install.missing()) // 1_000_000
    text = tr(f"Unity files need AssetStudio and the .NET runtime, about {size} MB from GitHub and Microsoft.",
              f"处理 Unity 文件需要 AssetStudio 与 .NET 运行时，约 {size} MB，来自 GitHub 与微软。",
              f"Unity ファイルには AssetStudio と .NET ランタイム（約 {size} MB、GitHub と Microsoft から）が必要です。")
    action = ft.ProgressRing(value=part, width=Size.ICON_LG, height=Size.ICON_LG) if part is not None else \
        ft.FilledTonalButton(tr("Download", "下载", "ダウンロード"), icon=AppIcon.DOWNLOAD,
                             on_click=lambda _e: shell.page.run_task(store.install_tools))
    return card(shell, [ft.Row(spacing=Space.MD, controls=[
        ft.Icon(AppIcon.INFO, size=Size.ICON_LG), ft.Text(text, expand=True, style=text_style(TYPE.body)), action])])


def _options(shell) -> ft.Control:
    store, run = shell.extract, shell.page.run_task
    state = store.state
    target = app_config.get("convert_target")
    running = state.running
    start = ft.FilledButton(tr("Extract", "开始解包", "展開を開始"), icon=AppIcon.START, disabled=store.busy or not store.wanted(),
                            on_click=lambda _e: run(store.start)) if not running else \
        ft.OutlinedButton(tr("Stopping…", "正在停止…", "停止中…") if state.stopping
                          else tr("Stop after this one", "处理完当前项后停止", "現在の項目の後で停止"),
                          icon=AppIcon.STOP, disabled=state.stopping, on_click=lambda _e: store.stop())
    return card(shell, [
        ft.Text(tr("Save results in", "输出到", "出力先"), style=text_style(TYPE.label)),
        path_input(shell, "", None, None) if edition.remote() else ft.Row(spacing=Space.XS, controls=[
            ft.TextField(value=state.output, expand=True, dense=True, disabled=running,
                         on_change=lambda e: store.set_output(e.control.value or "")),
            ft.IconButton(icon=AppIcon.FOLDER, disabled=running, tooltip=tr("Choose", "选择", "選択"),
                          on_click=lambda _e: run(shell.pick_output)),
            ft.IconButton(icon=AppIcon.REVEAL, tooltip=tr("Open the folder", "打开文件夹", "フォルダーを開く"),
                          on_click=lambda _e: run(shell.reveal, state.output))]),
        choice(state.textures_only, {False: tr("Everything", "完整内容", "すべて"),
                                     True: tr("Pictures only", "仅图片", "画像のみ")},
               store.set_textures_only, disabled=running),
        ft.Switch(label=tr(f"Also convert Spine to {target}", f"同时将 Spine 转换为 {target}", f"Spine を {target} にも変換"),
                  value=state.convert, disabled=running or state.textures_only,
                  on_change=lambda e: store.set_convert(bool(e.control.value))),
        ft.Row(controls=[start]),
        ft.ProgressBar(value=state.progress or None, visible=running),
        note(shell, state.summary) if state.summary else ft.Container(height=0),
    ])


def _log(shell) -> ft.Control:
    palette = palette_for(shell.page)
    colors = {"ERROR": palette.danger.fg, "WARNING": palette.warning.fg}
    lines = shell.extract.state.log
    return card(shell, [
        ft.Text(tr("Log", "日志", "ログ"), style=text_style(TYPE.label)),
        ft.ListView(expand=True, auto_scroll=True, controls=[
            ft.Text(line, style=text_style(TYPE.meta, color=colors.get(level, palette.on_surface_variant)),
                    selectable=True) for level, line in lines])], expand=True)


def _files(shell) -> ft.Control:
    wide = shell.state.layout.side_panel
    banner = _tools_banner(shell)
    queue = ft.Column(expand=True, spacing=Space.MD, controls=[*([banner] if banner else []), _queue(shell)])
    if not wide:
        return ft.Column(expand=True, spacing=Space.MD, controls=[ft.Container(expand=3, content=queue), _options(shell)])
    return ft.Row(expand=True, spacing=Space.LG, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        queue, ft.Container(width=Size.INSPECTOR + 40, content=ft.Column(spacing=Space.MD, controls=[
            _options(shell), _log(shell)]))])


def _size(value: int) -> str:
    return f"{value / 1_000_000:.1f} MB"


def _workshop(shell) -> ft.Control:
    store, run = shell.extract, shell.page.run_task
    state = store.state
    pick = ft.OutlinedButton(tr("Choose Steam's folder", "选择 Steam 文件夹", "Steam のフォルダーを選択"), icon=AppIcon.FOLDER,
                             on_click=lambda _e: run(shell.pick_steam))
    if state.scanning:
        return message(shell, AppIcon.WORKSHOP, tr("Scanning…", "正在扫描…", "スキャン中…"))
    if not state.workshop:
        title = tr("Live2DViewerEX Workshop models", "Live2DViewerEX 创意工坊模型", "Live2DViewerEX ワークショップのモデル") \
            if state.workshop is None else tr("No Workshop packages found", "没有找到创意工坊资源包", "パッケージが見つかりません")
        return message(shell, AppIcon.WORKSHOP, title, state.workshop_path or tr(
            "Finds the packages Steam has downloaded on this computer.", "查找 Steam 已下载到本机的资源包。",
            "Steam がこのコンピューターにダウンロードしたパッケージを探します。"),
            actions=[ft.FilledButton(tr("Find", "开始查找", "探す"), icon=AppIcon.SEARCH,
                                     on_click=lambda _e: run(store.scan_workshop)), pick])
    chosen = set(state.chosen)

    def toggle(item_id: str) -> None:
        store.choose(tuple(chosen ^ {item_id}))

    async def queue() -> None:
        await store.queue_chosen()
        store.set_source(FILES)

    def item_card(item: store_module.WorkshopItem) -> ft.Control:
        palette = palette_for(shell.page)
        on = item.id in chosen
        picture = ft.Image(src=item.picture, fit=ft.BoxFit.COVER, expand=True, error_content=ft.Icon(AppIcon.NO_PICTURE)) \
            if item.picture else ft.Icon(AppIcon.PACKAGE, size=Size.ICON_EMPTY, color=palette.outline)
        return ft.Card(key=item.id, bgcolor=palette.primary_container if on else palette.card, content=ft.Container(
            on_click=lambda _e: toggle(item.id), padding=Space.SM, ink=True, content=ft.Column(spacing=Space.XS, controls=[
                ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=picture),
                ft.Row(spacing=0, controls=[
                    ft.Column(expand=True, tight=True, spacing=0, controls=[
                        ft.Text(item.title, style=text_style(TYPE.label), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        note(shell, f"{item.id} · {_size(item.size)}", lines=1)]),
                    ft.Checkbox(value=on, on_change=lambda _e: toggle(item.id))])])))

    everything = tuple(i.id for i in state.workshop)
    return ft.Column(expand=True, spacing=Space.MD, controls=[
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            note(shell, state.workshop_path, lines=1),
            ft.TextButton(tr("Select none", "取消全选", "選択解除") if chosen else tr("Select all", "全选", "すべて選択"),
                          on_click=lambda _e: store.choose(() if chosen else everything)),
            ft.IconButton(icon=AppIcon.RESCAN, tooltip=tr("Scan again", "重新扫描", "再スキャン"),
                          on_click=lambda _e: run(store.scan_workshop)), pick,
            ft.FilledButton(tr(f"Add {len(chosen)} to the queue", f"将 {len(chosen)} 项加入队列", f"{len(chosen)} 件をキューに追加"),
                            icon=AppIcon.ADD_FOLDER, disabled=not chosen or store.busy, on_click=lambda _e: run(queue))]),
        ft.GridView(expand=True, max_extent=Size.CARD, child_aspect_ratio=0.85, spacing=Space.MD, run_spacing=Space.MD,
                    controls=[item_card(i) for i in state.workshop])])


@ft.component
def ExtractPage():
    shell = use_shell()
    state, _ = ft.use_state(shell.extract.state)
    sources = choice(state.source, {FILES: tr("Files", "本地文件", "ファイル"),
                                    WORKSHOP: tr("Steam Workshop", "Steam 创意工坊", "Steam ワークショップ")},
                     shell.extract.set_source)
    body = _files(shell) if state.source == FILES else _workshop(shell)
    actions = _add_buttons(shell) if state.source == FILES and state.tasks else []
    if edition.remote():  # Steam is on the user's computer
        sources, body = ft.Container(), _files(shell)
    return page_frame(shell, tr("Extract", "解包", "展開"), ft.Container(
        expand=True, padding=ft.Padding.only(bottom=Space.LG), content=body), actions=[sources, *actions])
