"""The editor: a stage, the side panel of the open kind of model and the timeline."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...config import app_config
from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation import curves
from ..components import cast_dialog, command_palette, spine_create
from ..components.audio import audio_button
from ..components.bake_dialog import show_bake
from ..components.batch_dialog import show_batch
from ..components.camera_dialog import show_camera
from ..components.dope_sheet import show_dope_sheet
from ..components.expression_dialog import show_expression
from ..components.form import hint, note, number_input
from ..components.guides import GuidesLayer, OnionLayer, guide_button, show_guides
from ..components.live_mix_dialog import show_live_mix
from ..components.mixer import show_mixer
from ..components.motion_dialog import show_markers, show_timing
from ..components.motion_table import export_table, output_title
from ..components.page_frame import message
from ..components.pose_library import show_poses
from ..components.range_dialog import show_range
from ..components.scene_dialog import SceneryLayer
from ..components.stage import backdrop, backdrop_menu, player_layers, stage_gestures, zoom_buttons
from ..components.stage_bar import return_button, stage_bar, stage_mark
from ..components.texture_view import TextureView
from ..components.transport import speed_menu
from ..components.voice_dialog import show_voice
from ..components.workbench import Pair, use_workbench
from ..icons import AppIcon, StateIcon
from ..stores.app_state import use_shell
from ..stores.editor import EMPTY, FAILED, LOADING, READY
from ..stores.tasks import MOTION, TEXTURES
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .editor_live2d import live2d_panel, live2d_tools
from .editor_look import texture_tools


def button(shell, icon, tip: str, action, *, on: bool = False, disabled: bool = False) -> ft.IconButton:
    return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action(),
                         icon_color=palette_for(shell.page).primary if on and not disabled else None)


# ── the top ──────────────────────────────────────────────────────────────────


def _status(shell) -> str:
    state = shell.editor.state
    if state.recovery_error:
        return tr("The recovery point failed: ", "恢复点写入失败：", "復元ポイントの作成に失敗：") + state.recovery_error
    if state.recovered:
        return tr("Recovered copy, not saved yet", "恢复的副本，尚未保存", "復元したコピー（未保存）")
    if state.recovery_time and state.dirty:
        return tr(f"Recovery point {state.recovery_time}", f"恢复点 {state.recovery_time}", f"復元ポイント {state.recovery_time}")
    return "" if edition.remote() else state.saved


def _bar(shell) -> ft.Control:
    store, editing, run = shell.editor, shell.editing, shell.page.run_task
    state = store.state
    off = state.phase != READY or bool(state.busy)
    marks = [stage_mark(shell, tr("Unsaved", "未保存", "未保存"), "warning")] if state.dirty else []
    wide = shell.state.layout.toolbar
    right: list[ft.Control] = []
    if state.busy:
        right += [ft.ProgressRing(value=state.progress, width=Size.ICON, height=Size.ICON, tooltip=state.busy),
                  *([note(shell, state.busy, lines=1)] if wide else []),
                  button(shell, AppIcon.REMOVE, tr("Cancel", "取消", "キャンセル"), store.cancel)]

    def item(text: str, icon, action, *, disabled: bool = False) -> ft.PopupMenuItem:
        return ft.PopupMenuItem(content=text, icon=icon, disabled=disabled, on_click=lambda _e: action())

    busy = bool(state.busy)
    recover = tr("Recovery points", "恢复工程", "復元ポイント")
    opening = [item(spine_create.title(), AppIcon.ADD, lambda: spine_create.show_create(shell), disabled=busy),
               item(tr("File…", "文件…", "ファイル…"), AppIcon.OPEN_FILE, lambda: run(editing.pick), disabled=busy),
               item(tr("ZIP or files…", "ZIP 或多个文件…", "ZIP・ファイル…") if edition.android() else tr("Folder…", "文件夹…", "フォルダー…"),
                    AppIcon.FOLDER, lambda: run(editing.pick_folder), disabled=busy),
               item(tr("Close the model", "关闭模型", "モデルを閉じる"), AppIcon.REMOVE, lambda: run(editing.close_model), disabled=busy)]
    exports = [item(tr("Animation…", "动画…", "アニメーション…"), None, editing.export_animation, disabled=off or not store.duration),
               item(tr("Motion JSON…", "动作数据 JSON…", "モーション JSON…"), AppIcon.DOWNLOAD,
                    lambda: run(editing.export_motion), disabled=off or not state.animation),
               item(cast_dialog.title() + "…", AppIcon.CAST, lambda: cast_dialog.show_cast(shell, editor=True), disabled=off),
               item(tr("Motion sequence…", "动作串联…", "モーションシーケンス…"), AppIcon.MONTAGE,
                    lambda: show_batch(shell, editor=True, sequence=True), disabled=off),
               item(tr("Batch export…", "批量导出动作…", "一括書き出し…"), AppIcon.PLAYLIST,
                    lambda: show_batch(shell, editor=True), disabled=off),
               item(tr("Model…", "模型…", "モデル…"), None, lambda: run(editing.export_model), disabled=off)]
    exports.insert(0 if edition.android() else len(exports),
                   item(editing.android_title() + "…", AppIcon.BACKDROP, lambda: run(editing.export_android), disabled=off))
    exports.insert(0, item(tr("Current pose PNG…", "当前姿态 PNG…", "現在のポーズを PNG に…"), AppIcon.CAPTURE,
                           editing.export_pose, disabled=off))
    wallpaper = []
    if edition.android_wallpaper():
        wallpaper.append(item(tr("Use as live wallpaper…", "用作动态壁纸…", "ライブ壁紙にする…"),
                              AppIcon.BACKDROP, lambda: run(editing.export_android, True), disabled=off))
    if state.kind == LIVE2D:
        exports += [item(tr("Expression editor · exp3.json…", "表情编辑器 · exp3.json…", "表情エディター · exp3.json…"), AppIcon.EDIT,
                         lambda: show_expression(shell), disabled=off),
                    item(tr("ViewerEX click-to-change package…", "ViewerEX 点击换装包…", "ViewerEX 着せ替えパッケージ…"), None,
                         lambda: run(editing.look.export_package), disabled=off),
                    item(tr("ViewerEX project from several models…", "ViewerEX 换装工程（多个模型）…", "ViewerEX 着せ替えプロジェクト…"), None,
                         shell.tooling.show_mod)]
    save = tr("Save an edited copy", "将编辑后的副本保存到新文件夹", "編集済みコピーを保存")
    layout = shell.state.layout
    crowded = layout.tight_header and (edition.android_wallpaper() or shell.state.placing or shell.state.returning)
    undo = hint(tr("Undo", "撤销", "元に戻す"), "undo")
    if layout.minimal_bar or (crowded and (shell.state.placing or shell.state.returning)):
        opening.insert(0, item(undo, AppIcon.UNDO, store.undo, disabled=off or not state.can_undo))
    else:
        right.append(button(shell, AppIcon.UNDO, undo, store.undo, disabled=off or not state.can_undo))
    redo = hint(tr("Redo", "重做", "やり直す"), "redo")
    if layout.tight_header:
        opening.insert(0, item(redo, AppIcon.REDO, store.redo, disabled=off or not state.can_redo))
    else:
        right.append(button(shell, AppIcon.REDO, redo, store.redo, disabled=off or not state.can_redo))
    if wide:
        right += [
            button(shell, AppIcon.HISTORY, recover, lambda: run(editing.recover), disabled=busy),
            ft.PopupMenuButton(icon=AppIcon.OPEN_FILE, tooltip=tr("Open", "打开", "開く"), disabled=busy, items=opening),
            ft.PopupMenuButton(icon=AppIcon.EXPORT, tooltip=tr("Export", "导出", "書き出し"), disabled=off, items=[*wallpaper, *exports]),
            ft.FilledButton(tr("Save", "保存", "保存"), icon=AppIcon.SAVE, disabled=off, tooltip=hint(save, "save"), on_click=lambda _e: run(editing.save))]
    else:
        if layout.minimal_bar and crowded:
            opening.insert(0, item(hint(save, "save"), AppIcon.SAVE, lambda: run(editing.save), disabled=off))
        else:
            right.append(button(shell, AppIcon.SAVE, hint(save, "save"), lambda: run(editing.save), on=True, disabled=off))
        right += [
            ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("More", "更多", "その他"), items=[
                *wallpaper, item(command_palette.title(), AppIcon.SEARCH, lambda: command_palette.show(shell), disabled=off),
                *opening, ft.PopupMenuItem(), item(recover, AppIcon.HISTORY, lambda: run(editing.recover), disabled=busy), ft.PopupMenuItem(),
                item(tr("Export", "导出", "書き出し"), AppIcon.EXPORT, lambda: None, disabled=True), *exports])]
    return stage_bar(shell, state, marks=marks, detail=note(shell, text, lines=1) if (text := _status(shell)) else None, right=right)


# ── the stage ────────────────────────────────────────────────────────────────


def _stage(shell, space) -> ft.Control:
    store = shell.editor
    state, doc = store.state, store.doc
    layers: list[ft.Control] = []
    if store.player is not None:
        layers.extend([SceneryLayer(store, False), *player_layers(store), SceneryLayer(store, True), OnionLayer(store), GuidesLayer(store, True), doc.overlay])
    if state.phase == LOADING:
        layers.append(ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=ft.ProgressRing()))
    ready = state.phase == READY
    picture = ft.GestureDetector(
        expand=True, drag_interval=16, on_size_change=lambda e: store.stage_resized(e.width, e.height), **stage_gestures(store),
        on_tap_up=lambda e: store.tapped(e.local_position.x, e.local_position.y),
        content=ft.Stack(expand=True, alignment=ft.Alignment.CENTER, controls=layers))
    tools = (live2d_tools(shell, space.width < 494) if state.kind == LIVE2D else _spine().spine_tools(shell, space.narrow)) if ready else []
    ground = backdrop_menu(shell, state)
    aids = []
    if space.width < 406:
        ground.items.insert(0, ft.PopupMenuItem(icon=AppIcon.GUIDES, disabled=not ready,
                content=hint(tr("Compare and guides", "参考图与辅助线", "比較とガイド"), "guides"),
                on_click=lambda _e: show_guides(shell, store, editor=True)))
    else:
        aids.append(guide_button(shell, store, editor=True, disabled=not ready))
    if ready and state.animation:
        armed = state.recording
        record = hint(tr("Record a pose or bone drag", "录制摆姿或骨骼拖动", "ポーズやボーンのドラッグを記録"), "record")
        tools.insert(0, ft.IconButton(key="record", icon=AppIcon.STOP if armed else AppIcon.RECORD,
                     icon_color=palette_for(shell.page).danger.fg if armed else None,
                     tooltip=tr("Disarm", "取消录制", "記録を解除") if armed else record,
                     on_click=lambda _e: store.recorder.toggle()))
        if armed:
            label = tr("Recording", "录制中", "記録中") if armed == "capturing" else (
                tr("Drag model", "拖动模型开始", "モデルをドラッグ") if state.kind == LIVE2D else
                tr("Drag bone", "拖动骨骼开始", "ボーンをドラッグ"))
            palette = palette_for(shell.page)
            layers.append(ft.Container(left=Space.SM, top=Space.SM, ignore_interactions=True,
                           padding=Space.SM, border_radius=Radius.CHIP, bgcolor=palette.surface,
                           content=ft.Text(label, style=text_style(TYPE.label, color=palette.danger.fg))))
    return ft.Column(expand=True, spacing=0, controls=[
        ft.Container(expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, state.backdrop), content=picture),
        ft.Container(
            bgcolor=palette_for(shell.page).surface, height=44, padding=ft.Padding.symmetric(horizontal=Space.SM),
            content=ft.Row(spacing=0, controls=[
                ft.Row(expand=True, spacing=0, scroll=ft.ScrollMode.AUTO, controls=tools), ft.VerticalDivider(width=Space.SM),
                *zoom_buttons(store, disabled=not ready, brief=space.tight), *aids, ground])),
    ])


def _spine():
    from . import editor_spine

    return editor_spine


# ── the timeline ─────────────────────────────────────────────────────────────


def interpolation_label(kind: str) -> str:
    return {curves.LINEAR: tr("Linear", "线性", "リニア"), curves.STEPPED: tr("Stepped", "阶梯", "ステップ"),
            curves.INVERSE_STEPPED: tr("Inverse stepped", "反向阶梯", "逆ステップ"),
            curves.BEZIER: tr("Bezier", "贝塞尔", "ベジェ")}[kind]


def _clock_menu(shell, *, disabled: bool) -> ft.Control:
    store = shell.editor
    clock = store.short_clock if shell.state.layout.narrow_stage else store.clock
    fps = f"  ·  {store.frame_rate:g} FPS"
    actions = [
        ("jump_time", tr("Go to time…", "定位到指定时间…", "指定した時刻に移動…"), lambda: shell.page.run_task(shell.editing.jump_time)),
        ("previous_frame", tr("Previous frame", "上一帧", "前のフレーム") + fps, lambda: store.step_frame(-1)),
        ("next_frame", tr("Next frame", "下一帧", "次のフレーム") + fps, lambda: store.step_frame(1)),
        ("previous_key", tr("Previous key", "上一关键帧", "前のキー"), lambda: store.step_key(-1)),
        ("next_key", tr("Next key", "下一关键帧", "次のキー"), lambda: store.step_key(1)),
        ("previous_event", tr("Previous event", "上一个事件", "前のイベント"), lambda: store.step_marker(-1)),
        ("next_event", tr("Next event", "下一个事件", "次のイベント"), lambda: store.step_marker(1))]
    return ft.PopupMenuButton(
        tooltip=tr("Go to a time, frame or key", "按时间、帧或关键帧定位", "時刻・フレーム・キーに移動"), disabled=disabled,
        content=ft.Container(padding=ft.Padding.symmetric(horizontal=Space.SM), content=ft.Row([clock], tight=True)),
        items=[ft.PopupMenuItem(content=hint(label, key), on_click=lambda _e, fn=action: fn(),
                                disabled=key in ("previous_key", "next_key") and not store.frames()) for key, label, action in actions])


@ft.component
def _solo(curve, track):
    revision, change = ft.use_state(0)

    def isolate(channel):
        curve.isolate(channel)
        change(revision + 1)

    return ft.PopupMenuButton(icon=AppIcon.TRACK, tooltip=tr("Isolate a channel", "单独显示通道", "チャンネルを単独表示"),
        items=[ft.PopupMenuItem(content=channel or tr("All channels", "全部通道", "すべてのチャンネル"), checked=curve.solo == channel,
                                on_click=lambda _e, c=channel: isolate(c)) for channel in ("", *track.channels)])


def _key_tools(shell) -> list[ft.Control]:
    """The numbers of the selected key."""
    store = shell.editor
    state, track = store.state, store.track
    frames = store.frames()
    if track is None or state.key is None or state.key >= len(frames):
        return []
    frame = frames[state.key]
    parts: list[ft.Control] = [number_input(
        shell, tr("Time", "时间", "時間"), frame["time"], lambda v: store.change_key(time=v), width=84)]
    for channel in track.channels:
        parts.append(number_input(shell, {"value": tr("Value", "数值", "値")}.get(channel, channel.upper()), frame[channel],
                                  lambda v, c=channel: store.change_key(values={c: v}), width=84))
    if state.key < len(frames) - 1:
        kinds = store.doc.interpolations
        kind = frame.get("interpolation", curves.LINEAR)
        parts.append(ft.PopupMenuButton(
            tooltip=tr("Towards the next key", "到下一关键帧的插值", "次のキーまでの補間"),
            items=[ft.PopupMenuItem(content=interpolation_label(k), checked=k == kind,
                                    on_click=lambda _e, k=k: store.set_interpolation(k)) for k in kinds],
            content=ft.Container(padding=Space.SM, content=ft.Text(interpolation_label(kind), style=text_style(TYPE.label)))))
    return parts


def _key_menu(shell, *, disabled: bool) -> ft.Control:
    store = shell.editor
    state, keys = store.state, store.keys
    selected = state.key is not None
    copied = f" ({state.copied})" if state.copied else ""
    region = (tr("Copy marked range", "复制区间内的关键帧", "範囲のキーをコピー") if state.play_range else
              tr("Copy entire track", "复制整条轨道", "トラック全体をコピー"))
    copy = tr("Copy selected key", "复制所选关键帧", "選択キーをコピー") if selected else region
    cut = (tr("Cut selected key", "剪切所选关键帧", "選択キーを切り取り") if selected else
           tr("Cut marked range", "剪切区间内的关键帧", "範囲のキーを切り取り") if state.play_range else
           tr("Cut entire track", "剪切整条轨道", "トラック全体を切り取り"))

    def entry(label, action, *, off=False, checked=None, icon=None):
        return ft.PopupMenuItem(content=label, disabled=off, checked=checked, icon=icon, on_click=lambda _e: action())

    no_keys = not store.frames()
    items = [
        entry(hint(tr("Keyframe overview…", "关键帧总览…", "キー一覧…"), "key_overview"),
              lambda: show_dope_sheet(shell), icon=AppIcon.LAYERS),
        entry(hint(copy, "copy_keys"), keys.copy, icon=AppIcon.COPY, off=no_keys),
        entry(hint(cut, "cut_keys"), lambda: keys.copy(cut=True), off=no_keys),
        *([entry(region, lambda: keys.copy(region=True))] if selected else []),
        entry(hint(tr("Paste here", "粘贴到此处", "ここに貼り付け") + copied, "paste_keys"), keys.paste, off=not state.copied),
        entry(tr("Paste over matching times", "粘贴并覆盖同一时刻的帧", "同じ時刻のキーを上書き"),
              lambda: keys.paste(replace=True), off=not state.copied),
        ft.PopupMenuItem(),
        entry(hint(tr("Move key back a frame", "关键帧前移一帧", "キーを 1 フレーム前へ"), "nudge_left"), lambda: keys.nudge(-1), off=not selected),
        entry(hint(tr("Move key forward a frame", "关键帧后移一帧", "キーを 1 フレーム後へ"), "nudge_right"), lambda: keys.nudge(1), off=not selected),
        entry(hint(tr("Snap cursor and keys", "播放头和关键帧吸附到整帧", "再生位置とキーをスナップ"), "snap"), store.toggle_grid, checked=state.snap),
        entry(tr("Show frames", "显示帧号", "フレーム番号を表示"), lambda: store.toggle_grid(numbers=True), checked=state.frame_numbers),
        ft.PopupMenuItem(),
        entry(tr("Zoom in on playhead", "放大播放头附近", "再生位置を拡大"), lambda: store.curve.zoom_time(2), icon=AppIcon.ZOOM_IN),
        entry(tr("Zoom out", "缩小时间轴", "時間軸を縮小"), lambda: store.curve.zoom_time(.5), icon=AppIcon.ZOOM_OUT),
        entry(tr("Fit marked range", "适应所选区间", "範囲に合わせる"), lambda: store.curve.zoom_time(0), off=not state.play_range),
        entry(tr("Fit full timeline", "显示完整时间轴", "時間軸全体を表示"), lambda: store.curve.zoom_time(None), icon=AppIcon.FIT)]
    return ft.PopupMenuButton(icon=AppIcon.TRACK, tooltip=tr("Keyframe tools", "关键帧工具", "キーツール"),
                              disabled=disabled, items=items)


def _timeline(shell, space) -> ft.Control:
    store, editing, run = shell.editor, shell.editing, shell.page.run_task
    state = store.state
    palette = palette_for(shell.page)
    ready = state.phase == READY
    names = store.doc.animations() if store.doc is not None else {}
    track = store.track
    still = not ready or not state.animation
    view = shell.state.layout
    wanted, set_wanted = ft.use_state(app_config.get("timeline_open"))
    wanted_short, set_wanted_short = ft.use_state(False)
    # A low window starts without the curve; above a sheet there is room for one of the two.
    covered = not view.side_panel and shell.state.panel_open
    opened = (wanted_short if view.short else wanted) and not covered

    def fold() -> None:
        if covered:
            shell.show_panel(False)
        if view.short:
            set_wanted_short(not opened)
        else:
            app_config.set("timeline_open", not opened)
            set_wanted(not opened)

    narrow = space.narrow
    choose = [
        ft.Dropdown(key=f"animations:{state.revision}:{state.animation}", width=space.motion_width, dense=True, editable=True, enable_filter=True,
                    disabled=not ready, text_size=TYPE.body.size if narrow else None,
                    content_padding=ft.Padding.symmetric(horizontal=Space.SM) if narrow else None,
                    hint_text=tr("No animation", "没有动作", "モーションなし"), value=(state.animation or " ") if state.animation in names else None, menu_height=360,
                    # An entry without a name (Spine's setup pose) needs a key all the same.
                    options=[ft.DropdownOption(key=n or " ", text=label) for n, label in names.items()],
                    on_select=lambda e: store.select_animation("" if e.control.value == " " else e.control.value or ""),
                    on_focus=lambda _e: setattr(shell, "typing", True), on_blur=lambda _e: setattr(shell, "typing", False))]
    manage = [
        button(shell, AppIcon.ADD, hint(tr("New animation", "新建动作", "新しいモーション"), "new_animation"),
               lambda: run(editing.new_animation), disabled=not ready),
        button(shell, AppIcon.COPY, hint(tr("Copy the animation", "复制动作", "モーションを複製"), "copy_animation"),
               lambda: run(editing.copy_animation), disabled=still),
        button(shell, AppIcon.DELETE, tr("Delete the animation", "删除动作", "モーションを削除"),
               lambda: run(editing.delete_animation), disabled=still)]
    motion_items = [
        ft.PopupMenuItem(icon=AppIcon.POSE, content=hint(tr("Pose library…", "姿态库…", "ポーズライブラリ…"), "pose_library"),
                         disabled=not ready, on_click=lambda _e: show_poses(shell)),
        ft.PopupMenuItem(icon=AppIcon.TIME, content=hint(tr("Motion settings…", "动作属性与变速…", "モーション設定と伸縮…"), "motion_settings"),
                         disabled=still, on_click=lambda _e: show_timing(shell)),
        ft.PopupMenuItem(icon=AppIcon.EVENT, content=hint(tr("Motion events…", "动作事件…", "モーションイベント…"), "event_list"),
                         disabled=still, on_click=lambda _e: show_markers(shell)),
        ft.PopupMenuItem(icon=AppIcon.CAMERA, content=hint(tr("Camera track…", "镜头轨道…", "カメラトラック…"), "camera"),
                         disabled=still, on_click=lambda _e: show_camera(shell)),
        ft.PopupMenuItem(icon=AppIcon.ADD_KEY, content=hint(tr("Record camera key", "记录镜头关键帧", "カメラキーを記録"), "camera_key"),
                         disabled=still, on_click=lambda _e: store.camera.capture()),
        ft.PopupMenuItem(icon=AppIcon.RANGE, content=tr("Trim a copy…", "提取为新动作…", "切り出して複製…"),
                         disabled=still, on_click=lambda _e: show_range(store, extract=True)),
        ft.PopupMenuItem(icon=AppIcon.RENAME, content=(tr("Move to new group…", "移至新动作组…", "新しいグループへ移動…") if state.kind == LIVE2D else
                         tr("Rename…", "重命名…", "名前を変更…")), disabled=still, on_click=lambda _e: run(editing.rename_animation)),
        ft.PopupMenuItem(icon=AppIcon.IMPORT, content=hint(tr("Import motion / CSV…", "导入动作 / CSV…", "モーション・CSV を読み込む…"), "import_motion"),
                         disabled=not ready, on_click=lambda _e: run(editing.import_motion)),
        ft.PopupMenuItem(icon=AppIcon.DOWNLOAD, content=tr("Export motion JSON…", "导出动作 JSON…", "モーション JSON を書き出す…"),
                         disabled=still, on_click=lambda _e: run(editing.export_motion)),
        ft.PopupMenuItem(icon=AppIcon.DOWNLOAD, content=output_title() + " (CSV / TSV)…",
                         disabled=still, on_click=lambda _e: run(export_table, shell))]
    if state.kind == LIVE2D:
        motion_items.insert(2, ft.PopupMenuItem(icon=AppIcon.TRACK, disabled=still, on_click=lambda _e: show_bake(shell),
                              content=tr("Bake effects…", "烘焙效果…", "効果をベイク…")))
        motion_items.insert(2, ft.PopupMenuItem(icon=AppIcon.VOICE, disabled=not ready, on_click=lambda _e: show_voice(shell),
                              content=tr("Voice and lip sync…", "配音与口型…", "音声とリップシンク…")))
        motion_items.insert(2, ft.PopupMenuItem(icon=AppIcon.MIXER, disabled=not ready or not store.doc.limits,
                              on_click=lambda _e: show_live_mix(shell),
                              content=tr("Live2D motion mixer…", "Live2D 动作混合…", "Live2D モーション合成…")))
    else:
        motion_items.insert(2, ft.PopupMenuItem(icon=AppIcon.TRACK, disabled=still, on_click=lambda _e: show_bake(shell),
                              content=tr("Bake mixer tracks…", "烘焙混合轨道…", "トラックをベイク…")))
        motion_items.insert(2, ft.PopupMenuItem(icon=AppIcon.MIXER, disabled=still, on_click=lambda _e: show_mixer(shell, editor=True),
                              content=tr("Spine motion mixer…", "Spine 动作混合…", "Spine モーション合成…")))
    play = [button(shell, StateIcon.PLAY_PAUSE.pick(state.playing), hint(tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), "play"),
                   store.toggle_play, disabled=still)]
    rest = [
        button(shell, StateIcon.LOOP.pick(state.looping), tr("Repeat", "循环播放", "繰り返し"),
               lambda: setattr(state, "looping", not state.looping), on=state.looping, disabled=still),
        speed_menu(store, brief=not space.roomy), *audio_button(shell, store, disabled=not ready),
        *([number_input(shell, tr("Seconds", "时长", "長さ"), store.duration, store.doc.set_duration, width=80, disabled=still)]
          if hasattr(store.doc, "set_duration") else [])]
    clock = [_clock_menu(shell, disabled=still)]
    keys = [
        button(shell, AppIcon.ADD_KEY, hint(tr("Key the present value here", "在当前时间添加关键帧", "現在の値をキーにする"), "add_key"),
               store.add_key, disabled=still or (track is None and not store.mesh)),
        button(shell, AppIcon.DELETE_KEY, hint(tr("Delete the key", "删除所选关键帧", "キーを削除"), "delete_key"),
               store.delete_key, disabled=still or (state.key is None and not store.mesh)),
        button(shell, StateIcon.TIMELINE.pick(opened), tr("Show or hide the curve", "展开 / 收起曲线", "カーブの表示"), fold)]
    tools = _key_menu(shell, disabled=still)
    rule = ft.VerticalDivider(width=Space.LG)
    if not space.roomy:
        # Use the actual remaining width. The current position, play and key tools stay on screen.
        def menu_item(control):
            return ft.PopupMenuItem(key=control.key, content=control.tooltip, icon=control.icon,
                                    on_click=control.on_click, disabled=control.disabled)

        sound = [c for c in rest[2:] if getattr(c, "key", "") == "audio-preview"]
        if space.tight:
            motion_items.extend(menu_item(c) for c in sound)

        more = ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("Playback and editing", "播放与编辑", "再生と編集"), items=[
            *([menu_item(keys[1])] if space.tight else []), *map(menu_item, manage), *motion_items,
            *([ft.PopupMenuItem(), ft.PopupMenuItem(content=rest[0].tooltip, checked=state.looping,
                                                    disabled=still, on_click=rest[0].on_click)] if space.tight else []),
            *(rest[1].items if narrow else [])])
        groups = [*play, *choose, *clock, *([] if narrow else [rest[1]]),
                  *([] if space.tight else [rest[0], *sound]), keys[0], *([] if space.tight else [keys[1]]),
                  tools, keys[2], more]
        if space.minimal:
            more.items[:0] = [menu_item(keys[0]), menu_item(keys[2])]
            if not tools.disabled:
                more.items.extend([ft.PopupMenuItem(), *tools.items])
            groups = [*play, *choose, *clock, more]
    else:
        actions = ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("Motion tools", "动作工具", "モーション操作"),
                                     disabled=not ready, items=[*motion_items, ft.PopupMenuItem(), *[
            ft.PopupMenuItem(content=c.tooltip, icon=c.icon, on_click=c.on_click, disabled=c.disabled) for c in manage[1:]]])
        groups = [*choose, manage[0], actions, rule, *play, *rest, *clock, ft.VerticalDivider(width=Space.LG), tools, *keys]
    head = ft.Row(spacing=0, scroll=ft.ScrollMode.AUTO, height=52, controls=groups)
    parts: list[ft.Control] = [head]
    if opened:
        label = state.track or tr("No track", "未选择轨道", "トラックなし")
        fields = _key_tools(shell)
        parts.append(ft.Row(spacing=Space.XS, height=44, controls=[
            ft.Container(expand=1, padding=ft.Padding.only(left=Space.SM), content=ft.Text(
                label, tooltip=label, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label))),
            *([_solo(store.curve, track)] if track and len(track.channels) > 1 else []),
            *([ft.Row(expand=3, scroll=ft.ScrollMode.AUTO, spacing=Space.SM, controls=fields)] if fields else [])]))
        parts.append(ft.Container(height=view.curve_height(), bgcolor=palette.lowest, border_radius=Radius.CONTROL,
                                  clip_behavior=ft.ClipBehavior.HARD_EDGE, content=ft.Row(
                                      vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[store.curve])))
    return ft.Container(bgcolor=palette.surface, padding=ft.Padding.only(left=Space.MD, right=Space.MD, bottom=Space.SM),
                        content=ft.Column(tight=True, spacing=0, controls=parts))


# ── the page ─────────────────────────────────────────────────────────────────


@ft.component
def EditorPage():
    shell = use_shell()
    store, editing = shell.editor, shell.editing
    state, _ = ft.use_state(store.state)
    ft.use_state(shell.audio.state)
    workbench, space = use_workbench()
    run = shell.page.run_task
    if state.phase == EMPTY:
        return message(
            shell, AppIcon.EDIT, tr("Nothing to edit", "尚未打开要编辑的模型", "編集するモデルがありません"),
            tr("Open a model, a saved project or a package. The editor works on a copy: your files are never changed.",
               "打开模型、已保存的工程或资源包。编辑始终在副本上进行，不会改动原文件。",
               "モデル・保存済みプロジェクト・パッケージを開いてください。編集はコピーに対して行われます。"),
            actions=[ft.OutlinedButton(spine_create.title(), key="new-spine", icon=AppIcon.ADD, on_click=lambda _e: spine_create.show_create(shell)),
                     ft.OutlinedButton(tr("Recover…", "恢复工程…", "復元…"), icon=AppIcon.HISTORY, on_click=lambda _e: run(editing.recover)),
                     ft.OutlinedButton(tr("Open folder", "打开文件夹", "フォルダーを開く"), icon=AppIcon.FOLDER,
                                       on_click=lambda _e: run(editing.pick_folder)),
                     ft.FilledButton(tr("Open file", "打开文件", "ファイルを開く"), icon=AppIcon.OPEN_FILE,
                                     on_click=lambda _e: run(editing.pick))])
    if state.phase == FAILED:
        actions: list[ft.Control] = [ft.OutlinedButton(tr("Open another", "打开其他模型", "別のモデルを開く"), icon=AppIcon.OPEN_FILE,
                                                       on_click=lambda _e: run(editing.pick))]
        if shell.state.returning or shell.state.placing:
            actions.insert(0, return_button(shell))
        if state.needs_live2d and shell.state.runtimes is not None and shell.state.runtimes.live2d_offered:
            actions.append(ft.FilledButton(tr("Set up Live2D", "启用 Live2D", "Live2D を有効化"),
                                           on_click=lambda _e: run(shell.set_up_live2d)))
        return message(shell, AppIcon.ERROR, tr(f"Could not edit {state.name}", f"无法编辑 {state.name}", f"{state.name} を編集できません"),
                       state.error, actions=actions, danger=True)

    panel: ft.Control = ft.Container()
    if store.doc is not None and state.phase == READY:
        panel = live2d_panel(shell) if state.kind == LIVE2D else _spine().spine_panel(shell)
    side = ft.Container(bgcolor=palette_for(shell.page).surface, content=panel,
                        padding=ft.Padding.only(left=Space.SM, right=Space.MD, top=Space.MD if shell.state.layout.side_panel else 0, bottom=Space.SM))
    # The player stays in its place: what a task does not need is hidden, and what it adds stands after it.
    beside = None
    if state.task == TEXTURES and store.doc is not None and state.phase == READY:
        beside = TextureView(store.doc, texture_tools(shell, store.doc) if state.kind == LIVE2D else [])
    work = ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        Pair(_stage(shell, space), beside), ft.Container(visible=state.task == MOTION, content=_timeline(shell, space))])
    bench = workbench(work, side)
    bench.disabled = bool(state.busy)
    return ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[_bar(shell), bench])
