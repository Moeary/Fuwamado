"""The bar above the stage; looking and changing share its left half."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...core.models import IMAGE, SPINE
from ...i18n import tr
from ...presentation.library_view import kind_label
from .. import routes
from ..icons import AppIcon
from ..stores.desktop import MOST
from ..stores.tasks import MOTION, PARTS, TASKS, TEXTURES
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from . import command_palette
from .form import badge

LOOK, CHANGE = "look", "change"


def stage_mark(shell, text: str, kind: str, tooltip: str = "") -> ft.Control:
    """Keep the model name legible beside the mode switch on a narrow phone."""
    if not shell.state.layout.minimal_bar:
        return badge(shell, text, kind, tooltip)
    palette = palette_for(shell.page)
    role = palette.warning if kind == "warning" else palette.info
    return ft.Container(width=Space.SM, height=Space.SM, bgcolor=role.fg, border_radius=Radius.FULL, tooltip=tooltip or text)


def mode_switch(shell, *, disabled: bool = False) -> ft.Control:
    now = CHANGE if shell.stage == routes.EDITOR else LOOK

    def go(_event) -> None:
        shell.page.run_task(shell.viewing.look if now == CHANGE else shell.viewing.edit)

    return ft.SegmentedButton(
        selected=[now], show_selected_icon=False, disabled=disabled, on_change=go,
        style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=Space.SM)) if shell.state.layout.tight_header else None,
        tooltip=tr("Changes are made to a copy; your files stay as they are", "修改在副本上进行，不改动原文件", "変更はコピーに対して行われます"),
        segments=[ft.Segment(value=LOOK, label=tr("Look", "看", "見る")), ft.Segment(value=CHANGE, label=tr("Change", "改", "編集"))])


def return_button(shell):
    label = tr("Cancel placement", "取消放置", "配置を中止") if shell.state.placing else tr("Back to tool", "返回工具", "ツールに戻る")
    return ft.IconButton(key="stage-back", icon=ft.Icon(AppIcon.BACK, semantics_label=label),
                         tooltip=label, on_click=lambda _e: shell.go_back())


def _actions(shell, state, busy):
    """The two main exits from a ready stage are reachable without opening a menu."""
    run, layout = shell.page.run_task, shell.state.layout
    editor = shell.stage == routes.EDITOR

    def button(key, text, icon, action, *, primary=False, disabled=False):
        args = dict(key=key, disabled=busy or disabled, on_click=lambda _e: action())
        if not layout.action_labels:
            if shell.state.placing and primary and not layout.minimal_bar:
                name = tr("Preview", "预览", "確認") if key == "preview-placement" else tr("Place", "放置", "配置")
                return ft.FilledTonalButton(name, tooltip=text, **args)
            if key == "arrange" and not layout.minimal_bar and not (editor and layout.tight_header):
                return ft.TextButton(text, style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=Space.SM)), **args)
            return ft.IconButton(icon=ft.Icon(icon, semantics_label=text), tooltip=text,
                                 icon_color=palette_for(shell.page).primary if primary else None, **args)
        return ft.FilledTonalButton(text, icon=icon, **args) if primary else ft.TextButton(text, icon=icon, **args)

    items = [] if shell.state.placing else [button("arrange", tr("Arrange", "编排", "構成"), AppIcon.CAST, shell.arrange)]
    if edition.android_wallpaper() and state.kind == SPINE:
        items.append(button("place-model", tr("Preview wallpaper", "预览动态壁纸", "壁紙をプレビュー"), AppIcon.BACKDROP,
                            lambda: run(shell.editing.export_android, True) if editor else run(shell.viewing.wallpaper), primary=True))
    elif editor and shell.state.placing and not edition.remote():
        items.append(button("preview-placement", tr("Preview before placing", "预览后放置", "配置前に確認"), AppIcon.START,
                            lambda: run(shell.viewing.look), primary=True))
    elif not editor and shell.desktop.offered():
        desktop = shell.desktop.state
        if len(desktop.pets) >= MOST:
            items.append(button("manage-desktop", tr("Manage desktop", "管理桌面模型", "デスクトップを管理"), AppIcon.DESKTOP,
                                lambda: shell.enter(routes.DESKTOP), primary=True))
        else:
            items.append(button("place-model", tr("Set on wallpaper", "放到壁纸层", "壁紙で再生"), AppIcon.BACKDROP,
                                lambda: run(shell.place_model), primary=True, disabled=desktop.opening))
    return items


def task_switch(shell) -> ft.Control:
    store = shell.editor
    names = {MOTION: tr("Animate", "做动作", "動き"), TEXTURES: tr("Paint", "改贴图", "テクスチャ"), PARTS: tr("Parts", "调部件", "パーツ")}
    return ft.SegmentedButton(selected=[store.state.task], show_selected_icon=False, on_change=lambda e: store.set_task(next(iter(e.control.selected))),
                              style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=Space.XS)) if shell.state.layout.small_inspector else None,
                              segments=[ft.Segment(value=task, label=names[task]) for task in TASKS])


def inspector(shell, rows: list[ft.Control]) -> ft.Control:
    """Keep a scrollable list inside a scrollable inspector on short screens.

    In an unbounded column an expanded list has no height. Give each list a
    viewport and leave the rest of the form free to grow as tools open.
    """
    view = shell.state.layout
    if view.small_inspector:
        rows = [ft.Container(height=view.inspector_list_height(), content=row) if getattr(row, "expand", False) else row
                for row in rows]
    return ft.Column(expand=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                     scroll=ft.ScrollMode.AUTO if view.small_inspector else None, controls=rows)


def stage_bar(shell, state, *, marks: list[ft.Control], detail: ft.Control | None, right: list[ft.Control], visible: bool = True) -> ft.Control:
    """``marks`` stand beside the model's name, ``detail`` below it."""
    title = [ft.Text(state.name, expand=True, expand_loose=True, style=text_style(TYPE.subtitle), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=state.path)]
    if state.kind and shell.state.layout.toolbar and not getattr(state, "busy", None):
        version = getattr(state, "version", "")
        title.append(badge(shell, f"{kind_label(state.kind)} {version}".strip()))
    layout = shell.state.layout
    busy = bool(getattr(state, "busy", "")) or getattr(state, "exporting", None) is not None
    if state.kind and state.kind != IMAGE and state.phase == "ready":
        if layout.toolbar or (not layout.tight_header and shell.stage == routes.VIEWER):
            right = [command_palette.button(shell, disabled=busy), *right]
        if not busy or not layout.tight_header:
            right = [*_actions(shell, state, busy), *right]
    lead = [return_button(shell)] if shell.state.returning or shell.state.placing else []
    return ft.Container(
        visible=visible, bgcolor=palette_for(shell.page).surface, height=Size.STAGE_BAR,
        padding=ft.Padding.only(left=Space.XS if lead else Space.LG, right=Space.XS if layout.compact else Space.LG),
        content=ft.Row(spacing=0 if layout.compact else Space.SM, controls=[
            *lead,
            ft.Column(expand=True, tight=True, spacing=0, controls=[ft.Row(spacing=Space.SM, controls=[*title, *marks]), *([detail] if detail else [])]),
            mode_switch(shell, disabled=state.kind == IMAGE or busy or bool(shell.editor.state.busy)), *right]))
