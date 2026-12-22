"""The preview: a stage with the model, a control bar and a side panel."""
from __future__ import annotations

import io
import os
from functools import cache

import flet as ft
from PIL import Image

from ... import edition
from ...config import app_config
from ...core.models import IMAGE, LIVE2D, SPINE
from ...i18n import tr
from ...presentation.viewport import STEP
from .. import routes
from ..components.export_dialog import show_export
from ..components.filmstrip import Filmstrip
from ..components.form import badge, hint, note, reveal_look, text_input
from ..components.page_frame import message
from ..components.split_handle import SplitHandle
from ..components.stage import backdrop, backdrop_menu, player_layer, scroll_zoom
from ..components.stage_bar import stage_bar
from ..icons import AppIcon, StateIcon
from ..services import pictures
from ..stores.app_state import use_shell
from ..stores.viewer import EMPTY, FAILED, LOADING, READY
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

SPEEDS = (0.25, 0.5, 1.0, 1.5, 2.0)
TIMELINE_HEIGHT = 24
LONGEST = 60.0  # seconds offered for an animation that does not say its length


# ── the stage ────────────────────────────────────────────────────────────────


def _stage(shell) -> ft.Control:
    store = shell.viewer
    state = store.state

    def on_pan(event: ft.DragUpdateEvent) -> None:
        if event.local_delta is not None:
            store.pan(event.local_delta.x, event.local_delta.y)

    layers: list[ft.Control] = []
    if store.player is not None and state.phase != FAILED:
        layers.append(player_layer(store))
    if state.phase == LOADING:
        layers.append(ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=ft.ProgressRing()))
    return ft.Container(
        expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, state.backdrop),
        content=ft.GestureDetector(
            expand=True,
            drag_interval=16,
            hover_interval=33,
            on_size_change=lambda e: store.stage_resized(e.width, e.height),
            on_pan_update=on_pan,
            on_scroll=scroll_zoom(store),
            on_double_tap=lambda _e: store.fit(),
            on_hover=(lambda e: store.look_at(e.local_position.x, e.local_position.y))
            if state.kind == LIVE2D and "follow_pointer" in state.effects else None,
            content=ft.Stack(expand=True, alignment=ft.Alignment.CENTER, controls=layers),
        ),
    )


@cache
def _picture_data(path: str, _stamp: int) -> tuple[bytes | str, str]:
    """What the client can show, and "size · format". It never reads PSD, and TGA and BMP only on some systems."""
    with Image.open(path) as image:
        details = f"{image.width} × {image.height} · {image.format}"
        if image.format not in ("TGA", "BMP", "PSD"):
            return pictures.source(path), details
        data = io.BytesIO()
        image.convert("RGBA").save(data, "PNG")
        return data.getvalue(), details


def _picture(path: str) -> tuple[bytes | str, str]:
    try:
        return _picture_data(path, os.stat(path).st_mtime_ns)
    except (OSError, ValueError) as exc:
        return path, str(exc)


def _picture_stage(shell) -> ft.Control:
    """A still picture: scroll to zoom, drag to move."""
    state = shell.viewer.state
    data, _details = _picture(state.path)
    return ft.Container(
        expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, state.backdrop),
        content=ft.InteractiveViewer(key=state.path, expand=True, min_scale=0.2, max_scale=20, content=ft.Image(
            src=data, fit=ft.BoxFit.CONTAIN, expand=True,
            error_content=message(shell, AppIcon.NO_PICTURE, tr("Could not read the picture", "无法读取图片", "画像を読み取れません")))))


def _button(shell, icon, tip: str, action, *, on: bool = False, disabled: bool = False) -> ft.Control:
    return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action(),
                         icon_color=palette_for(shell.page).primary if on and not disabled else None)


def _filmstrip_button(shell) -> ft.Control:
    on = app_config.get("filmstrip")
    return _button(shell, StateIcon.FILMSTRIP.pick(on), hint(tr("Other models", "其他模型（缩略图）", "ほかのモデル"), "next_model"),
                   shell.viewing.toggle_filmstrip, on=on)


def _steps(shell) -> tuple[ft.Control, ft.Control]:
    run, off = shell.page.run_task, len(shell.viewing.neighbours()) < 2
    return (_button(shell, AppIcon.PREVIOUS, hint(tr("Previous", "上一个", "前へ"), "previous_model"), lambda: run(shell.viewing.step, -1), disabled=off),
            _button(shell, AppIcon.NEXT, hint(tr("Next", "下一个", "次へ"), "next_model"), lambda: run(shell.viewing.step, 1), disabled=off))


def _reveal_item(shell) -> list[ft.PopupMenuItem]:
    state = shell.viewer.state
    if state.edited:
        return []  # a temporary copy
    look = reveal_look(tr("Show in the file manager", "在文件管理器中显示", "ファイルマネージャーで表示"))
    return [ft.PopupMenuItem(content=look["tooltip"], icon=look["icon"], on_click=lambda _e: shell.page.run_task(shell.reveal, state.path))]


def _picture_controls(shell) -> ft.Control:
    state = shell.viewer.state
    before, after = _steps(shell)
    return ft.Container(
        bgcolor=palette_for(shell.page).surface, padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM),
        content=ft.Row(height=Size.ROW_DESKTOP, alignment=ft.MainAxisAlignment.CENTER, controls=[
            before, note(shell, _picture(state.path)[1]), after, backdrop_menu(shell, state), _filmstrip_button(shell),
            ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("More", "更多", "その他"), items=_reveal_item(shell))]))


def _more(shell, off: bool) -> ft.Control:
    """What is needed less often than the buttons."""
    store, run = shell.viewer, shell.page.run_task
    state = store.state

    def item(text: str, icon, action, *, checked: bool | None = None) -> ft.PopupMenuItem:
        return ft.PopupMenuItem(content=text, icon=icon, checked=checked, on_click=lambda _e: action())

    items = [
        item(tr("Start again", "重新播放", "最初から"), AppIcon.REPLAY, store.restart),
        item(tr("Mirror", "左右翻转", "左右反転"), None, store.toggle_mirror, checked=state.mirrored),
        item(hint(tr("Zoom in", "放大", "拡大"), "zoom_in"), AppIcon.ZOOM_IN, lambda: store.zoom(STEP)),
        item(hint(tr("Zoom out", "缩小", "縮小"), "zoom_out"), AppIcon.ZOOM_OUT, lambda: store.zoom(1 / STEP)),
        ft.PopupMenuItem()]
    if state.kind == SPINE and not state.edited:
        items.append(item(tr("Convert to another Spine version…", "转换为其他 Spine 版本…", "別の Spine バージョンに変換…"), AppIcon.CONVERT,
                          lambda: run(shell.viewing.convert)))
    return ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("More", "更多", "その他"), disabled=off, items=[*items, *_reveal_item(shell)])


def _controls(shell) -> ft.Control:
    store = shell.viewer
    state = store.state
    off = state.phase != READY
    speed = ft.PopupMenuButton(
        disabled=off, tooltip=tr("Speed", "播放速度", "再生速度"),
        content=ft.Container(padding=Space.SM, content=ft.Text(f"{state.speed:g}×", style=text_style(TYPE.label))),
        items=[ft.PopupMenuItem(content=f"{s:g}×", checked=s == state.speed,
                                on_click=lambda _e, s=s: store.set_speed(s)) for s in SPEEDS])
    playing = not state.paused and not off
    buttons = [
        _button(shell, StateIcon.PLAY_PAUSE.pick(playing), hint(tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), "play"), store.toggle_play, disabled=off),
        speed,
        ft.VerticalDivider(width=Space.LG),
        _button(shell, AppIcon.FIT, hint(tr("Fit (double-click)", "适应窗口（双击画面）", "全体表示（ダブルクリック）"), "zoom_fit"), store.fit, disabled=off),
        ft.Text(f"{state.zoom}%", width=Size.TOUCH_TARGET, style=text_style(TYPE.meta)),
        backdrop_menu(shell, state),
        ft.VerticalDivider(width=Space.LG),
        _button(shell, AppIcon.CAPTURE, tr("Save picture", "保存截图", "画像を保存"), lambda: shell.page.run_task(shell.save_picture), disabled=off),
        _button(shell, AppIcon.EXPORT, tr("Export animation", "导出动画", "アニメーションを書き出す"), lambda: show_export(
            shell, store.player, shell.export_animation, end=min(store.player.duration or 0.0, LONGEST)),
                disabled=off or state.exporting is not None),
        ft.VerticalDivider(width=Space.LG),
        _filmstrip_button(shell),
        _more(shell, off),
    ]
    if state.exporting is not None:
        buttons += [ft.ProgressRing(value=state.exporting, width=Size.ICON, height=Size.ICON),
                    _button(shell, AppIcon.REMOVE, tr("Cancel the export", "取消导出", "書き出しを中止"), store.cancel_export)]
    # Its height is taken from the start: the picture is rendered in the size the stage has before it plays.
    parts: list[ft.Control] = [
        ft.Row(height=TIMELINE_HEIGHT, controls=[store.panels.timeline] if store.panels is not None else []),
        ft.Row(height=Size.ROW_DESKTOP, spacing=0, scroll=ft.ScrollMode.AUTO, alignment=ft.MainAxisAlignment.CENTER, controls=buttons)]
    return ft.Container(bgcolor=palette_for(shell.page).surface, padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM),
                        content=ft.Column(tight=True, spacing=Space.XS, controls=parts))


# ── the side panel ───────────────────────────────────────────────────────────


def _action_list(shell) -> ft.Control:
    store = shell.viewer
    state = store.state
    palette = palette_for(shell.page)
    if not state.actions:
        return message(shell, AppIcon.INFO, tr("No motions", "没有动作", "モーションがありません"))

    def row(action, title) -> ft.Control:
        on = action.index == state.action
        length = f"{action.duration:.1f} s" if action.duration else ""
        return ft.Container(
            key=f"action:{action.index}", height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, ink=True,
            padding=ft.Padding.symmetric(horizontal=Space.MD), bgcolor=palette.primary_container if on else None,
            on_click=lambda _e: store.play_action(action.index), tooltip=title.detail if title.detail != title.text else None,
            content=ft.Row(controls=[
                ft.Text(title.text, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        style=text_style(TYPE.body, color=palette.on_primary_container if on else palette.on_surface)),
                ft.Text(length, style=text_style(TYPE.meta, color=palette.on_surface_variant)),
            ]))

    return ft.ListView(expand=True, spacing=Space.XXS, controls=[row(a, t) for a, t in zip(state.actions, state.titles, strict=True)])


def _effects(shell) -> ft.Control:
    store = shell.viewer
    names = {"react_to_clicks": tr("Answers clicks", "点击互动", "クリックに反応")}
    if store.state.kind == LIVE2D:
        names = {"follow_pointer": tr("Looks at the pointer", "视线跟随", "視線追従"), **names, "auto_blink": tr("Blinks", "眨眼", "まばたき"),
                 "auto_breath": tr("Breathes", "呼吸", "呼吸"), "physics": tr("Physics", "物理", "物理演算")}
    return ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
        ft.Chip(label=label, selected=name in store.state.effects, on_select=lambda _e, n=name: store.toggle_effect(n)) for name, label in names.items()])


def _schemes(shell) -> ft.Control:
    store, run = shell.viewer, shell.page.run_task
    state = store.state
    items = [ft.PopupMenuItem(content=s.name, on_click=lambda _e, s=s: store.apply_scheme(s)) for s in state.schemes]
    items += [ft.PopupMenuItem()] if items else []
    items.append(ft.PopupMenuItem(content=tr("Save the present look…", "保存当前方案…", "現在の設定を保存…"), icon=AppIcon.ADD,
                                  on_click=lambda _e: run(shell.viewing.save_scheme)))
    items += [ft.PopupMenuItem(content=tr(f"Delete “{s.name}”", f"删除「{s.name}」", f"「{s.name}」を削除"), icon=AppIcon.DELETE,
                               on_click=lambda _e, s=s: store.remove_scheme(s.name)) for s in state.schemes]
    count = f" ({len(state.schemes)})" if state.schemes else ""
    return ft.PopupMenuButton(items=items, tooltip=tr("Saved parameters and expression", "保存的参数与表情", "保存したパラメータと表情"), content=ft.Container(
        padding=Space.SM, content=ft.Text(tr("Saved looks", "方案", "プリセット") + count, style=text_style(TYPE.label, color=palette_for(shell.page).primary))))


def _look(shell) -> ft.Control:
    store = shell.viewer
    panels, state = store.panels, store.state
    live2d = state.kind == LIVE2D
    parts: list[ft.Control] = []
    if state.skins:
        parts += [ft.Text(tr("Expression", "表情", "表情") if live2d else tr("Skin", "皮肤", "スキン"), style=text_style(TYPE.label)),
                  ft.Row(controls=[panels.look])]
    parts.append(_effects(shell))
    if panels.parameters is not None:
        parts += [
            ft.Divider(height=1),
            ft.Row(spacing=0, controls=[
                ft.Text(tr("Parameters", "参数", "パラメータ"), expand=True, style=text_style(TYPE.label)), _schemes(shell),
                _button(shell, AppIcon.REPLAY, tr("Let the motion move all of them again", "全部恢复为跟随动作", "すべてモーションに戻す"), store.release_parameters,
                        disabled=not state.held)]),
            text_input(shell, tr("Search parameters", "搜索参数", "パラメータを検索"), state.parameter_search, on_change=store.search_parameters,
                       prefix_icon=AppIcon.SEARCH, key="parameters"),
            ft.Row(expand=True, controls=[panels.parameters])]
    return ft.Column(expand=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=parts)


def _contents(shell) -> ft.Control:
    """The other models and pictures of the opened folder, package or archive."""
    store, run = shell.viewer, shell.page.run_task
    state = store.state
    palette = palette_for(shell.page)

    def row(item) -> ft.Control:
        on = str(item.path) == state.path
        return ft.Container(
            key=f"item:{item.path}", height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, ink=True, tooltip=item.name,
            padding=ft.Padding.symmetric(horizontal=Space.MD), bgcolor=palette.primary_container if on else None,
            on_click=lambda _e: run(store.show, item),
            content=ft.Row(controls=[
                ft.Icon(AppIcon.PICTURE if item.kind == IMAGE else AppIcon.MODEL, size=Size.ICON_SM),
                ft.Text(item.name, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(
                    TYPE.body, color=palette.on_primary_container if on else palette.on_surface))]))

    parts: list[ft.Control] = [ft.ListView(expand=True, spacing=Space.XXS, controls=[row(i) for i in state.items])]
    if state.temporary:
        parts.insert(0, ft.OutlinedButton(tr("Save the contents…", "保存全部内容…", "内容を保存…"), icon=AppIcon.SAVE,
                                          on_click=lambda _e: run(shell.save_source)))
    return ft.Column(expand=True, spacing=Space.SM, controls=parts)


def _inspector(shell, width: float | None, *, visible: bool) -> ft.Control:
    store = shell.viewer
    state = store.state
    palette = palette_for(shell.page)
    body: ft.Control = ft.Container()
    model = state.kind != IMAGE
    several = len(state.items) > 1 or state.temporary
    tab = "contents" if not model or (state.tab == "contents" and several) else \
        "actions" if state.tab == "contents" else state.tab
    if tab == "contents":
        body = _contents(shell)
    elif store.panels is not None and state.phase == READY:
        body = {"actions": lambda: _action_list(shell), "look": lambda: _look(shell),
                "structure": lambda: store.panels.structure}[tab]()

    def choose(event: ft.Event) -> None:
        state.tab = next(iter(event.control.selected), "actions")

    tabs = [("actions", tr("Motions", "动作", "動作")), ("look", tr("Look", "外观", "外観")),
            ("structure", tr("Parts", "结构", "構造"))] if model else []
    if several or not model:
        tabs.append(("contents", tr("Files", "内容", "内容")))

    return ft.Container(width=width, expand=width is None, bgcolor=palette.surface, visible=visible,
                        padding=ft.Padding.only(left=Space.SM, right=Space.LG, top=Space.SM, bottom=Space.MD),
                        content=ft.Column(expand=True, spacing=Space.MD, controls=[
                            ft.SegmentedButton(
                                selected=[tab], show_selected_icon=False, on_change=choose, visible=len(tabs) > 1,
                                segments=[ft.Segment(value=v, label=label) for v, label in tabs]),
                            ft.Container(expand=True, content=body),
                        ]))


def _bar(shell) -> ft.Control:
    state, run = shell.viewer.state, shell.page.run_task
    marks = [badge(shell, tr("Edited", "编辑后", "編集後"), "info", tr("With the changes made in the editor", "包含编辑器中的修改", "エディターでの変更を含みます"))] \
        if state.edited else []
    detail = ft.Text("  ·  ".join(state.problems), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip="\n".join(state.problems),
                     style=text_style(TYPE.meta, color=palette_for(shell.page).warning.fg)) if state.problems else None
    return stage_bar(shell, state, marks=marks, detail=detail, visible=not shell.state.immersive, right=[
        ft.PopupMenuButton(icon=AppIcon.OPEN_FILE, tooltip=tr("Open", "打开", "開く"), items=[
            ft.PopupMenuItem(content=tr("File…", "文件…", "ファイル…"), icon=AppIcon.OPEN_FILE, on_click=lambda _e: run(shell.pick_model)),
            ft.PopupMenuItem(content=tr("Folder…", "文件夹…", "フォルダー…"), icon=AppIcon.FOLDER, on_click=lambda _e: run(shell.open_folder))]),
        _button(shell, AppIcon.IMMERSIVE, hint(tr("Only the model", "只看模型", "モデルだけを表示"), "immersive"), lambda: shell.viewing.set_immersive(True))])


@ft.component
def ViewerPage():
    shell = use_shell()
    store = shell.viewer
    state, _ = ft.use_state(store.state)
    width, set_width = ft.use_state(float(app_config.get("inspector_width")))
    dragged = ft.use_ref(width)
    run = shell.page.run_task
    if state.phase == EMPTY:
        return message(
            shell, AppIcon.MODEL, tr("Nothing open", "尚未打开模型", "モデルが開かれていません"),
            tr("Pick a model in the library, or open a picture, LPK/WPK package, ZIP or model. For a model choose all of its files, or a ZIP of them.",
               "在资源库里选择模型，或打开图片、LPK/WPK 资源包、ZIP、模型。打开模型时请同时选中它的全部文件，或选择打包好的 ZIP。",
               "ライブラリから選ぶか、画像・LPK/WPK・ZIP・モデルを開いてください。モデルはすべてのファイルを選ぶか、ZIP にまとめてください。") if edition.remote() else
            tr("Pick a model in the library, or open a model, picture, LPK/WPK package, archive or folder.",
               "在资源库里选择模型，或打开模型、图片、LPK/WPK 资源包、压缩包、文件夹。",
               "ライブラリから選ぶか、モデル・画像・LPK/WPK・アーカイブ・フォルダーを開いてください。"),
            actions=[ft.OutlinedButton(tr("Library", "资源库", "ライブラリ"), icon=AppIcon.MODEL, on_click=lambda _e: shell.select(routes.LIBRARY)),
                     ft.OutlinedButton(tr("Open folder", "打开文件夹", "フォルダーを開く"), icon=AppIcon.FOLDER,
                                       on_click=lambda _e: run(shell.open_folder)), ft.FilledButton(tr("Open file", "打开文件", "ファイルを開く"), icon=AppIcon.OPEN_FILE,
                                     on_click=lambda _e: run(shell.pick_model))])
    if state.phase == FAILED:
        actions: list[ft.Control] = [ft.OutlinedButton(tr("Try again", "重试", "再試行"), icon=AppIcon.RESCAN,
                                                       on_click=lambda _e: run(store.reopen))]
        if state.needs_live2d and shell.state.runtimes is not None and shell.state.runtimes.live2d_offered:
            actions.append(ft.FilledButton(tr("Set up Live2D", "启用 Live2D", "Live2D を有効化"),
                                           on_click=lambda _e: run(shell.set_up_live2d)))
        return message(shell, AppIcon.ERROR, tr(f"Could not open {state.name}", f"无法打开 {state.name}",
                                                f"{state.name} を開けません"), state.error, actions=actions, danger=True)

    view = shell.state.layout
    shown = view.inspector_width(width)

    def drag(dx: float) -> None:
        dragged.current = view.inspector_width(dragged.current - dx)
        set_width(dragged.current)

    # Panels are hidden, not taken out: a player that moves to another place in the page starts again.
    panels = not shell.state.immersive
    still = state.kind == IMAGE and state.phase == READY
    leave = ft.Container(
        right=Space.MD, top=Space.MD, visible=not panels, opacity=0.6, bgcolor=palette_for(shell.page).container, border_radius=Radius.FULL,
        content=_button(shell, AppIcon.IMMERSIVE_END, tr("Show the panels again  Esc", "恢复面板  Esc", "パネルを表示  Esc"), lambda: shell.viewing.set_immersive(False)))
    stage = ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        ft.Stack(expand=True, controls=[
            ft.Container(left=0, top=0, right=0, bottom=0, content=_picture_stage(shell) if still else _stage(shell)), leave]),
        ft.Container(visible=panels, content=_picture_controls(shell) if still else _controls(shell)),
        ft.Container(visible=panels and app_config.get("filmstrip"), content=Filmstrip())])
    if view.side_panel:
        body: ft.Control = ft.Row(expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            stage, ft.Container(visible=panels, content=SplitHandle(
                drag, lambda: app_config.set("inspector_width", int(dragged.current)), width=Space.SM)),
            _inspector(shell, shown, visible=panels)])
    else:
        body = ft.Column(expand=True, spacing=0, controls=[
            ft.Container(expand=3, content=stage), ft.Container(expand=2, visible=panels, content=_inspector(shell, None, visible=True))])
    return ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[_bar(shell), body])
