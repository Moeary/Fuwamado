"""A keyboard-accessible chooser for the active stage. The underlying player stays mounted."""
from __future__ import annotations

import flet as ft

from ...core.models import IMAGE
from ...i18n import tr
from .. import routes
from ..icons import AppIcon
from ..services.dialogs import component_content, dialog_open
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import hint, note


def title():
    return hint(tr("Find tools and model items", "查找工具与模型内容", "ツール・モデル内を検索"), "commands")


def button(shell, *, disabled=False):
    return ft.IconButton(key="stage-find", icon=AppIcon.SEARCH, tooltip=title(), disabled=disabled, on_click=lambda _e: show(shell))


class Picker:
    def __init__(self, shell, catalog):
        self.shell, self.catalog = shell, catalog
        self.closed = False
        self.navigate = None

    def release(self, _e=None):
        if self.shell.key_catcher == self.key:
            self.shell.key_catcher = None
        self.closed = True
        self.navigate = None

    def key(self, pressed):
        if pressed == "Escape":
            self.choose()
        elif self.navigate:
            step = {"Arrow Up": -1, "Arrow Down": 1, "Page Up": -6, "Page Down": 6}.get(pressed)
            if step is not None:
                self.navigate(step)

    def choose(self, entry=None):
        if self.closed:
            return
        self.release()
        self.shell.dismiss_dialog()
        if entry is None or not self.catalog.valid():
            return
        if not entry.item:
            self.shell.recent_commands = (entry.key, *(k for k in self.shell.recent_commands if k != entry.key))[:10]
        self.shell.try_now(tr("Could not open", "无法打开", "開けません"), entry.action)


@ft.component
def Panel(picker):
    shell = use_shell()
    palette = palette_for(shell.page)
    term, search = ft.use_state("")
    focus, select = ft.use_state(0)
    layout = shell.state.layout
    width = layout.dialog_width(584)
    rows = picker.catalog.results(term, shell.recent_commands)
    height = layout.form_height(min(530, 102 + max(1, len(rows)) * 49))
    active = min(focus, max(0, len(rows) - 1))
    take = max(1, int((height - 112) / 50))
    first = max(0, active - take + 1)
    limit = 60

    def type_text(event):
        search(event.control.value or "")
        select(0)

    def navigate(step):
        if rows:
            select((active + step) % len(rows) if abs(step) == 1 else min(len(rows) - 1, max(0, active + step)))

    def submit(event):
        # Enter can arrive in the same client batch as the final character.
        text = event.control.value or ""
        options = rows if text == term else picker.catalog.results(text, shell.recent_commands)
        if options:
            picker.choose(options[active if text == term else 0])

    picker.navigate = navigate

    def row(i, entry):
        on = i == active
        text = palette.on_primary_container if on else palette.on_surface
        return ft.Container(key=f"find-{entry.key}", height=48, border_radius=Radius.CONTROL,
               bgcolor=palette.primary_container if on else None, ink=True,
               padding=ft.Padding.symmetric(horizontal=Space.SM), on_click=lambda _e: picker.choose(entry),
               content=ft.Row(spacing=Space.SM, controls=[
                   ft.Icon(AppIcon.PICK if entry.item else AppIcon.NEXT, size=17, color=text),
                   ft.Column(expand=True, spacing=0, tight=True, controls=[
                       ft.Text(entry.title, tooltip=entry.title, style=text_style(TYPE.body, color=text),
                               max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                       note(shell, entry.group, lines=1)]),
                   *([note(shell, entry.shortcut, lines=1)] if entry.shortcut and not layout.compact else [])]))

    components = [
        ft.Row(spacing=Space.XS, controls=[
            ft.TextField(key="stage-query", value=term, prefix_icon=AppIcon.SEARCH, autofocus=True, expand=True,
               dense=True, on_change=type_text, on_submit=submit,
               hint_text=tr("Tool, name, 2.5s or 75f", "工具、名称、2.5s 或 75f", "ツール・名前・2.5s・75f")),
            ft.IconButton(icon=AppIcon.REMOVE, tooltip=tr("Close", "关闭", "閉じる"), on_click=lambda _e: picker.choose())])]
    if height >= 220:
        components.append(note(shell, f"{active + 1 if rows else 0} / {len(rows)}    " + tr(
            "> Tools    @ Model    ↑↓ Enter", "> 工具    @ 模型    ↑↓ 选择  回车执行", "> ツール    @ モデル    ↑↓ Enter")))
    if rows:
        # A bounded slice also keeps very large ArtMesh lists responsive on a server.
        controls = [row(i, rows[i]) for i in range(first, min(first + limit, len(rows)))]
        if first + limit < len(rows):
            controls.append(ft.TextButton(tr("More results", "更多结果", "続き"), on_click=lambda _e: select(first + limit)))
        if first:
            controls.insert(0, ft.TextButton(tr("Previous results", "前面的结果", "前へ"), on_click=lambda _e: select(max(0, first - limit))))
        components.append(ft.ListView(key=f"found-{first}-{term}", expand=True, spacing=1, controls=controls))
    else:
        components.append(ft.Text(tr("No matches", "没有匹配项", "見つかりません"), color=palette.on_surface_variant))
    return ft.Column(width=width, height=height, spacing=Space.SM, controls=components)


def show(shell):
    from ..stage_commands import Catalog

    editor = shell.state.destination == routes.EDITOR
    store = shell.editor if editor else shell.viewer
    if (store.player is None or store.state.phase != "ready" or store.state.kind == IMAGE or dialog_open(shell.page)
            or editor and (store.state.busy or store.recorder.take)):
        return
    picker = Picker(shell, Catalog(shell))
    dialog = ft.AlertDialog(modal=True, on_dismiss=picker.release, alignment=ft.Alignment.TOP_CENTER,
                            inset_padding=ft.Padding.only(top=68 if not shell.state.layout.short else 20, left=36, right=36, bottom=16),
                            content=ft.Container(content=component_content(Panel, picker)))
    shell.page.show_dialog(dialog)
    shell.key_catcher = picker.key
