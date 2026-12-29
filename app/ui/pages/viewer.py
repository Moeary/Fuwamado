"""The preview: a stage with the model, a control bar and a side panel."""
from __future__ import annotations

import io
import os
from functools import cache

import flet as ft
from PIL import Image

from ... import edition
from ...config import app_config
from ...core.library_schema import MANAGED
from ...core.models import IMAGE, LIVE2D, SPINE
from ...i18n import tr
from ...presentation import motions
from ...presentation.viewport import STEP
from .. import routes
from ..components import cast_dialog, command_palette
from ..components.audio import audio_button
from ..components.batch_dialog import show_batch
from ..components.desktop_dialog import show_desktop
from ..components.event_log import show_history
from ..components.export_dialog import show_viewer_export
from ..components.filmstrip import Filmstrip
from ..components.form import hint, note, reveal_look, text_input
from ..components.guides import GuidesLayer, guide_button, show_guides
from ..components.layer_dialog import show_layers
from ..components.live_colors import show_colors
from ..components.mixer import show_mixer
from ..components.page_frame import message
from ..components.reaction_dialog import show_clicks
from ..components.scene_dialog import SceneryLayer, scene_item
from ..components.stage import backdrop, backdrop_menu, player_layer, stage_gestures
from ..components.stage_bar import return_button, stage_bar, stage_mark
from ..components.transport import speed_menu
from ..components.workbench import use_workbench
from ..icons import AppIcon, StateIcon
from ..services import pictures
from ..stores.app_state import use_shell
from ..stores.viewer import EMPTY, FAILED, LOADING, READY
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

TIMELINE_HEIGHT = 24


# ── the stage ────────────────────────────────────────────────────────────────


def _stage(shell) -> ft.Control:
    store = shell.viewer
    state = store.state

    layers: list[ft.Control] = []
    if store.player is not None and state.phase != FAILED:
        layers.extend([SceneryLayer(store, False), player_layer(store), SceneryLayer(store, True), GuidesLayer(store, False)])
    if state.phase == LOADING:
        layers.append(ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=ft.ProgressRing()))
    return ft.Container(
        expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, state.backdrop),
        content=ft.GestureDetector(
            expand=True,
            drag_interval=16,
            hover_interval=33,
            on_size_change=lambda e: store.stage_resized(e.width, e.height),
            **stage_gestures(store),
            on_double_tap=lambda _e: store.fit(),
            on_hover=(lambda e: store.look_at(e.local_position.x, e.local_position.y))
            if state.kind == LIVE2D and "follow_pointer" in state.effects else None,
            content=ft.Stack(expand=True, alignment=ft.Alignment.CENTER, controls=layers),
        ),
    )


@cache
def _picture_data(path: str, _stamp: int) -> tuple[bytes | str, str]:
    """What the client can show, and "size · format". It never reads PSD, and TGA and BMP only on some systems."""
    with Image.open(path) as image:
        details = f"{image.width} × {image.height} · {image.format}"
        if image.format not in ("TGA", "BMP", "PSD"):
            return pictures.source(path), details
        data = io.BytesIO()
        image.convert("RGBA").save(data, "PNG")
        return data.getvalue(), details


def _picture(path: str) -> tuple[bytes | str, str]:
    try:
        return _picture_data(path, os.stat(path).st_mtime_ns)
    except (OSError, ValueError) as exc:
        return path, str(exc)


def _picture_stage(shell) -> ft.Control:
    """A still picture: scroll to zoom, drag to move."""
    state = shell.viewer.state
    data, _details = _picture(state.path)
    return ft.Container(
        expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, state.backdrop),
        content=ft.InteractiveViewer(key=state.path, expand=True, min_scale=0.2, max_scale=20, content=ft.Image(
            src=data, fit=ft.BoxFit.CONTAIN, expand=True,
            error_content=message(shell, AppIcon.NO_PICTURE, tr("Could not read the picture", "无法读取图片", "画像を読み取れません")))))


def _button(shell, icon, tip: str, action, *, on: bool = False, disabled: bool = False) -> ft.Control:
    return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action(),
                         icon_color=palette_for(shell.page).primary if on and not disabled else None)


def _filmstrip_button(shell) -> ft.Control:
    on = app_config.get("filmstrip")
    return _button(shell, StateIcon.FILMSTRIP.pick(on), hint(tr("Other models", "其他模型（缩略图）", "ほかのモデル"), "next_model"),
                   shell.viewing.toggle_filmstrip, on=on)


def _steps(shell) -> tuple[ft.Control, ft.Control]:
    run, off = shell.page.run_task, len(shell.viewing.neighbours()) < 2
    return (_button(shell, AppIcon.PREVIOUS, hint(tr("Previous", "上一个", "前へ"), "previous_model"), lambda: run(shell.viewing.step, -1), disabled=off),
            _button(shell, AppIcon.NEXT, hint(tr("Next", "下一个", "次へ"), "next_model"), lambda: run(shell.viewing.step, 1), disabled=off))


def _reveal_item(shell) -> list[ft.PopupMenuItem]:
    state = shell.viewer.state
    if state.edited:
        return []  # a temporary copy
    look = reveal_look(tr("Show in the file manager", "在文件管理器中显示", "ファイルマネージャーで表示"))
    return [ft.PopupMenuItem(content=look["tooltip"], icon=look["icon"], on_click=lambda _e: shell.page.run_task(shell.reveal, state.path))]


def _picture_controls(shell) -> ft.Control:
    state = shell.viewer.state
    before, after = _steps(shell)
    return ft.Container(
        bgcolor=palette_for(shell.page).surface, padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM),
        content=ft.Row(height=Size.ROW_DESKTOP, alignment=ft.MainAxisAlignment.CENTER, controls=[
            before, note(shell, _picture(state.path)[1]), after, backdrop_menu(shell, state), _filmstrip_button(shell),
            ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("More", "更多", "その他"), items=_reveal_item(shell))]))


def _more(shell, off: bool, *, brief=False, minimal=False) -> ft.Control:
    """What is needed less often than the buttons."""
    store, run = shell.viewer, shell.page.run_task
    state = store.state

    def item(text: str, icon, action, *, checked: bool | None = None) -> ft.PopupMenuItem:
        return ft.PopupMenuItem(content=text, icon=icon, checked=checked, on_click=lambda _e: action())

    items = [
        item(tr("Start again", "重新播放", "最初から"), AppIcon.REPLAY, store.restart),
        ft.PopupMenuItem(icon=AppIcon.PICK, disabled=not state.actions, on_click=lambda _e: show_clicks(shell),
                         content=tr("Click reactions…", "点击互动规则…", "クリック反応…")),
        item(hint(tr("Event history…", "事件记录…", "イベント履歴…"), "event_list"), AppIcon.EVENT, lambda: show_history(shell)),
        ft.PopupMenuItem(content=cast_dialog.title() + "…", icon=AppIcon.CAST,
                         disabled=state.exporting is not None, on_click=lambda _e: cast_dialog.show_cast(shell)),
        ft.PopupMenuItem(content=tr("Motion sequence…", "动作串联…", "モーションシーケンス…"), icon=AppIcon.MONTAGE,
                         disabled=state.exporting is not None or not state.actions, on_click=lambda _e: show_batch(shell, editor=False, sequence=True)),
        ft.PopupMenuItem(content=tr("Batch export…", "批量导出动作…", "一括書き出し…"), icon=AppIcon.PLAYLIST,
                         disabled=state.exporting is not None or not state.actions, on_click=lambda _e: show_batch(shell, editor=False)),
        item(tr("Mirror", "左右翻转", "左右反転"), None, store.toggle_mirror, checked=state.mirrored),
        item(hint(tr("Zoom in", "放大", "拡大"), "zoom_in"), AppIcon.ZOOM_IN, lambda: store.zoom(STEP)),
        item(hint(tr("Zoom out", "缩小", "縮小"), "zoom_out"), AppIcon.ZOOM_OUT, lambda: store.zoom(1 / STEP)),
        ft.PopupMenuItem()]
    if reset := store.dynamics_reset():
        items.insert(1, item(tr("Reset physics and breath", "重置物理与呼吸", "物理と呼吸をリセット"), AppIcon.REPLAY, reset))
    if store.seekable:
        items[1:1] = [
            item(hint(tr("Go to time…", "定位到指定时间…", "指定した時刻に移動…"), "jump_time"),
                 AppIcon.TIME, lambda: run(shell.viewing.jump_time)),
            item(hint(tr("Previous frame", "上一帧", "前のフレーム"), "previous_frame"), AppIcon.PREVIOUS, lambda: store.step_frame(-1)),
            item(hint(tr("Next frame", "下一帧", "次のフレーム"), "next_frame"), AppIcon.NEXT, lambda: store.step_frame(1))]
    if brief:
        items.append(scene_item(shell, state))
        items[1:1] = [item(hint(tr("Fit", "复位", "全体表示"), "zoom_fit"), AppIcon.FIT, store.fit)]
        items.append(item(tr("Other models", "其他模型（缩略图）", "ほかのモデル"), StateIcon.FILMSTRIP.pick(False),
                          shell.viewing.toggle_filmstrip,
                          checked=app_config.get("filmstrip")))
    if store.cameras:
        items.insert(1, item(hint(tr("Follow camera", "跟随镜头", "カメラに追従"), "camera"), None,
                             lambda: store.set_camera(not state.camera_active), checked=state.camera_active))
    if shell.desktop.offered():
        put = shell.place_model if shell.state.placing else shell.desktop.put
        items.append(ft.PopupMenuItem())
        items.append(item(tr("Play on wallpaper", "在壁纸层播放", "壁紙で再生"), AppIcon.BACKDROP, lambda: run(put, "wallpaper")))
        items.append(item(tr("Open floating window", "放到桌面（置顶）", "最前面に表示"), AppIcon.DESKTOP, lambda: run(put, "floating")))
        items.append(item(tr("Open unpinned window", "放到桌面（不置顶）", "通常のウィンドウで表示"), AppIcon.DESKTOP, lambda: run(put, "desktop")))
        if count := len(shell.desktop.state.pets):
            items.append(item(tr(f"Models on the desktop ({count})…", f"桌面上的模型（{count}）…", f"デスクトップのモデル（{count}）…"), None, lambda: show_desktop(shell)))
    if state.kind == SPINE:
        items.insert(2, ft.PopupMenuItem(icon=AppIcon.MIXER, disabled=state.action is None, on_click=lambda _e: show_mixer(shell, editor=False),
                         content=tr("Spine motion mixer…", "Spine 动作混合…", "Spine モーション合成…")))
    if state.kind == LIVE2D:
        items.insert(2, item(tr("Live2D colors…", "Live2D 调色…", "Live2D の配色…"), AppIcon.PAINT, lambda: show_colors(shell)))
    if state.kind == SPINE and not state.edited:
        items.append(item(tr("Convert to another Spine version…", "转换为其他 Spine 版本…", "別の Spine バージョンに変換…"), AppIcon.CONVERT,
                          lambda: run(shell.viewing.convert)))
    if minimal:
        items[:0] = [
            item(tr("Save picture", "保存截图", "画像を保存"), AppIcon.CAPTURE, lambda: run(shell.save_picture)),
            ft.PopupMenuItem(icon=AppIcon.EXPORT, content=tr("Export animation", "导出动画", "アニメーションを書き出す"),
                             disabled=state.exporting is not None, on_click=lambda _e: show_viewer_export(shell)),
            item(hint(tr("Compare and guides", "参考图与辅助线", "比較とガイド"), "guides"),
                 AppIcon.GUIDES, lambda: show_guides(shell, store, editor=False)),
            *(ft.PopupMenuItem(icon=c.icon, content=c.tooltip, on_click=c.on_click) for c in audio_button(shell, store, disabled=off)),
            ft.PopupMenuItem()]
    if shell.state.layout.tight_header:
        items[:0] = [item(command_palette.title(), AppIcon.SEARCH, lambda: command_palette.show(shell)),
                     item(tr("Only the model", "只看模型", "モデルだけを表示"), AppIcon.IMMERSIVE,
                          lambda: shell.viewing.set_immersive(True))]
    return ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("More", "更多", "その他"), disabled=off, items=[*items, *_reveal_item(shell)])


def _modes(store, *, disabled: bool) -> ft.Control:
    state = store.state
    modes = {"repeat": tr("Repeat motion", "单动作循环", "繰り返し"),
             "once": tr("Play once", "播放一次", "一度だけ再生"),
             "sequence": tr("Play in order", "顺序循环", "順番に再生"),
             "shuffle": tr("Shuffle", "随机播放", "シャッフル")}
    icons = {"repeat": StateIcon.LOOP.pick(True), "once": AppIcon.REPLAY,
             "sequence": AppIcon.PLAYLIST, "shuffle": AppIcon.SHUFFLE}
    items = [ft.PopupMenuItem(content=text, checked=state.play_mode == key, icon=icons[key],
                              on_click=lambda _e, mode=key: store.set_play_mode(mode)) for key, text in modes.items()]
    items.extend([
        ft.PopupMenuItem(),
        ft.PopupMenuItem(content=hint(tr("Previous motion", "上一个动作", "前のモーション"), "previous_action"),
                         icon=AppIcon.PREVIOUS, on_click=lambda _e: store.advance_action(-1)),
        ft.PopupMenuItem(content=hint(tr("Next motion", "下一个动作", "次のモーション"), "next_action"),
                         icon=AppIcon.NEXT, on_click=lambda _e: store.advance_action(1))])
    if state.playlist:
        items.append(ft.PopupMenuItem(content=tr("Clear playlist", "清空播放列表", "再生リストをクリア"),
                                      on_click=lambda _e: setattr(state, "playlist", ())))
    return ft.PopupMenuButton(icon=icons[state.play_mode], items=items, disabled=disabled or not state.actions,
                              tooltip=tr("Playback mode", "播放模式", "再生モード") + " · " + modes[state.play_mode])


def _controls(shell, space) -> ft.Control:
    store = shell.viewer
    state = store.state
    off = state.phase != READY
    speed = speed_menu(store, disabled=off, brief=space.tight)
    playing = not state.paused and not off
    buttons: list[ft.Control] = [
        _button(shell, StateIcon.PLAY_PAUSE.pick(playing), hint(tr("Play or pause", "播放 / 暂停", "再生 / 一時停止"), "play"), store.toggle_play, disabled=off),
        speed, _modes(store, disabled=off)]
    if not space.minimal:
        buttons.extend(audio_button(shell, store, disabled=off))
    if not space.narrow:
        buttons.extend([
            ft.VerticalDivider(width=Space.LG),
            _button(shell, AppIcon.FIT, hint(tr("Fit (double-click)", "适应窗口（双击画面）", "全体表示（ダブルクリック）"), "zoom_fit"), store.fit, disabled=off),
            ft.Text(f"{state.zoom}%", width=Size.TOUCH_TARGET, style=text_style(TYPE.meta))])
    if not space.minimal:
        buttons.append(guide_button(shell, store, editor=False, disabled=off))
    buttons.append(backdrop_menu(shell, state))
    if not space.narrow:
        buttons.append(ft.VerticalDivider(width=Space.LG))
    if not space.minimal:
        buttons.extend([
            _button(shell, AppIcon.CAPTURE, tr("Save picture", "保存截图", "画像を保存"), lambda: shell.page.run_task(shell.save_picture), disabled=off),
            _button(shell, AppIcon.EXPORT, tr("Export animation", "导出动画", "アニメーションを書き出す"), lambda: show_viewer_export(shell),
                    disabled=off or state.exporting is not None)])
    if not space.narrow:
        buttons.extend([ft.VerticalDivider(width=Space.LG), _filmstrip_button(shell)])
    buttons.append(_more(shell, off, brief=space.narrow, minimal=space.minimal))
    if state.exporting is not None:
        # The cancel action must stay visible without swiping during a long export.
        buttons[:0] = [ft.ProgressRing(value=state.exporting, width=Size.ICON, height=Size.ICON),
                       ft.Text(f"{state.exporting:.0%}", width=Size.TOUCH_TARGET, text_align=ft.TextAlign.RIGHT, style=text_style(TYPE.meta)),
                       _button(shell, AppIcon.REMOVE, tr("Cancel the export", "取消导出", "書き出しを中止"), store.cancel_export)]
    # Its height is taken from the start: the picture is rendered in the size the stage has before it plays.
    parts: list[ft.Control] = [
        ft.Row(height=TIMELINE_HEIGHT, controls=[store.panels.timeline] if store.panels is not None else []),
        ft.Row(height=Size.ROW_DESKTOP, spacing=0, scroll=ft.ScrollMode.AUTO, alignment=ft.MainAxisAlignment.CENTER, controls=buttons)]
    return ft.Container(bgcolor=palette_for(shell.page).surface, padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM),
                        content=ft.Column(tight=True, spacing=Space.XS, controls=parts))


# ── the side panel ───────────────────────────────────────────────────────────


def _motion_search_label() -> str:
    return tr("Search motions", "搜索动作", "動作を検索")


def _action_list(shell, *, compact: bool, filtering: bool) -> ft.Control:
    store = shell.viewer
    state = store.state
    palette = palette_for(shell.page)
    if not state.actions:
        return message(shell, AppIcon.INFO, tr("No motions", "没有动作", "モーションがありません"))

    sounds = getattr(store.player, "sounds", {})

    def row(action, title) -> ft.Control:
        on = action.index == state.action
        length = f"{action.duration:.1f} s" if action.duration else ""
        rank = order.get(action.index)
        queue = ft.IconButton(icon=AppIcon.ADD_TO_LIST, icon_size=Size.ICON_SM, visual_density=ft.VisualDensity.COMPACT,
                              tooltip=tr("Add to playlist", "添加到播放列表", "再生リストに追加"),
                              on_click=lambda _e: store.toggle_in_list(action.index)) if rank is None else ft.TextButton(
                                  str(rank), width=Size.TOUCH_TARGET, tooltip=tr("Remove from playlist", "从播放列表中移除", "再生リストから削除"),
                                  on_click=lambda _e: store.toggle_in_list(action.index))
        return ft.Container(
            key=f"action:{action.index}", height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, ink=True,
            padding=ft.Padding.symmetric(horizontal=Space.MD), bgcolor=palette.primary_container if on else None,
            on_click=lambda _e: store.play_action(action.index), tooltip=f"#{action.index}  ·  {title.detail}",
            content=ft.Row(controls=[
                ft.Text(title.text, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        style=text_style(TYPE.body, color=palette.on_primary_container if on else palette.on_surface)),
                *([ft.Icon(AppIcon.VOICE, size=Size.ICON_SM, tooltip=tr("Voice", "含配音", "音声あり"))]
                  if action.motion in sounds or shell.audio.external(store, action.motion) else []),
                ft.Text(length, style=text_style(TYPE.meta, color=palette.on_surface_variant)), queue,
            ]))

    def search(value: str) -> None:
        state.action_search = value

    query = state.action_search
    order = {index: n for n, index in enumerate(state.playlist, 1)}
    matches = [(a, t) for a, t in zip(state.actions, state.titles, strict=True) if not query or motions.matches(a, t, query)]
    rows = [row(a, t) for a, t in matches]
    field = text_input(shell, _motion_search_label(), query, on_change=search,
                       prefix_icon=AppIcon.SEARCH, key="motion-search", expand=True,
                       tooltip=tr("Name or #index, starting at 0", "名称或 #编号，从 0 开始", "名前または #番号（0 から）"))
    tools = [field, note(shell, f"{len(rows)} / {len(state.actions)}")]
    def clear():
        state.searching_actions = False
        search("")

    if query or filtering:
        tools.append(_button(shell, AppIcon.REMOVE, tr("Clear search", "清空搜索", "検索をクリア"), clear))

    def play_list(_event):
        store.set_play_mode("sequence")
        store.play_action(state.playlist[0])

    def use_results(_event):
        state.playlist = tuple(a.index for a, _ in matches)

    count = len(state.playlist)
    queue = []
    if query or count:
        queue = [ft.Row(spacing=0, controls=[
            ft.TextButton(tr(f"Play list ({count})", f"播放列表 ({count})", f"リスト再生 ({count})"),
                          icon=AppIcon.PLAYLIST, on_click=play_list, disabled=not count),
            ft.Container(expand=True),
            _button(shell, AppIcon.ADD_TO_LIST, tr("Use search results as playlist", "用搜索结果替换列表", "検索結果をリストに設定"),
                    lambda: use_results(None), disabled=not rows),
            _button(shell, AppIcon.REMOVE, tr("Clear playlist", "清空播放列表", "再生リストをクリア"),
                    lambda: setattr(state, "playlist", ()), disabled=not count)])]
    if not rows:
        rows = [note(shell, tr("No matching motions", "没有匹配的动作", "一致する動作がありません"))]
    if compact:
        # Even a full playlist must leave room to scroll to a motion on a short phone.
        rows = [*queue, *rows]
        queue = []
    results = ft.ListView(expand=True, spacing=Space.XXS, controls=rows)
    if compact and not filtering:
        return results
    field.autofocus = filtering and not query
    return ft.Column(expand=True, spacing=Space.SM, controls=[ft.Row(spacing=Space.SM, controls=tools), *queue, results])


def _effects(shell) -> ft.Control:
    store = shell.viewer
    names = {"react_to_clicks": tr("Answers clicks", "点击互动", "クリックに反応")}
    if store.state.kind == LIVE2D:
        names = {"follow_pointer": tr("Looks at the pointer", "视线跟随", "視線追従"), **names, "auto_blink": tr("Blinks", "眨眼", "まばたき"),
                 "auto_breath": tr("Breathes", "呼吸", "呼吸"), "physics": tr("Physics", "物理", "物理演算")}
    if not shell.state.layout.side_panel or shell.state.layout.short:
        return ft.PopupMenuButton(icon=StateIcon.EFFECTS.active, tooltip=tr("Effects", "动态效果", "エフェクト"), items=[
            ft.PopupMenuItem(content=label, checked=name in store.state.effects, on_click=lambda _e, n=name: store.toggle_effect(n))
            for name, label in names.items()])
    return ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
        ft.Chip(label=label, selected=name in store.state.effects, on_select=lambda _e, n=name: store.toggle_effect(n)) for name, label in names.items()])


def _schemes(shell) -> ft.Control:
    store, run = shell.viewer, shell.page.run_task
    state = store.state
    items = [ft.PopupMenuItem(content=s.name, on_click=lambda _e, s=s: store.apply_scheme(s)) for s in state.schemes]
    items += [ft.PopupMenuItem()] if items else []
    items.append(ft.PopupMenuItem(content=tr("Save the present look…", "保存当前方案…", "現在の設定を保存…"), icon=AppIcon.ADD,
                                  on_click=lambda _e: run(shell.viewing.save_scheme)))
    items += [ft.PopupMenuItem(content=tr(f"Delete “{s.name}”", f"删除「{s.name}」", f"「{s.name}」を削除"), icon=AppIcon.DELETE,
                               on_click=lambda _e, s=s: shell.try_now(tr("Cannot remove preset", "无法删除方案", "削除できません"),
                                                                     store.remove_scheme, s.name)) for s in state.schemes]
    count = f" ({len(state.schemes)})" if state.schemes else ""
    return ft.PopupMenuButton(items=items, tooltip=tr("Saved looks", "已保存的方案", "保存済みのプリセット"), content=ft.Container(
        padding=Space.SM, content=ft.Text(tr("Saved looks", "方案", "プリセット") + count, style=text_style(TYPE.label, color=palette_for(shell.page).primary))))


def _look(shell) -> ft.Control:
    store = shell.viewer
    panels, state = store.panels, store.state
    live2d = state.kind == LIVE2D
    parts: list[ft.Control] = []
    short = not shell.state.layout.side_panel or shell.state.layout.short
    layer_title = tr("Layer expressions", "组合表情", "表情の合成") if live2d else tr("Combine skins", "组合皮肤", "スキンの合成")
    layers = []
    if len(state.skins) > 1:
        layers.append(_button(shell, AppIcon.LAYERS, " + ".join(state.layers) or layer_title,
                              lambda: show_layers(shell), on=bool(state.layers)))
    if short:
        parts.append(ft.Row(spacing=Space.XS, controls=[
            *([panels.look] if state.skins else []), *layers, _effects(shell), *([_schemes(shell)] if live2d or layers else [])]))
    else:
        if state.skins:
            parts += [ft.Text(tr("Expression", "表情", "表情") if live2d else tr("Skin", "皮肤", "スキン"), style=text_style(TYPE.label)),
                      ft.Row(controls=[panels.look, *layers])]
        if state.layers:
            parts.append(note(shell, " + ".join(state.layers), lines=2))
        parts.append(ft.Row(controls=[_effects(shell), _schemes(shell)]) if not live2d and layers else _effects(shell))
    if panels.parameters is not None:
        count = f" ({state.held})" if state.held else ""
        label = tr("Parameters", "参数", "パラメータ") + count
        filters = [
            _button(shell, StateIcon.ISOLATE.pick(state.only_held), tr("Pinned only", "仅显示固定参数", "固定した値のみ") + count,
                    store.filter_held, on=state.only_held, disabled=not state.held),
            _button(shell, AppIcon.REPLAY, tr("Follow motion for all parameters", "全部恢复为跟随动作", "すべてモーションに戻す"),
                    store.release_parameters, disabled=not state.held)]
        search = text_input(shell, tr("Search parameters", "搜索参数", "パラメータを検索"), state.parameter_search,
                            on_change=store.search_parameters, expand=short, prefix_icon=AppIcon.SEARCH, key="parameters")
        if short:
            parts.append(ft.Row(spacing=Space.XS, controls=[search, *filters]))
        else:
            parts += [ft.Divider(height=1), ft.Row(spacing=0, controls=[
                ft.Text(label, expand=True, style=text_style(TYPE.label), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                _schemes(shell), *filters]), search,
                note(shell, tr("Click a name to pin or release a value.", "点击参数名可精确赋值或取消固定。", "名前を押すと値を固定・解除できます。"))]
        parts.append(ft.Row(expand=True, controls=[panels.parameters]))
    return ft.Column(expand=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=parts)


def _contents(shell) -> ft.Control:
    """The other models and pictures of the opened folder, package or archive."""
    store, run = shell.viewer, shell.page.run_task
    state = store.state
    palette = palette_for(shell.page)

    def row(item) -> ft.Control:
        on = str(item.path) == state.path
        return ft.Container(
            key=f"item:{item.path}", height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, ink=True, tooltip=item.name,
            padding=ft.Padding.symmetric(horizontal=Space.MD), bgcolor=palette.primary_container if on else None,
            on_click=lambda _e: run(store.show, item),
            content=ft.Row(controls=[
                ft.Icon(AppIcon.PICTURE if item.kind == IMAGE else AppIcon.MODEL, size=Size.ICON_SM),
                ft.Text(item.name, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(
                    TYPE.body, color=palette.on_primary_container if on else palette.on_surface))]))

    parts: list[ft.Control] = [ft.ListView(expand=True, spacing=Space.XXS, controls=[row(i) for i in state.items])]
    if state.temporary:
        parts.insert(0, ft.OutlinedButton(tr("Save the contents…", "保存全部内容…", "内容を保存…"), icon=AppIcon.SAVE,
                                          on_click=lambda _e: run(shell.save_source)))
    return ft.Column(expand=True, spacing=Space.SM, controls=parts)


def _inspector(shell) -> ft.Control:
    store = shell.viewer
    state = store.state
    palette = palette_for(shell.page)
    body: ft.Control = ft.Container()
    model = state.kind != IMAGE
    several = len(state.items) > 1 or state.temporary
    tab = "contents" if not model or (state.tab == "contents" and several) else \
        "actions" if state.tab == "contents" else state.tab
    view = shell.state.layout
    compact = view.compact or view.short
    can_search = compact and tab == "actions" and state.phase == READY and bool(state.actions) and store.panels is not None
    filtering = can_search and bool(state.searching_actions or state.action_search)
    if tab == "contents":
        body = _contents(shell)
    elif store.panels is not None and state.phase == READY:
        body = {"actions": lambda: _action_list(shell, compact=compact, filtering=filtering), "look": lambda: _look(shell),
                "structure": lambda: store.panels.structure}[tab]()

    def choose(event: ft.Event) -> None:
        state.tab = next(iter(event.control.selected), "actions")

    tabs = [("actions", tr("Motions", "动作", "動作")), ("look", tr("Look", "外观", "外観")),
            ("structure", tr("Parts", "结构", "構造"))] if model else []
    if several or not model:
        tabs.append(("contents", tr("Files", "内容", "内容")))

    selector = ft.SegmentedButton(selected=[tab], show_selected_icon=False, on_change=choose, visible=len(tabs) > 1,
                                  style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=Space.XS)) if compact else None,
                                  segments=[ft.Segment(value=v, label=label) for v, label in tabs])
    header = selector
    if can_search:
        search = _button(shell, AppIcon.SEARCH, _motion_search_label(), lambda: setattr(state, "searching_actions", True))
        search.key = "find-motion"
        if len(tabs) <= 3:
            selector.expand = True
            selector.padding = 0
            choices = selector
        else:
            choices = ft.Row(expand=True, scroll=ft.ScrollMode.AUTO, controls=[selector])
        header = ft.Row(visible=not filtering, spacing=Space.XS, controls=[choices, search])
    elif compact and len(tabs) > 1:
        header = ft.Row(scroll=ft.ScrollMode.AUTO, controls=[selector])
    inset = ft.Padding.symmetric(horizontal=Space.SM) if compact else ft.Padding.only(
        left=Space.SM, right=Space.LG, top=Space.SM, bottom=Space.MD)
    return ft.Container(bgcolor=palette.surface, padding=inset,
                        content=ft.Column(expand=True, spacing=Space.XS if compact else Space.MD,
                                          controls=[header, ft.Container(expand=True, content=body)]))


def _bar(shell) -> ft.Control:
    state, run = shell.viewer.state, shell.page.run_task
    marks = [stage_mark(shell, tr("Edited", "编辑后", "編集後"), "info", tr("With the changes made in the editor", "包含编辑器中的修改", "エディターでの変更を含みます"))] \
        if state.edited else []
    detail = ft.Text("  ·  ".join(state.problems), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip="\n".join(state.problems),
                     style=text_style(TYPE.meta, color=palette_for(shell.page).warning.fg)) if state.problems else None
    files = [
        ft.PopupMenuItem(content=tr("File…", "文件…", "ファイル…"), icon=AppIcon.OPEN_FILE, on_click=lambda _e: run(shell.pick_model)),
        ft.PopupMenuItem(content=tr("Folder…", "文件夹…", "フォルダー…"), icon=AppIcon.FOLDER, on_click=lambda _e: run(shell.open_folder)),
    ]
    if not edition.remote() and shell.library.library and state.phase == READY and state.kind != IMAGE and not state.edited:
        entry = shell.library.entry(state.path)
        if not entry or entry.storage != MANAGED:
            files.append(ft.PopupMenuItem(key="copy-from-stage", icon=AppIcon.COPY_FILES,
                         content=tr("Copy current model to library", "复制当前模型入库", "このモデルをライブラリにコピー"),
                         on_click=lambda _e: run(shell.viewer.copy_to_library)))
    right = [ft.PopupMenuButton(icon=AppIcon.OPEN_FILE, tooltip=tr("Open", "打开", "開く"), items=files)]
    if not shell.state.layout.tight_header or state.kind == IMAGE:
        right.append(_button(shell, AppIcon.IMMERSIVE, hint(tr("Only the model", "只看模型", "モデルだけを表示"), "immersive"),
                             lambda: shell.viewing.set_immersive(True)))
    return stage_bar(shell, state, marks=marks, detail=detail, visible=not shell.state.immersive, right=right)


@ft.component
def ViewerPage():
    shell = use_shell()
    store = shell.viewer
    state, _ = ft.use_state(store.state)
    ft.use_state(shell.desktop.state)
    ft.use_state(shell.audio.state)
    workbench, space = use_workbench()
    run = shell.page.run_task
    visible = not shell.state.immersive and (shell.state.layout.side_panel or shell.state.panel_open)
    watching = visible and shell.state.destination == routes.VIEWER and state.tab == "look" and state.kind == LIVE2D and state.phase == READY

    def watch():
        if watching:
            task = run(store.follow_parameters)
            return lambda: task.cancel()
        return None

    ft.use_effect(watch, [watching, state.player])
    if state.phase == EMPTY:
        return message(
            shell, AppIcon.MODEL, tr("Nothing open", "尚未打开模型", "モデルが開かれていません"),
            tr("Pick a model in the library, or open a picture, LPK/WPK package, ZIP or model. For a model choose all of its files, or a ZIP of them.",
               "在资源库里选择模型，或打开图片、LPK/WPK 资源包、ZIP、模型。打开模型时请同时选中它的全部文件，或选择打包好的 ZIP。",
               "ライブラリから選ぶか、画像・LPK/WPK・ZIP・モデルを開いてください。モデルはすべてのファイルを選ぶか、ZIP にまとめてください。") if edition.remote() else
            tr("Pick a model in the library, or open a model, picture, LPK/WPK package, archive or folder.",
               "在资源库里选择模型，或打开模型、图片、LPK/WPK 资源包、压缩包、文件夹。",
               "ライブラリから選ぶか、モデル・画像・LPK/WPK・アーカイブ・フォルダーを開いてください。"),
            actions=[ft.OutlinedButton(tr("Library", "资源库", "ライブラリ"), icon=AppIcon.MODEL, on_click=lambda _e: shell.select(routes.LIBRARY)),
                     ft.OutlinedButton(tr("Open folder", "打开文件夹", "フォルダーを開く"), icon=AppIcon.FOLDER,
                                       on_click=lambda _e: run(shell.open_folder)), ft.FilledButton(tr("Open file", "打开文件", "ファイルを開く"), icon=AppIcon.OPEN_FILE,
                                     on_click=lambda _e: run(shell.pick_model))])
    if state.phase == FAILED:
        actions: list[ft.Control] = [ft.OutlinedButton(tr("Try again", "重试", "再試行"), icon=AppIcon.RESCAN,
                                                       on_click=lambda _e: run(store.reopen))]
        if shell.state.placing or shell.state.returning:
            actions.insert(0, return_button(shell))
        if state.needs_live2d and shell.state.runtimes is not None and shell.state.runtimes.live2d_offered:
            actions.append(ft.FilledButton(tr("Set up Live2D", "启用 Live2D", "Live2D を有効化"),
                                           on_click=lambda _e: run(shell.set_up_live2d)))
        return message(shell, AppIcon.ERROR, tr(f"Could not open {state.name}", f"无法打开 {state.name}",
                                                f"{state.name} を開けません"), state.error, actions=actions, danger=True)

    # Panels are hidden, not taken out: a player that moves to another place in the page starts again.
    panels = not shell.state.immersive
    still = state.kind == IMAGE and state.phase == READY
    leave = ft.Container(
        right=Space.MD, top=Space.MD, visible=not panels, opacity=0.6, bgcolor=palette_for(shell.page).container, border_radius=Radius.FULL,
        content=_button(shell, AppIcon.IMMERSIVE_END, tr("Show the panels again  Esc", "恢复面板  Esc", "パネルを表示  Esc"), lambda: shell.viewing.set_immersive(False)))
    stage = ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        ft.Stack(expand=True, controls=[
            ft.Container(left=0, top=0, right=0, bottom=0, content=_picture_stage(shell) if still else _stage(shell)), leave]),
        ft.Container(visible=panels, content=_picture_controls(shell) if still else _controls(shell, space)),
        ft.Container(visible=panels and app_config.get("filmstrip") and not shell.state.layout.short, content=Filmstrip())])
    return ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        _bar(shell), workbench(stage, _inspector(shell), panels)])
