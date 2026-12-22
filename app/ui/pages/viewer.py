"""The preview: a stage with the model, a control bar and a side panel."""
from __future__ import annotations

import io
import os
from functools import cache

import flet as ft
from PIL import Image

from ... import edition
from ...config import app_config
from ...core.models import IMAGE, LIVE2D
from ...i18n import tr
from ...presentation.library_view import kind_label
from ..components.export_dialog import show_export
from ..components.form import note, reveal_look
from ..components.page_frame import message
from ..components.split_handle import SplitHandle
from ..components.stage import backdrop, backdrop_menu, player_layer, scroll_zoom, zoom_buttons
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
            if state.kind == LIVE2D and state.follow else None,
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


def _picture_controls(shell) -> ft.Control:
    store, run = shell.viewer, shell.page.run_task
    state = store.state
    several = len(state.items) > 1
    return ft.Container(
        bgcolor=palette_for(shell.page).surface, padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM),
        content=ft.Row(height=Size.ROW_DESKTOP, alignment=ft.MainAxisAlignment.CENTER, controls=[
            ft.IconButton(icon=AppIcon.PREVIOUS, disabled=not several, tooltip=tr("Previous", "上一个", "前へ"),
                          on_click=lambda _e: run(store.step, -1)),
            note(shell, _picture(state.path)[1]),
            ft.IconButton(icon=AppIcon.NEXT, disabled=not several, tooltip=tr("Next", "下一个", "次へ"),
                          on_click=lambda _e: run(store.step, 1)),
            backdrop_menu(state, store.set_backdrop),
            ft.IconButton(**reveal_look(tr("Show in the file manager", "在文件管理器中显示", "ファイルマネージャーで表示")),
                          on_click=lambda _e: run(shell.reveal, state.path))]))


def _controls(shell) -> ft.Control:
    store = shell.viewer
    state = store.state
    palette = palette_for(shell.page)
    off = state.phase != READY

    def button(icon, tip: str, action, *, on: bool = False, disabled: bool = off) -> ft.Control:
        return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action(),
                             icon_color=palette.primary if on and not disabled else None)

    speed = ft.PopupMenuButton(
        disabled=off, tooltip=tr("Speed", "播放速度", "再生速度"),
        content=ft.Container(padding=Space.SM, content=ft.Text(f"{state.speed:g}×", style=text_style(TYPE.label))),
        items=[ft.PopupMenuItem(content=f"{s:g}×", checked=s == state.speed,
                                on_click=lambda _e, s=s: store.set_speed(s)) for s in SPEEDS])
    playing = not state.paused and not off
    buttons = [
        button(StateIcon.PLAY_PAUSE.pick(playing), tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), store.toggle_play),
        button(AppIcon.REPLAY, tr("Start again", "重新播放", "最初から"), store.restart),
        speed,
        ft.VerticalDivider(width=Space.LG),
        *zoom_buttons(store, disabled=off),
        ft.VerticalDivider(width=Space.LG),
        button(AppIcon.MIRROR, tr("Mirror", "左右翻转", "左右反転"), store.toggle_mirror, on=state.mirrored),
        backdrop_menu(state, store.set_backdrop),
        button(AppIcon.CAPTURE, tr("Save picture", "保存截图", "画像を保存"),
               lambda: shell.page.run_task(shell.save_picture)),
        button(AppIcon.EDIT, tr("Edit a copy", "编辑（副本）", "コピーを編集"),
               lambda: shell.page.run_task(shell.editing.open, state.path)),
        button(AppIcon.EXPORT, tr("Export animation", "导出动画", "アニメーションを書き出す"), lambda: show_export(
            shell, store.player, shell.export_animation, end=min(store.player.duration or 0.0, LONGEST)),
               disabled=off or state.exporting is not None),
    ]
    if state.exporting is not None:
        buttons += [ft.ProgressRing(value=state.exporting, width=Size.ICON, height=Size.ICON),
                    button(AppIcon.REMOVE, tr("Cancel the export", "取消导出", "書き出しを中止"), store.cancel_export)]
    if state.kind == LIVE2D:
        buttons.insert(10, button(StateIcon.FOLLOW.pick(state.follow), tr("Look at the pointer", "视线跟随", "視線追従"),
                                  store.toggle_follow, on=state.follow))
    # Its height is taken from the start: the picture is rendered in the size the stage has before it plays.
    parts: list[ft.Control] = [
        ft.Row(height=TIMELINE_HEIGHT, controls=[store.panels.timeline] if store.panels is not None else [])]
    parts.append(ft.Row(height=Size.ROW_DESKTOP, spacing=0, scroll=ft.ScrollMode.AUTO,
                        alignment=ft.MainAxisAlignment.CENTER, controls=buttons))
    return ft.Container(bgcolor=palette.surface, padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM),
                        content=ft.Column(tight=True, spacing=Space.XS, controls=parts))


# ── the side panel ───────────────────────────────────────────────────────────


def _action_list(shell) -> ft.Control:
    store = shell.viewer
    state = store.state
    palette = palette_for(shell.page)
    if not state.actions:
        return message(shell, AppIcon.INFO, tr("No motions", "没有动作", "モーションがありません"))

    def row(action) -> ft.Control:
        on = action.index == state.action
        length = f"{action.duration:.1f} s" if action.duration else ""
        return ft.Container(
            key=f"action:{action.index}", height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, ink=True,
            padding=ft.Padding.symmetric(horizontal=Space.MD), bgcolor=palette.primary_container if on else None,
            on_click=lambda _e: store.play_action(action.index),
            content=ft.Row(controls=[
                ft.Text(action.label, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        style=text_style(TYPE.body, color=palette.on_primary_container if on else palette.on_surface)),
                ft.Text(length, style=text_style(TYPE.meta, color=palette.on_surface_variant)),
            ]))

    return ft.ListView(expand=True, spacing=Space.XXS, controls=[row(a) for a in state.actions])


def _look(shell) -> ft.Control:
    store = shell.viewer
    panels = store.panels
    live2d = store.state.kind == LIVE2D
    parts: list[ft.Control] = [
        ft.Text(tr("Expression", "表情", "表情") if live2d else tr("Skin", "皮肤", "スキン"), style=text_style(TYPE.label)),
        ft.Row(controls=[panels.look]),
    ]
    if panels.parameters is not None:
        parts += [ft.Divider(height=Space.XL), ft.Text(tr("Parameters", "参数", "パラメータ"), style=text_style(TYPE.label)),
                  panels.parameters]
    return ft.Column(expand=True, spacing=Space.SM, scroll=ft.ScrollMode.AUTO, controls=parts)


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


def _inspector(shell, width: float | None) -> ft.Control:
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

    version = f" {state.version}" if state.version else ""
    header = [
        ft.Text(state.name, style=text_style(TYPE.subtitle), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                tooltip=state.path),
        ft.Text(f"{kind_label(state.kind)}{version}" if state.kind else "",
                style=text_style(TYPE.meta, color=palette.on_surface_variant)),
    ]
    if state.problems:
        header.append(ft.Text("\n".join(state.problems), max_lines=3, overflow=ft.TextOverflow.ELLIPSIS,
                              tooltip="\n".join(state.problems), style=text_style(TYPE.meta, color=palette.warning.fg)))
    return ft.Container(width=width, expand=width is None, bgcolor=palette.surface,
                        padding=ft.Padding.only(left=Space.SM, right=Space.LG, top=Space.LG, bottom=Space.MD),
                        content=ft.Column(expand=True, spacing=Space.MD, controls=[
                            ft.Row(vertical_alignment=ft.CrossAxisAlignment.START, controls=[
                                ft.Column(tight=True, expand=True, spacing=Space.XXS, controls=header),
                                ft.IconButton(icon=AppIcon.OPEN_FILE, tooltip=tr("Open file", "打开文件", "ファイルを開く"),
                                              on_click=lambda _e: shell.page.run_task(shell.pick_model))]),
                            ft.SegmentedButton(
                                selected=[tab], show_selected_icon=False, on_change=choose, visible=len(tabs) > 1,
                                segments=[ft.Segment(value=v, label=label) for v, label in tabs]),
                            ft.Container(expand=True, content=body),
                        ]))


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
            actions=[ft.OutlinedButton(tr("Open folder", "打开文件夹", "フォルダーを開く"), icon=AppIcon.FOLDER,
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

    stage = ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=
                      [_picture_stage(shell), _picture_controls(shell)] if state.kind == IMAGE and state.phase == READY else
                      [_stage(shell), _controls(shell)])
    if not view.side_panel:
        return ft.Column(expand=True, spacing=0, controls=[
            ft.Container(expand=3, content=stage), ft.Container(expand=2, content=_inspector(shell, None))])
    return ft.Row(expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        stage,
        SplitHandle(drag, lambda: app_config.set("inspector_width", int(dragged.current)), width=Space.SM),
        _inspector(shell, shown),
    ])
