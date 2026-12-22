"""The bar above the stage; looking and changing share its left half."""
from __future__ import annotations

import flet as ft

from ...core.models import IMAGE
from ...i18n import tr
from ...presentation.library_view import kind_label
from .. import routes
from ..stores.tasks import MOTION, PARTS, TASKS, TEXTURES
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space
from .form import badge

LOOK, CHANGE = "look", "change"


def mode_switch(shell, *, disabled: bool = False) -> ft.Control:
    now = CHANGE if shell.state.destination == routes.EDITOR else LOOK

    def go(_event) -> None:
        shell.page.run_task(shell.viewing.look if now == CHANGE else shell.viewing.edit)

    return ft.SegmentedButton(
        selected=[now], show_selected_icon=False, disabled=disabled, on_change=go,
        tooltip=tr("Changes are made to a copy; your files stay as they are", "修改在副本上进行，不改动原文件", "変更はコピーに対して行われます"),
        segments=[ft.Segment(value=LOOK, label=tr("Look", "看", "見る")), ft.Segment(value=CHANGE, label=tr("Change", "改", "編集"))])


def task_switch(shell) -> ft.Control:
    store = shell.editor
    names = {MOTION: tr("Animate", "做动作", "動き"), TEXTURES: tr("Paint", "改贴图", "テクスチャ"), PARTS: tr("Parts", "调部件", "パーツ")}
    return ft.SegmentedButton(selected=[store.state.task], show_selected_icon=False, on_change=lambda e: store.set_task(next(iter(e.control.selected))),
                              segments=[ft.Segment(value=task, label=names[task]) for task in TASKS])


def stage_bar(shell, state, *, marks: list[ft.Control], detail: ft.Control | None, right: list[ft.Control], visible: bool = True) -> ft.Control:
    """``marks`` stand beside the model's name, ``detail`` below it."""
    title = [ft.Text(state.name, style=text_style(TYPE.subtitle), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=state.path)]
    if state.kind and not shell.state.layout.compact:
        version = getattr(state, "version", "")
        title.append(badge(shell, f"{kind_label(state.kind)} {version}".strip()))
    return ft.Container(
        visible=visible, bgcolor=palette_for(shell.page).surface, height=Size.STAGE_BAR, padding=ft.Padding.only(left=Space.LG, right=Space.XS if shell.state.layout.compact else Space.LG),
        content=ft.Row(spacing=0 if shell.state.layout.compact else Space.SM, controls=[
            ft.Column(expand=True, tight=True, spacing=0, controls=[ft.Row(spacing=Space.SM, controls=[*title, *marks]), *([detail] if detail else [])]),
            mode_switch(shell, disabled=state.kind == IMAGE), *right]))
