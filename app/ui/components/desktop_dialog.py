"""The models on the desktop: what each does, and how to get back one that lets clicks through."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..icons import AppIcon, StateIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.desktop import Pet
from ..theme import text_style
from ..tokens import TYPE, Size, Space
from .form import note


@ft.component
def _Pets():
    shell = use_shell()
    store, run = shell.desktop, shell.page.run_task
    state, _ = ft.use_state(store.state)

    def button(icon, tip: str, action) -> ft.Control:
        return ft.IconButton(icon=icon, tooltip=tip, on_click=lambda _e: action())

    def row(pet: Pet) -> ft.Control:
        number = pet.number
        return ft.Column(key=str(number), tight=True, spacing=0, controls=[
            ft.Row(spacing=0, controls=[
                ft.Text(pet.name, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.subtitle)),
                button(StateIcon.PLAY_PAUSE.pick(not pet.paused), tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), lambda: store.toggle_play(number)),
                button(StateIcon.VISIBLE.pick(pet.visible), tr("Show or hide", "显示 / 隐藏", "表示 / 非表示"),
                       lambda: run(store.configure, number, visible=not pet.visible)),
                button(AppIcon.FIT, tr("Back into the corner, in its first size", "移回角落并恢复大小", "隅に戻して元の大きさに"), lambda: run(store.recover, number)),
                button(AppIcon.REMOVE, tr("Put away", "收回", "片付ける"), lambda: run(store.dismiss, number))]),
            ft.Row(spacing=Space.SM, controls=[
                note(shell, tr("Opacity", "不透明度", "不透明度")),
                ft.Slider(expand=True, min=0.2, max=1, value=pet.opacity, on_change_end=lambda e: run(store.configure, number, opacity=round(e.control.value, 2))),
                ft.Switch(label=tr("Clicks go through", "鼠标穿透", "クリックを通す"), value=pet.click_through,
                          on_change=lambda e: run(store.configure, number, click_through=bool(e.control.value)))])])

    if not state.pets:
        return note(shell, tr("There is no model on the desktop.", "桌面上没有模型。", "デスクトップにモデルはありません。"))
    return ft.Column(tight=True, spacing=Space.MD, scroll=ft.ScrollMode.AUTO if len(state.pets) > 3 else None, controls=[
        note(shell, tr("Drag to move, wheel to resize, right-click to put away. They leave with the app.",
                       "拖动可移动，滚轮调整大小，右键收回；关闭软件时一并退出。",
                       "ドラッグで移動、ホイールで拡大縮小、右クリックで片付けます。アプリと一緒に終了します。")),
        *(row(pet) for pet in state.pets)])


def show_desktop(shell) -> None:
    page = shell.page
    page.show_dialog(ft.AlertDialog(
        title=ft.Text(tr("Models on the desktop", "桌面上的模型", "デスクトップのモデル")),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, content=component_content(_Pets)),
        actions=[ft.TextButton(tr("Put all away", "全部收回", "すべて片付ける"), on_click=lambda _e: page.run_task(shell.desktop.dismiss)),
                 ft.FilledButton(tr("Close", "关闭", "閉じる"), on_click=lambda _e: page.pop_dialog())]))
