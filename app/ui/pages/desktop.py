"""Manage the running desktop copies, or hand off one wallpaper to Android."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...core.models import SPINE
from ...i18n import tr
from .. import routes
from ..components import resident
from ..components.desktop_dialog import layer_names, pet_controls
from ..components.desktop_map import PlacementMap
from ..components.form import badge, card, note
from ..components.page_frame import message, page_frame
from ..icons import AppIcon, NavIcon, StateIcon
from ..stores.app_state import use_shell
from ..stores.desktop import MOST
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space


def _choose(shell, *, empty=False, disabled=False):
    label = tr("Choose model", "选择模型", "モデルを選択") if empty else tr("Add model", "添加模型", "モデルを追加")
    args = dict(key="desktop-add", disabled=disabled, icon=AppIcon.ADD, on_click=lambda _e: shell.choose_desktop_model())
    if shell.state.layout.tight_header and not empty:
        return ft.IconButton(tooltip=label, **args)
    return ft.FilledButton(label, **args)


def _tile(shell, pet, selected):
    palette = palette_for(shell.page)
    store = shell.desktop
    text = layer_names()[pet.mode]
    if not pet.visible:
        text = tr("Hidden", "已隐藏", "非表示")
    elif pet.paused:
        text += tr(" · Paused", " · 已暂停", " · 一時停止")
    portrait = store.portraits.get(pet.number)
    return ft.Container(key=f"pet-{pet.number}", ink=True, border_radius=Radius.CONTROL, padding=Space.SM,
                        bgcolor=palette.primary_container if selected else palette.card,
                        border=ft.Border.all(1, palette.primary if selected else palette.outline_variant),
                        on_click=lambda _e: setattr(store.state, "selected", pet.number),
                        content=ft.Row(tight=True, spacing=Space.SM, controls=[
                            ft.Image(src=portrait, width=Size.ROW_DESKTOP, height=Size.ROW_DESKTOP, fit=ft.BoxFit.CONTAIN)
                            if portrait else ft.Icon(AppIcon.MODEL),
                            ft.Column(tight=True, spacing=0, controls=[
                                ft.Text(f"{pet.number} · {pet.name}", max_width=Size.CARD, max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label)),
                                note(shell, text)])]))


def _layout_controls(shell):
    store, run = shell.desktop, shell.page.run_task
    state = store.state
    if not shell.library.library:
        return None
    actions = []
    if state.layouts or state.pets:
        default = tr("Default layout", "默认布局", "標準の配置")
        items = [ft.PopupMenuItem(content=f"{name or default}  ·  {n}", checked=name == state.layout_name,
                                  on_click=lambda _e, key=name: run(store.restore_layout, key))
                 for name, n in state.layouts]
        if state.pets:
            items.append(ft.PopupMenuItem(content=tr("Save as…", "另存布局…", "別名で保存…"), icon=AppIcon.COPY,
                                          key="desktop-save-as", on_click=lambda _: run(store.save_as)))
        if state.saved:
            items.append(ft.PopupMenuItem(content=tr("Delete this layout…", "删除当前布局…", "この配置を削除…"),
                                          icon=AppIcon.DELETE, key="desktop-forget", on_click=lambda _: run(store.forget_layout)))
        actions.append(ft.PopupMenuButton(
            key="desktop-layouts", items=items, disabled=state.opening, tooltip=tr("Desktop layouts", "桌面布局", "配置"),
            content=ft.Container(padding=Space.SM, content=ft.Row(tight=True, spacing=Space.XS, controls=[
                ft.Icon(AppIcon.LAYERS, size=Size.ICON),
                ft.Text(state.layout_name or default, max_width=Size.CARD, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        style=text_style(TYPE.label)), ft.Icon(AppIcon.DROP_DOWN, size=Size.ICON)]))))
    if state.pets:
        actions.append(ft.FilledTonalButton(tr("Save layout", "保存布局", "配置を保存"), key="desktop-save",
                                            icon=AppIcon.SAVE, disabled=state.opening, on_click=lambda _: run(store.save_layout)))
    if state.saved:
        actions.append(ft.Row(tight=True, spacing=Space.SM, controls=[
            ft.Switch(key="desktop-auto", value=state.automatic, disabled=state.opening,
                      on_change=lambda e: store.automatic(bool(e.control.value))),
            note(shell, tr("Restore on launch", "启动时恢复", "起動時に復元"))]))
    if not actions:
        return None
    return ft.Row(wrap=True, spacing=Space.MD, run_spacing=Space.XS, controls=actions)


def _all_models(shell):
    """Keep the two reversible controls in reach even with a long list or a short window."""
    store = shell.desktop
    state = store.state

    def action(key, label, icon, perform):
        options = dict(key=key, icon=icon, disabled=state.opening, on_click=lambda _: perform())
        if shell.state.layout.wide_page:
            return ft.TextButton(label, **options)
        return ft.IconButton(tooltip=label, **options)

    show = tr("Show models", "恢复显示", "再表示") if state.all_hidden else tr("Hide all", "全部隐藏", "すべて隠す")
    play = tr("Resume all", "恢复播放", "再開") if state.all_paused else tr("Pause all", "全部暂停", "すべて一時停止")
    return ft.Row(tight=True, spacing=0, controls=[
        action("desktop-hide-all", show, StateIcon.VISIBLE.pick(state.all_hidden), lambda: shell.page.run_task(store.hide_all)),
        action("desktop-pause-all", play, StateIcon.PLAY_PAUSE.pick(not state.all_paused), store.pause_all),
        resident.button(shell)])


@ft.component
def _Models():
    shell = use_shell()
    store, layout = shell.desktop, shell.state.layout
    state, _ = ft.use_state(store.state)
    def watch():
        if state.pets:
            task = shell.page.run_task(store.watch)
            return task.cancel
        return None

    ft.use_effect(watch, [bool(state.pets)])
    title = tr("Desktop playback", "桌面播放", "デスクトップ再生")
    count = len(state.pets)
    if not count:
        if state.saved:
            n = state.saved
            return page_frame(shell, title, message(
                shell, NavIcon.DESKTOP.rest, tr("Saved desktop", "已保存的桌面", "保存したデスクトップ"),
                tr(f"Restore {n} models with their window layers, positions and playback settings.",
                   f"恢复 {n} 个模型的图层、位置与播放设置。", f"{n} 件のモデルのレイヤー、位置、再生設定を復元します。"),
                actions=[ft.FilledButton(tr("Restore layout", "恢复布局", "配置を復元"), icon=AppIcon.REPLAY, key="desktop-restore",
                                         disabled=state.opening, on_click=lambda _: shell.page.run_task(store.restore_layout)),
                         _choose(shell, empty=True, disabled=state.opening)]), below=_layout_controls(shell),
                              actions=[resident.button(shell)])
        return page_frame(shell, title, message(
            shell, NavIcon.DESKTOP.rest, tr("No desktop models yet", "桌面上还没有模型", "デスクトップにモデルがありません"),
            tr("Choose a model, preview its motion on Stage, then place it behind your apps or in a floating window.",
               "选择模型，在舞台确认动作，再放到壁纸层或浮窗中播放。",
               "モデルを選び、ステージで動きを確認してから壁紙やウィンドウに表示します。"),
            actions=[_choose(shell, empty=True, disabled=state.opening)]), below=_layout_controls(shell),
                          actions=[resident.button(shell)])
    pet = next((p for p in state.pets if p.number == state.selected), state.pets[-1])
    preview = PlacementMap(state.pets, pet, state.screens, layout.desktop_map_size)
    settings = pet_controls(shell, pet)
    if layout.wide_page:
        panels = [ft.Row(spacing=Space.XL, vertical_alignment=ft.CrossAxisAlignment.START, controls=[
            ft.Container(expand=True, content=preview), ft.Container(width=Size.SMALL_DIALOG, content=settings)])]
    else:
        panels = [preview, settings]
    hint = note(shell, tr("Each model plays independently. Save again after moving a window to keep its new position.",
                          "桌面模型独立播放。移动或调整窗口后，再次保存布局即可记住新位置。",
                          "各モデルは独立して再生されます。移動や調整の後はもう一度配置を保存してください。"))
    tools = ft.Row(tight=True, wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Refresh", "刷新状态", "更新"), icon=AppIcon.RESCAN, on_click=lambda _e: store.refresh()),
        ft.TextButton(tr("Put all away", "全部收回", "すべて片付ける"), icon=AppIcon.REMOVE, disabled=state.opening,
                      on_click=lambda _e: shell.page.run_task(store.dismiss))])
    rows = [
        *([note(shell, tr("Paused for another fullscreen app", "其他应用处于全屏，桌面播放已暂停", "全画面アプリのため一時停止中"))]
          if state.fullscreen else []),
        *([note(shell, tr("Battery saver · 15 FPS", "电池节能 · 15 帧/秒", "省電力 · 15 FPS"))] if state.on_battery else []),
        ft.Row(scroll=ft.ScrollMode.AUTO, spacing=Space.SM, controls=[_tile(shell, p, p == pet) for p in state.pets]),
        *panels,
        ft.Divider(height=1),
        *([ft.Row(controls=[ft.Container(expand=True, content=hint), tools])] if layout.wide_page else [hint, tools])]
    if layout.tight_header:
        title = routes.label(routes.DESKTOP)
    return page_frame(shell, title, ft.Column(rows, expand=True, scroll=ft.ScrollMode.AUTO, spacing=Space.LG), below=_layout_controls(shell),
                      actions=[*([badge(shell, f"{count} / {MOST}")] if not layout.tight_header else []), _all_models(shell),
                               _choose(shell, disabled=state.opening or count >= MOST)],
                      max_width=Size.FORM_MAX_WIDTH + Size.INSPECTOR)


@ft.component
def _Wallpaper():
    """Only the APK with a native wallpaper player may request the system preview."""
    shell = use_shell()
    run = shell.page.run_task
    editor, _ = ft.use_state(shell.editor.state)
    viewer, _ = ft.use_state(shell.viewer.state)
    editing = shell.stage == routes.EDITOR
    stage = editor if editing else viewer

    async def preview():
        if not shell.select(routes.EDITOR if editing else routes.VIEWER):
            return
        shell.state.placing = True
        if editing:
            await shell.editing.export_android(True)
        else:
            await shell.viewing.wallpaper()

    stage_notes = [note(shell, tr("Choose a Spine model and its motion, then preview it as wallpaper.",
                                  "选择 Spine 模型和动作，再从舞台预览动态壁纸。",
                                  "Spine モデルと動きを選び、ステージから壁紙をプレビューします。"))]
    actions = [_choose(shell, empty=True)]
    if stage.kind == SPINE and stage.phase == "ready":
        motion = editor.animation if editing else ""
        if not editing and viewer.action is not None and 0 <= viewer.action < len(viewer.actions):
            motion = viewer.actions[viewer.action].label
        stage_notes = [ft.Text(" · ".join(filter(None, (stage.name, motion))), max_lines=2,
                               overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label))]
        actions = [ft.FilledButton(tr("Preview motion", "预览当前动作", "現在の動きを確認"), icon=AppIcon.BACKDROP,
                                   key="wallpaper-stage", on_click=lambda _: run(preview)),
                   ft.OutlinedButton(tr("Return to Stage", "返回舞台", "ステージに戻る"), icon=AppIcon.START,
                                     on_click=lambda _e: shell.enter(routes.VIEWER)),
                   ft.TextButton(tr("Choose model", "选择模型", "モデルを選択"), key="desktop-add",
                                 on_click=lambda _: shell.choose_desktop_model())]
    return page_frame(shell, tr("Live wallpaper", "动态壁纸", "ライブ壁紙"), ft.Column(
        expand=True, scroll=ft.ScrollMode.AUTO, spacing=Space.LG, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            card(shell, [ft.Icon(AppIcon.BACKDROP, size=Size.ICON_EMPTY, color=palette_for(shell.page).primary),
                         ft.Text("Live2D · Spine", style=text_style(TYPE.section_title_compact)),
                         note(shell, tr("Import a ZIP with one model. Set placement, speed, frame rate and battery saving in the player, then confirm in Android’s preview.",
                                        "打开播放器，导入只含一个模型的 ZIP。可调整位置、速度、帧率和省电选项，再到 Android 系统预览中确认。",
                                        "モデル 1 体を含む ZIP を開き、位置・速度・フレームレート・省電力を設定してから Android のプレビューで確定します。")),
                         ft.Row(wrap=True, controls=[ft.FilledButton(
                             tr("Open wallpaper player", "打开壁纸播放器", "壁紙プレーヤーを開く"), icon=AppIcon.BACKDROP,
                             key="native-wallpaper", on_click=lambda _e: run(shell.editing.wallpaper))])]),
            card(shell, [ft.Text(tr("From Stage", "从舞台选择", "ステージから選択"), style=text_style(TYPE.subtitle)),
                         *stage_notes,
                         ft.Row(wrap=True, controls=actions)])]), max_width=Size.FORM_MAX_WIDTH)


@ft.component
def DesktopPage():
    if edition.android_wallpaper():
        return _Wallpaper()
    return ft.Container() if edition.remote() else _Models()
