"""Try, order and combine the expressions or skins that ship with a model."""
from __future__ import annotations

from dataclasses import replace

import flet as ft

from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation.playback import look_choice, look_layers
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note
from .stage_panel import stage_dialog, stage_form


class LayerSelection:
    """The renderer shows changes immediately. Dismissing without Apply restores the previous choice."""
    def __init__(self, shell, editor: bool):
        self.viewer = None if editor else shell.viewer
        self.doc = shell.editor.doc if editor else None
        self.live = (shell.editor if editor else shell.viewer).state.kind == LIVE2D
        if editor:
            self.names = self.doc.state.expressions if self.live else tuple(self.doc.session.skin_names)
            choice = self.doc.state.dynamics.expression if self.live else self.doc.state.skin
        else:
            self.names = self.viewer.state.skins
            choice = self.viewer.current_look()
        self.player = self.viewer.player if self.viewer else self.doc.player
        self.before = look_layers(choice, self.names)
        if not self.before and self.names and not self.live:
            self.before = (self.names[0],)
        self.current = self.before
        self.done = False

    def apply(self, shell, names):
        if self.done:
            return
        value = look_choice(names, self.names)
        if not self.live and not value:
            value = next(iter(self.names), "")
        self.current = look_layers(value)
        if self.viewer:
            if self.viewer.player is self.player:
                self.viewer.set_layers(value)
        elif shell.editor.doc is self.doc:
            if self.live:
                self.doc.set_dynamics(replace(self.doc.state.dynamics, expression=value))
            else:
                self.doc.set_skin(value)

    def close(self, shell, *, accept=False):
        if not accept and self.current != self.before:
            self.apply(shell, self.before)
        self.done = True


@ft.component
def LayerPicker(edit):
    shell = use_shell()
    layout, palette = shell.state.layout, palette_for(shell.page)
    selected, select = ft.use_state(edit.current)
    query, search = ft.use_state("")
    width = layout.dialog_width(410)
    visible = [n for n in edit.names if all(word in n.casefold() for word in query.casefold().split())]

    def update(names):
        edit.apply(shell, names)
        select(edit.current)

    def choose(name):
        update(tuple(n for n in selected if n != name) if name in selected else (*selected, name))

    def move(i, offset):
        ordered = list(selected)
        ordered.insert(i + offset, ordered.pop(i))
        update(tuple(ordered))

    def end(accept):
        edit.close(shell, accept=accept)
        shell.dismiss_dialog()

    def label(text):
        return ft.Text(text, tooltip=text, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label))

    def layer(i, name):
        return ft.Container(key=f"layer:{name}", bgcolor=palette.lowest, border_radius=Radius.CONTROL,
                            padding=ft.Padding.only(left=Space.SM), content=ft.Row(spacing=0, controls=[
            label(f"{i + 1} · {name}"),
            ft.IconButton(AppIcon.UP, tooltip=tr("Earlier", "向前移", "前へ"), disabled=i == 0, on_click=lambda _e: move(i, -1)),
            ft.IconButton(AppIcon.DOWN, tooltip=tr("Later", "向后移", "後ろへ"), disabled=i + 1 == len(selected), on_click=lambda _e: move(i, 1)),
            ft.IconButton(AppIcon.REMOVE, tooltip=tr("Remove", "移除", "外す"), disabled=not edit.live and len(selected) == 1,
                          on_click=lambda _e: choose(name))]))

    def row(name):
        return ft.Row(key=f"look:{name}", spacing=Space.XS, controls=[
            ft.Checkbox(value=name in selected, on_change=lambda _e: choose(name)),
            ft.Container(expand=True, on_click=lambda _e: choose(name),
                         content=ft.Text(name, tooltip=name, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS))])

    return stage_form(shell, edit.player, width, [
        note(shell, tr("Expressions stack in this order.", "按列表顺序叠加表情。", "一覧の順に表情を重ねます。") if edit.live else
             tr("Later skins take priority for shared attachments.", "同名附件优先使用靠后的皮肤。", "同じアタッチメントには後のスキンを優先します。")),
        *([ft.Container(width=width, height=min(150, len(selected) * 45),
                        content=ft.ListView(spacing=Space.XS, controls=[layer(i, n) for i, n in enumerate(selected)]))] if selected else []),
        ft.TextField(label=tr("Filter", "筛选", "絞り込み"), value=query, dense=True, prefix_icon=AppIcon.SEARCH,
                     on_change=lambda e: search(e.control.value or "")),
        ft.Container(width=width, height=min(270, max(106, layout.height - 480)),
                     content=ft.ListView(spacing=0, controls=[row(n) for n in visible])),
        ft.Row(alignment=ft.MainAxisAlignment.END, wrap=True, controls=[
            ft.TextButton(tr("Reset", "重置", "リセット"), on_click=lambda _e: update(())),
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: end(False)),
            ft.FilledButton(tr("Apply", "应用", "適用"), on_click=lambda _e: end(True))])])


def show_layers(shell, *, editor=False):
    if editor and not shell.editor.doc:
        return
    edit = LayerSelection(shell, editor)
    if not edit.names or not edit.player:
        return
    title = tr("Layer expressions", "组合表情", "表情の合成") if edit.live else tr("Combine skins", "组合皮肤", "スキンの合成")
    shell.page.show_dialog(stage_dialog(shell, title=ft.Text(title), modal=True,
                           on_dismiss=lambda _e: edit.close(shell), content=component_content(LayerPicker, edit)))
