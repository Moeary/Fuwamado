"""A small, live event monitor with a jump back to the originating motion."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note


@ft.component
def EventHistory(player):
    shell = use_shell()
    store = shell.viewer
    log, _ = ft.use_state(store.log)
    query, search = ft.use_state("")
    palette = palette_for(shell.page)
    layout = shell.state.layout
    width = layout.dialog_width(550)

    def visit(row):
        if store.player is player and row.index is not None:
            store.visit_event(row)
            shell.dismiss_dialog()

    def entry(row):
        detail = " · ".join(f"{k}={v}" for k, v in row.values)
        return ft.Container(border_radius=Radius.CONTROL, padding=Space.SM, bgcolor=palette.lowest,
                            on_click=(lambda _e: visit(row)) if row.index is not None else None, content=ft.Row(controls=[
            ft.Text(f"{row.time:.3f}s", width=78, style=text_style(TYPE.meta)),
            ft.Column(expand=True, spacing=Space.XS, tight=True, controls=[
                ft.Text(row.name, style=text_style(TYPE.label), tooltip=row.name, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                note(shell, row.motion + (" · " + detail if detail else ""), lines=3)]),
            *([ft.Icon(AppIcon.NEXT)] if row.index is not None else [])]))

    visible = [row for row in log.rows if query.casefold() in f"{row.name} {row.motion} {row.values}".casefold()]
    return ft.Column(width=width, tight=True, spacing=Space.SM, controls=[
        ft.TextField(dense=True, value=query, label=tr("Motion or event", "动作或事件", "モーション・イベント"),
                     prefix_icon=AppIcon.SEARCH, on_change=lambda e: search(e.control.value or "")),
        note(shell, tr("Last 128 events. Select one to pause on its pose.", "保留最近 128 条事件，点击可定位并暂停。",
                       "直近の 128 件を表示します。選択するとその時点で停止します。") if log.rows else
             tr("Play a motion with events to see them here.", "播放含事件的动作后，记录会显示在这里。", "イベントのあるモーションを再生してください。")),
        ft.Container(width=width, height=min(370, max(128, layout.height - 350)),
                     content=ft.ListView(controls=[entry(r) for r in visible], spacing=Space.XS)),
        ft.Row(wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Clear", "清空记录", "クリア"), disabled=not log.rows, on_click=lambda _e: setattr(log, "rows", ())),
            ft.FilledButton(tr("Close", "关闭", "閉じる"), on_click=lambda _e: shell.dismiss_dialog())])])


def show_history(shell) -> None:
    if shell.viewer.player:
        shell.page.show_dialog(ft.AlertDialog(scrollable=True, title=ft.Text(tr("Event history", "事件记录", "イベント履歴")),
                                              content=component_content(EventHistory, shell.viewer.player)))
