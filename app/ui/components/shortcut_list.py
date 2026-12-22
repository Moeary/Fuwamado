"""The editor's shortcuts to look up and change: click one, then press the new keys."""
from __future__ import annotations

import flet as ft

from ...config import app_config
from ...i18n import tr
from ...presentation import shortcuts
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .form import note

MODIFIERS = ("Shift", "Control", "Alt", "Meta")


def labels() -> dict[str, dict[str, str]]:
    """Group → action → text; Spine and Live2D share keys where the action means the same."""
    return {
        tr("Both editors", "通用", "共通"): {
            "undo": tr("Undo", "撤销", "元に戻す"), "redo": tr("Redo", "重做", "やり直す"), "save": tr("Save a copy", "保存工程副本", "コピーを保存"),
            "play": tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), "add_key": tr("Add a key", "添加关键帧", "キーを追加"),
            "delete_key": tr("Delete the key", "删除选中的关键帧", "キーを削除"), "new_animation": tr("New animation", "新建动作", "新規アニメーション"),
            "copy_animation": tr("Copy the animation", "复制当前动作", "アニメーションを複製"), "export_animation": tr("Export the animation", "导出动画", "アニメーションを書き出す"),
            "hide": tr("Hide or show what is selected", "隐藏 / 显示选中的部件", "選択の表示切替"), "isolate": tr("Show only what is selected", "仅显示选中的部件", "選択のみ表示"),
            "show_all": tr("Show everything", "显示全部", "すべて表示"), "zoom_in": tr("Zoom in", "放大", "拡大"), "zoom_out": tr("Zoom out", "缩小", "縮小"),
            "zoom_fit": tr("Fit the view", "适应窗口", "全体を表示"), "tab_1": tr("First panel", "第一个面板", "1 番目のパネル"),
            "tab_2": tr("Second panel", "第二个面板", "2 番目のパネル"), "tab_3": tr("Third panel", "第三个面板", "3 番目のパネル")},
        tr("Looking", "看模型", "表示"): {
            "next_model": tr("Next model", "下一个模型", "次のモデル"), "previous_model": tr("Previous model", "上一个模型", "前のモデル"),
            "immersive": tr("Only the model, without panels", "只看模型（隐藏面板）", "モデルだけを表示")},
        "Live2D": {
            "tool_move": tr("Move the view (Spine: move bones)", "移动视图（Spine：平移骨骼）", "ビューの移動（Spine：移動）"),
            "tool_pick": tr("Pick parts (Spine: turn bones)", "点选部件（Spine：旋转骨骼）", "クリック選択（Spine：回転）"),
            "tool_box": tr("Select with a box (Spine: show bones)", "框选部件（Spine：显示骨骼）", "範囲選択（Spine：ボーン表示）"),
            "clear_selection": tr("Clear the selection", "清空选区", "選択を解除"), "undo_selection": tr("Undo the selection", "撤销选区", "選択を元に戻す"),
            "redo_selection": tr("Redo the selection", "重做选区", "選択をやり直す"), "save_selection": tr("Save the selection", "保存命名选区", "選択を保存"),
            "shared": tr("Mark shared UVs", "共享 UV 高亮", "共有 UV を表示"), "export_selection": tr("Selection to PSD", "导出选区 PSD", "選択を PSD に書き出す")},
        "Spine": {
            "key_slot": tr("Key the slot", "为当前插槽设置关键帧", "スロットにキーを追加"), "clear_slot_key": tr("Delete the slot's key", "删除当前插槽关键帧", "スロットのキーを削除"),
            "raise_slot": tr("Move the slot up", "插槽上移", "スロットを上へ"), "lower_slot": tr("Move the slot down", "插槽下移", "スロットを下へ")},
    }


@ft.component
def ShortcutList():
    shell = use_shell()
    palette = palette_for(shell.page)
    recording, set_recording = ft.use_state("")
    custom = app_config.get("shortcuts")
    table, clashing = shortcuts.table(custom), shortcuts.conflicts(custom)
    groups = labels()
    names = {action: text for actions in groups.values() for action, text in actions.items()}

    def store(action: str, keys: str) -> None:
        shell.set_setting("shortcuts", shortcuts.changed(app_config.get("shortcuts"), action, keys))

    def listen():
        if not recording:
            return None

        def caught(pressed: str) -> None:
            if pressed.split("+")[-1].split(" ")[0] not in MODIFIERS:
                store(recording, pressed)
                set_recording("")

        shell.key_catcher = caught
        return lambda: setattr(shell, "key_catcher", None)

    ft.use_effect(listen, [recording])

    def line(action: str) -> ft.Control:
        on, keys, clash = recording == action, table[action], action in clashing
        others = [names.get(a, a) for a, k in table.items() if k and k == keys and a != action]
        text = tr("Press the keys…", "请按下新按键…", "キーを押してください…") if on else shortcuts.pretty(keys) if keys else tr("Off", "已停用", "無効")
        # No button: with the focus it would take Space and Enter for itself.
        field = ft.Container(
            width=150, height=32, border_radius=Radius.CONTROL, alignment=ft.Alignment.CENTER, bgcolor=palette.primary_container if on else palette.field,
            border=ft.Border.all(1, palette.danger.fg) if clash else None, on_click=lambda _e: set_recording("" if on else action),
            tooltip=tr("Also: ", "与此冲突：", "重複：") + ", ".join(others) if clash else tr("Click, then press the new keys", "点击后按下新按键", "クリックしてキーを押す"),
            content=ft.Text(text, style=text_style(TYPE.label, color=palette.on_primary_container if on else palette.on_surface)))
        return ft.Row(key=action, spacing=Space.XS, controls=[
            ft.Text(names[action], expand=True, style=text_style(TYPE.body), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), field,
            ft.IconButton(icon=AppIcon.REMOVE, icon_size=Size.ICON_SM, tooltip=tr("Turn off", "停用", "無効にする"), disabled=not keys, on_click=lambda _e: store(action, "")),
            ft.IconButton(icon=AppIcon.UNDO, icon_size=Size.ICON_SM, tooltip=tr("Default", "恢复默认", "既定に戻す"), disabled=keys == shortcuts.DEFAULTS[action],
                          on_click=lambda _e: store(action, shortcuts.DEFAULTS[action]))])

    parts: list[ft.Control] = []
    for title, actions in groups.items():
        parts += [note(shell, title), *(line(a) for a in actions)]
    parts.append(ft.Row(controls=[ft.TextButton(tr("Reset all", "全部恢复默认", "すべて既定に戻す"), icon=AppIcon.REPLAY, disabled=not custom,
                                                on_click=lambda _e: shell.set_setting("shortcuts", {}))]))
    return ft.Column(tight=True, spacing=Space.XS, controls=parts)


__all__ = ["ShortcutList", "labels"]
