"""Shared controls for a desktop model, including the compact manager on the stage."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..icons import AppIcon, StateIcon
from ..services.dialogs import component_content, dismiss_dialog
from ..stores.app_state import use_shell
from ..stores.desktop import Pet
from ..theme import text_style
from ..tokens import TYPE, Size, Space
from .form import choice, note

STEP = 32


def layer_names():
    return {"wallpaper": tr("Wallpaper", "壁纸层", "壁紙"), "desktop": tr("Window", "普通窗口", "通常"),
            "floating": tr("On top", "置顶", "最前面")}


def pet_controls(shell, pet: Pet, *, quick=False) -> ft.Control:
    store, run, number = shell.desktop, shell.page.run_task, pet.number

    def button(icon, tip, action):
        return ft.IconButton(icon=icon, tooltip=tip, on_click=lambda _e: action())

    def slider(label, option, low, high):
        value = getattr(pet, option)
        return ft.Row(spacing=Space.SM, controls=[
            note(shell, label),
            ft.Slider(key=f"pet-{option}-{number}", expand=True, min=min(low, value), max=max(high, value), value=value,
                      on_change_end=lambda e: run(store.configure, number, **{option: round(e.control.value, 2)})),
            note(shell, f"{value:.0%}")])

    def move(icon, label, dx, dy):
        return button(icon, label, lambda: run(store.move, number, dx, dy))

    modes = choice(pet.mode, layer_names(), lambda mode: run(store.configure, number, mode=mode))
    modes.key = f"pet-layer-{number}"
    description = {
        "wallpaper": tr("Behind applications. Clicks always pass through.", "位于应用窗口下方，鼠标始终穿透。", "アプリの背面に表示し、常にクリックを通します。"),
        "desktop": tr("A movable window that other apps can cover.", "可拖动的普通窗口，其他应用可以遮住它。", "ほかのアプリの背面にも移動できるウィンドウです。"),
        "floating": tr("Above ordinary windows. Drag to move.", "位于普通应用上方，可拖动。", "通常のウィンドウの手前に表示し、ドラッグで移動できます。"),
    }[pet.mode]
    play = tr("Resume", "继续播放", "再開") if pet.paused else tr("Pause", "暂停", "一時停止")
    show = tr("Hide", "隐藏", "隠す") if pet.visible else tr("Show", "显示", "表示")
    controls = [
        ft.Text(pet.name if quick else tr("Window layer", "窗口图层", "表示レイヤー"), max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.subtitle)),
        ft.Row(scroll=ft.ScrollMode.AUTO, controls=[modes]),
        note(shell, description),
        slider(tr("Size", "大小", "大きさ"), "scale", 0.25, 2.5),
        slider(tr("Opacity", "不透明度", "不透明度"), "opacity", 0.2, 1)]
    if pet.mode != "wallpaper":
        controls.append(ft.Switch(label=tr("Clicks go through", "鼠标穿透", "クリックを通す"), value=pet.click_through,
                                  on_change=lambda e: run(store.configure, number, click_through=bool(e.control.value))))
    if pet.mode == "wallpaper" or pet.click_through:
        controls.append(ft.Row(wrap=True, spacing=0, controls=[
            note(shell, tr("Move", "移动", "移動")),
            move(AppIcon.LEFT, tr("Left", "左移", "左へ"), -STEP, 0),
            move(AppIcon.UP, tr("Up", "上移", "上へ"), 0, -STEP),
            move(AppIcon.DOWN, tr("Down", "下移", "下へ"), 0, STEP),
            move(AppIcon.RIGHT, tr("Right", "右移", "右へ"), STEP, 0)]))
    if not quick:
        controls += [ft.Divider(height=Space.MD),
                     ft.Text(tr("Playback", "播放", "再生"), style=text_style(TYPE.subtitle))]
        if pet.actions:
            controls.append(ft.Row(controls=[ft.Dropdown(
                key=f"pet-motion-{number}", label=tr("Motion", "动作", "モーション"), menu_height=Size.INSPECTOR, dense=True,
                expand=True, disabled=store.state.suspended,
                value=str(pet.motion) if pet.motion is not None else None,
                options=[ft.DropdownOption(key=str(i), text=label) for i, label in pet.actions],
                on_select=lambda e: store.playback(number, motion=int(e.control.value)))]))
            modes = {"repeat": tr("Repeat motion", "单动作循环", "繰り返し"),
                     "once": tr("Play once", "播放一次", "一度だけ再生"),
                     "sequence": tr("Play in order", "顺序循环", "順番に再生"),
                     "shuffle": tr("Shuffle", "随机播放", "シャッフル")}
            controls.append(ft.Row(spacing=Space.XS, controls=[
                ft.Dropdown(key=f"pet-mode-{number}", expand=True, dense=True, value=pet.play_mode,
                            label=tr("Playback mode", "播放模式", "再生モード"),
                            options=[ft.DropdownOption(key=k, text=v) for k, v in modes.items()],
                            on_select=lambda e: store.playback(number, mode=e.control.value)),
                ft.IconButton(icon=AppIcon.NEXT, key=f"pet-next-{number}", tooltip=tr("Next motion", "下一动作", "次の動作"),
                              disabled=store.state.suspended, on_click=lambda _e: store.playback(number, advance=True))]))
            if pet.play_mode in ("sequence", "shuffle"):
                order = {i: n for n, i in enumerate(pet.playlist, 1)}
                controls.append(ft.PopupMenuButton(
                    key=f"pet-queue-{number}",
                    content=ft.Row(tight=True, controls=[ft.Icon(AppIcon.PLAYLIST, size=Size.ICON),
                        note(shell, tr("Playlist", "动作列表", "再生リスト") + " · " +
                             (str(len(order)) if order else tr("All motions", "全部动作", "すべての動作")))]),
                    items=[ft.PopupMenuItem(content=f"{order[i]} · {label}" if i in order else label, checked=i in order,
                                           on_click=lambda _e, index=i: store.playback(number, toggle=index))
                           for i, label in pet.actions]))
        controls.append(ft.Row(spacing=Space.SM, controls=[
            note(shell, tr("Speed", "速度", "速度")),
            ft.Slider(key=f"pet-speed-{number}", expand=True, min=.1, max=4., divisions=78, label="{value}×",
                      value=min(4., max(.1, pet.speed)), on_change_end=lambda e: store.playback(number, speed=round(e.control.value, 2))),
            note(shell, f"{pet.speed:g}×"),
            ft.IconButton(key=f"pet-mirror-{number}", icon=AppIcon.MIRROR, selected=pet.mirror,
                          tooltip=tr("Flip window", "水平翻转窗口", "ウィンドウを左右反転"),
                          on_click=lambda _e: run(store.configure, number, mirror=not pet.mirror))]))
    controls += [ft.Divider(height=1), ft.Row(wrap=True, spacing=Space.XS, run_spacing=0, controls=[
        ft.OutlinedButton(play, icon=StateIcon.PLAY_PAUSE.pick(not pet.paused), key=f"pet-play-{number}",
                          disabled=store.state.suspended, on_click=lambda _e: store.toggle_play(number)),
        ft.IconButton(icon=StateIcon.VISIBLE.pick(pet.visible), tooltip=show, disabled=store.state.all_hidden,
                      on_click=lambda _: run(store.configure, number, visible=not pet.visible)),
        button(AppIcon.FIT, tr("Restore as a floating window", "恢复为可拖动的置顶浮窗", "最前面に戻す"), lambda: run(store.recover, number)),
        ft.TextButton(tr("Put away", "收回", "片付ける"), icon=AppIcon.REMOVE, key=f"pet-dismiss-{number}",
                      on_click=lambda _e: run(store.dismiss, number))])]
    return ft.Column(key=f"pet-controls-{number}", tight=True, spacing=Space.XS,
                     horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=controls)


@ft.component
def _Pets():
    shell = use_shell()
    state, _ = ft.use_state(shell.desktop.state)
    if not state.pets:
        return note(shell, tr("There is no model on the desktop.", "桌面上没有模型。", "デスクトップにモデルはありません。"))
    return ft.Column(tight=True, spacing=Space.MD, scroll=ft.ScrollMode.AUTO,
                     controls=[pet_controls(shell, pet, quick=True) for pet in state.pets])


def show_desktop(shell) -> None:
    """Manage the windows without leaving the current preview."""
    page = shell.page
    shell.desktop.refresh()
    page.show_dialog(ft.AlertDialog(
        title=ft.Text(tr("Models on the desktop", "桌面上的模型", "デスクトップのモデル")),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, content=component_content(_Pets)),
        actions=[ft.TextButton(tr("Put all away", "全部收回", "すべて片付ける"), on_click=lambda _e: page.run_task(shell.desktop.dismiss)),
                 ft.FilledButton(tr("Close", "关闭", "閉じる"), on_click=lambda _e: dismiss_dialog(page))]))
