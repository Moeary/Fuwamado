"""The editor: a stage, the side panel of the open kind of model and the timeline."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...config import app_config
from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation import curves, playback
from ..components.form import badge, hint, note, number_input
from ..components.page_frame import message
from ..components.stage import backdrop, backdrop_menu, player_layers, scroll_zoom, zoom_buttons
from ..components.stage_bar import stage_bar
from ..components.texture_view import TextureView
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
    marks = [badge(shell, tr("Unsaved", "未保存", "未保存"), "warning")] if state.dirty else []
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
    opening = [item(tr("File…", "文件…", "ファイル…"), AppIcon.OPEN_FILE, lambda: run(editing.pick), disabled=busy),
               item(tr("Folder…", "文件夹…", "フォルダー…"), AppIcon.FOLDER, lambda: run(editing.pick_folder), disabled=busy),
               item(tr("Close the model", "关闭模型", "モデルを閉じる"), AppIcon.REMOVE, lambda: run(editing.close_model), disabled=busy)]
    exports = [item(tr("Animation…", "动画…", "アニメーション…"), None, editing.export_animation, disabled=off),
               item(tr("Model…", "模型…", "モデル…"), None, lambda: run(editing.export_model), disabled=off)]
    if state.kind == LIVE2D:
        exports += [item(tr("ViewerEX click-to-change package…", "ViewerEX 点击换装包…", "ViewerEX 着せ替えパッケージ…"), None,
                         lambda: run(editing.look.export_package), disabled=off),
                    item(tr("ViewerEX project from several models…", "ViewerEX 换装工程（多个模型）…", "ViewerEX 着せ替えプロジェクト…"), None,
                         shell.tooling.show_mod)]
    save = tr("Save an edited copy", "将编辑后的副本保存到新文件夹", "編集済みコピーを保存")
    right += [
        button(shell, AppIcon.UNDO, hint(tr("Undo", "撤销", "元に戻す"), "undo"), store.undo, disabled=off or not state.can_undo),
        button(shell, AppIcon.REDO, hint(tr("Redo", "重做", "やり直す"), "redo"), store.redo, disabled=off or not state.can_redo)]
    if wide:
        right += [
            button(shell, AppIcon.HISTORY, recover, lambda: run(editing.recover), disabled=busy),
            ft.PopupMenuButton(icon=AppIcon.OPEN_FILE, tooltip=tr("Open", "打开", "開く"), disabled=busy, items=opening),
            ft.PopupMenuButton(icon=AppIcon.EXPORT, tooltip=tr("Export", "导出", "書き出し"), disabled=off, items=exports),
            ft.FilledButton(tr("Save", "保存", "保存"), icon=AppIcon.SAVE, disabled=off, tooltip=hint(save, "save"), on_click=lambda _e: run(editing.save))]
    else:
        right += [
            button(shell, AppIcon.SAVE, hint(save, "save"), lambda: run(editing.save), on=True, disabled=off),
            ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("More", "更多", "その他"), items=[
                *opening, ft.PopupMenuItem(), item(recover, AppIcon.HISTORY, lambda: run(editing.recover), disabled=busy), ft.PopupMenuItem(),
                item(tr("Export", "导出", "書き出し"), AppIcon.EXPORT, lambda: None, disabled=True), *exports])]
    return stage_bar(shell, state, marks=marks, detail=note(shell, text, lines=1) if (text := _status(shell)) else None, right=right)


# ── the stage ────────────────────────────────────────────────────────────────


def _stage(shell) -> ft.Control:
    store = shell.editor
    state, doc = store.state, store.doc
    layers: list[ft.Control] = []
    if store.player is not None:
        layers += player_layers(store)
        layers.append(doc.overlay)
    if state.phase == LOADING:
        layers.append(ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=ft.ProgressRing()))
    ready = state.phase == READY
    picture = ft.GestureDetector(
        expand=True, drag_interval=16, on_size_change=lambda e: store.stage_resized(e.width, e.height), on_scroll=scroll_zoom(store),
        on_tap_up=lambda e: store.tapped(e.local_position.x, e.local_position.y),
        on_pan_start=lambda e: store.drag_start(e.local_position.x, e.local_position.y),
        on_pan_update=lambda e: store.drag_move(e.local_position.x, e.local_position.y, e.local_delta.x, e.local_delta.y),
        on_pan_end=lambda _e: store.drag_end(),
        content=ft.Stack(expand=True, alignment=ft.Alignment.CENTER, controls=layers))
    tools = [*(live2d_tools(shell) if state.kind == LIVE2D else _spine().spine_tools(shell)), ft.VerticalDivider(width=Space.MD)] \
        if ready else []
    return ft.Column(expand=True, spacing=0, controls=[
        ft.Container(expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, state.backdrop), content=picture),
        ft.Container(
            bgcolor=palette_for(shell.page).surface, height=44, padding=ft.Padding.symmetric(horizontal=Space.SM),
            content=ft.Row(spacing=0, scroll=ft.ScrollMode.AUTO, controls=[
                *tools, *zoom_buttons(store, disabled=not ready), backdrop_menu(shell, state)])),
    ])


def _spine():
    from . import editor_spine

    return editor_spine


# ── the timeline ─────────────────────────────────────────────────────────────


def interpolation_label(kind: str) -> str:
    return {curves.LINEAR: tr("Linear", "线性", "リニア"), curves.STEPPED: tr("Stepped", "阶梯", "ステップ"),
            curves.INVERSE_STEPPED: tr("Inverse stepped", "反向阶梯", "逆ステップ"),
            curves.BEZIER: tr("Bezier", "贝塞尔", "ベジェ")}[kind]


def _playback_menu(shell) -> ft.Control:
    store = shell.editor
    state = store.state

    def here(which: int) -> None:
        start, end = playback.clip(state.play_range, store.duration)
        store.set_range(*((store.time, end) if which == 0 else (start, store.time)))

    items = [ft.PopupMenuItem(content=f"{s:g}×", checked=s == state.speed, on_click=lambda _e, s=s: setattr(state, "speed", s))
             for s in playback.SPEEDS]
    items += [
        ft.PopupMenuItem(),
        ft.PopupMenuItem(content=tr("Range starts here", "区间从此处开始", "ここから再生"), on_click=lambda _e: here(0)),
        ft.PopupMenuItem(content=tr("Range ends here", "区间到此处结束", "ここまで再生"), on_click=lambda _e: here(1)),
        ft.PopupMenuItem(content=tr("Play everything", "取消区间", "範囲を解除"), disabled=state.play_range is None,
                         on_click=lambda _e: store.clear_range())]
    label = f"{state.speed:g}×"
    if state.play_range:
        label += f"  {state.play_range[0]:.2f}–{state.play_range[1]:.2f}"
    return ft.PopupMenuButton(tooltip=tr("Speed and range", "播放速度与区间", "速度と範囲"), items=items, content=ft.Container(
        padding=Space.SM, content=ft.Text(label, style=text_style(TYPE.label))))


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


def _timeline(shell) -> ft.Control:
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

    narrow = view.narrow_stage
    choose = [
        ft.Dropdown(key=f"animations:{state.revision}:{state.animation}", width=150 if narrow else 220, dense=True, editable=True, enable_filter=True,
                    disabled=not ready,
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
    play = [button(shell, StateIcon.PLAY_PAUSE.pick(state.playing), hint(tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), "play"),
                   store.toggle_play, disabled=still)]
    rest = [
        button(shell, StateIcon.LOOP.pick(state.looping), tr("Repeat", "循环播放", "繰り返し"),
               lambda: setattr(state, "looping", not state.looping), on=state.looping, disabled=still),
        _playback_menu(shell),
        *([number_input(shell, tr("Seconds", "时长", "長さ"), store.duration, store.doc.set_duration, width=80, disabled=still)]
          if hasattr(store.doc, "set_duration") else [])]
    clock = [ft.Container(padding=ft.Padding.symmetric(horizontal=Space.SM), content=ft.Row([store.clock], tight=True))]
    keys = [
        button(shell, AppIcon.ADD_KEY, hint(tr("Key the present value here", "在当前时间添加关键帧", "現在の値をキーにする"), "add_key"),
               store.add_key, disabled=still or track is None),
        button(shell, AppIcon.DELETE_KEY, hint(tr("Delete the key", "删除所选关键帧", "キーを削除"), "delete_key"),
               store.delete_key, disabled=still or state.key is None),
        button(shell, StateIcon.TIMELINE.pick(opened), tr("Show or hide the curve", "展开 / 收起曲线", "カーブの表示"), fold)]
    rule = ft.VerticalDivider(width=Space.LG)
    # The rest is a swipe away where it does not fit.
    groups = [*play, *choose, *keys, rule, *clock, *rest, *manage] if narrow else [
        *choose, *manage, rule, *play, *rest, *clock, ft.VerticalDivider(width=Space.LG), *keys]
    head = ft.Row(spacing=0, scroll=ft.ScrollMode.AUTO, height=52, controls=groups)
    parts: list[ft.Control] = [head]
    if opened:
        label = state.track or tr("No track", "未选择轨道", "トラックなし")
        parts.append(ft.Row(spacing=Space.SM, height=44, controls=[
            ft.Container(expand=True, padding=ft.Padding.only(left=Space.SM), content=ft.Text(
                label, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label))), *_key_tools(shell)]))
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
    workbench = use_workbench()
    run = shell.page.run_task
    if state.phase == EMPTY:
        return message(
            shell, AppIcon.EDIT, tr("Nothing to edit", "尚未打开要编辑的模型", "編集するモデルがありません"),
            tr("Open a model, a saved project or a package. The editor works on a copy: your files are never changed.",
               "打开模型、已保存的工程或资源包。编辑始终在副本上进行，不会改动原文件。",
               "モデル・保存済みプロジェクト・パッケージを開いてください。編集はコピーに対して行われます。"),
            actions=[ft.OutlinedButton(tr("Recover…", "恢复工程…", "復元…"), icon=AppIcon.HISTORY, on_click=lambda _e: run(editing.recover)),
                     ft.OutlinedButton(tr("Open folder", "打开文件夹", "フォルダーを開く"), icon=AppIcon.FOLDER,
                                       on_click=lambda _e: run(editing.pick_folder)),
                     ft.FilledButton(tr("Open file", "打开文件", "ファイルを開く"), icon=AppIcon.OPEN_FILE,
                                     on_click=lambda _e: run(editing.pick))])
    if state.phase == FAILED:
        actions: list[ft.Control] = [ft.OutlinedButton(tr("Open another", "打开其他模型", "別のモデルを開く"), icon=AppIcon.OPEN_FILE,
                                                       on_click=lambda _e: run(editing.pick))]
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
        Pair(_stage(shell), beside), ft.Container(visible=state.task == MOTION, content=_timeline(shell))])
    return ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                     controls=[_bar(shell), workbench(work, side)])
