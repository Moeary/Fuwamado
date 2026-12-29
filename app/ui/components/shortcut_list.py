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
            "commands": tr("Find tools and model items", "查找工具与模型内容", "ツール・モデル内を検索"),
            "undo": tr("Undo", "撤销", "元に戻す"), "redo": tr("Redo", "重做", "やり直す"), "save": tr("Save a copy", "保存工程副本", "コピーを保存"),
            "play": tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), "add_key": tr("Add a key", "添加关键帧", "キーを追加"),
            "previous_frame": tr("Previous frame", "上一帧", "前のフレーム"), "next_frame": tr("Next frame", "下一帧", "次のフレーム"),
            "previous_key": tr("Previous key", "上一关键帧", "前のキー"), "next_key": tr("Next key", "下一关键帧", "次のキー"),
            "onion": tr("Onion skin", "自动洋葱皮", "オニオンスキン"),
            "guides": tr("Compare and guides", "参考图与辅助线", "比較とガイド"),
            "camera": tr("Camera track / follow camera", "镜头轨道 / 跟随镜头", "カメラトラック / カメラに追従"),
            "pose_library": tr("Pose library", "姿态库", "ポーズライブラリ"),
            "record": tr("Record a gesture", "录制拖动", "ドラッグを記録"),
            "camera_key": tr("Record camera key", "记录镜头关键帧", "カメラキーを記録"),
            "pin_reference": tr("Pin this frame", "固定当前参考帧", "現在のコマを固定"),
            "show_reference": tr("Toggle reference", "显示或隐藏参考图", "参照画像を切替"),
            "event_list": tr("Motion events", "动作事件", "モーションイベント"),
            "previous_event": tr("Previous event", "上一个事件", "前のイベント"),
            "next_event": tr("Next event", "下一个事件", "次のイベント"),
            "motion_settings": tr("Motion settings", "动作属性与变速", "モーション設定と伸縮"),
            "import_motion": tr("Import motions", "导入动作", "モーションの読み込み"),
            "key_overview": tr("Keyframe overview", "关键帧总览", "キー一覧"),
            "copy_keys": tr("Copy keys", "复制关键帧", "キーをコピー"),
            "cut_keys": tr("Cut keys", "剪切关键帧", "キーを切り取り"),
            "paste_keys": tr("Paste keys", "粘贴关键帧", "キーを貼り付け"),
            "nudge_left": tr("Move key back a frame", "关键帧前移一帧", "キーを 1 フレーム前へ"),
            "nudge_right": tr("Move key forward a frame", "关键帧后移一帧", "キーを 1 フレーム後へ"),
            "snap": tr("Snap cursor and keys", "播放头和关键帧吸附到整帧", "再生位置とキーをスナップ"),
            "mark_in": tr("Mark range start", "设置区间起点", "範囲の開始点を設定"),
            "mark_out": tr("Mark range end", "设置区间终点", "範囲の終了点を設定"),
            "edit_range": tr("Set an exact range", "精确选段", "範囲を指定"),
            "clear_range": tr("Clear range", "取消区间", "範囲を解除"),
            "jump_time": tr("Go to time", "定位到指定时间", "指定した時刻に移動"),
            "delete_key": tr("Delete the key", "删除选中的关键帧", "キーを削除"), "new_animation": tr("New animation", "新建动作", "新規アニメーション"),
            "copy_animation": tr("Copy the animation", "复制当前动作", "アニメーションを複製"), "export_animation": tr("Export the animation", "导出动画", "アニメーションを書き出す"),
            "hide": tr("Hide or show what is selected", "隐藏 / 显示选中的部件", "選択の表示切替"), "isolate": tr("Show only what is selected", "仅显示选中的部件", "選択のみ表示"),
            "show_all": tr("Show everything", "显示全部", "すべて表示"), "zoom_in": tr("Zoom in", "放大", "拡大"), "zoom_out": tr("Zoom out", "缩小", "縮小"),
            "zoom_focus": tr("Frame selection", "聚焦选中对象", "選択範囲を表示"),
            "zoom_fit": tr("Fit the view", "适应窗口", "全体を表示"), "tab_1": tr("Animate", "做动作", "動き"),
            "tab_2": tr("Paint", "改贴图", "テクスチャ"), "tab_3": tr("Parts", "调部件", "パーツ")},
        tr("Looking", "看模型", "表示"): {
            "previous_action": tr("Previous motion", "上一个动作", "前のモーション"),
            "next_action": tr("Next motion", "下一个动作", "次のモーション"),
            "next_model": tr("Next model", "下一个模型", "次のモデル"), "previous_model": tr("Previous model", "上一个模型", "前のモデル"),
            "immersive": tr("Only the model, without panels", "只看模型（隐藏面板）", "モデルだけを表示")},
        "Live2D": {
            "key_manual": tr("Key all manual parameters", "为全部手调参数添加关键帧", "すべての手動パラメータをキーにする"),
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
