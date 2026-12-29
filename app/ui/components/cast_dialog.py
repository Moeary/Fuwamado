"""Arrange and export independent Live2D and Spine actors on one timeline."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import flet as ft
import flet.canvas as cv

from ...core import cast_render
from ...core.animation_render import safe_name
from ...core.cast import MAX_LAYERS
from ...core.models import LIVE2D
from ...i18n import tr
from ..icons import AppIcon, StateIcon
from ..services import pickers
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .arrange_parts import empty, grid, heading, pane, play_style, playhead, position, ruler, seconds, transport
from .export_dialog import show_composition
from .form import choice, note, number_input
from .stage import backdrop


def title():
    return tr("Multi-model stage", "多角色舞台", "複数モデルのステージ")


def _icon(icon, label, click, *, key=None, disabled=False, on=False, size=None, style=None):
    return ft.IconButton(icon=ft.Icon(icon, size=size, semantics_label=label), key=key, tooltip=label, disabled=disabled,
                         selected=on, style=style, on_click=lambda _e: click())


@ft.component
def Canvas(trial, cast, index, t, width, limit, playing, move):
    shell = use_shell()
    palette = palette_for(shell.page)
    image, show = ft.use_state(None)
    error, report = ft.use_state("")
    stamp = ft.use_ref()
    request = (cast, t, playing)
    stamp.current = request
    size = trial.size(cast)
    ratio = size[0] / size[1]
    w = min(width, limit * ratio)
    h = w / ratio

    def cancelled():
        return stamp.current != request or not trial.valid()

    async def render():
        await asyncio.sleep(.008)
        async with trial.lock:
            if cancelled():
                return
            try:
                frame = await trial.audition(cast, t, playing, cancelled)
                if not cancelled():
                    show((request, frame))
                    report("")
            except InterruptedError:
                return
            except REFUSED as exc:
                if not cancelled():
                    report(str(exc))

    def detach():
        stamp.current = None
        shell.page.run_task(trial.release)

    ft.use_effect(lambda: detach, [trial])
    ft.use_effect(render, [request])

    def pan(event):
        if event.local_delta:
            move(event.local_delta.x / w, event.local_delta.y / h)

    layer = cast.layers[index] if move else None
    ready = image is not None and image[0] == request
    prefix = "cast" if move else "sequence"
    art = ft.Image(src=image[1], key=prefix + ("-movie" if image[0][2] else "-picture"),
                   width=w, height=h, fit=ft.BoxFit.FILL, gapless_playback=True) if image and image[1] else None
    layers = [ft.Container(width=w, height=h, content=art, **backdrop(shell, trial.store.state.backdrop))]
    if not ready and not error:
        layers.append(ft.ProgressRing(width=16, height=16, right=8, top=8, stroke_width=2))
    if error or ready and not art:
        layers.append(ft.Container(width=w, alignment=ft.Alignment.CENTER, bgcolor=palette.raised, content=ft.Text(
            error or tr("Hidden layers", "图层已隐藏", "すべて非表示"), max_lines=3, color=palette.danger.fg, tooltip=error)))
    if layer and not playing and layer.visible and layer.delay <= t <= layer.end:
        key = layer.at(t)
        if abs(key.x) < .48 and abs(key.y) < .48:
            layers.append(ft.Container(width=11, height=11, left=(.5 + key.x) * w - 5.5, top=(.5 + key.y) * h - 5.5,
                border_radius=6, border=ft.Border.all(1, palette.on_primary), ignore_interactions=True,
                content=ft.Container(border_radius=5, border=ft.Border.all(2, palette.primary))))
    layers.append(ft.Container(width=w, height=h, ignore_interactions=True, border=ft.Border.all(1, palette.outline_variant)))
    canvas = ft.Stack(controls=layers, width=w, height=h, clip_behavior=ft.ClipBehavior.HARD_EDGE)
    if move:
        canvas = ft.GestureDetector(key="cast-drag", drag_interval=16, on_pan_start=lambda _e: setattr(trial.draft, "group", ""),
                                    on_pan_update=pan, content=canvas)
    return ft.Container(width=width, height=limit, alignment=ft.Alignment.CENTER, content=canvas)


def _track(shell, draft, i, width, change, head=0.):
    """A lane with its caption above, or at the left where ``head`` pixels are kept for it."""
    palette = palette_for(shell.page)
    layer, total = draft.cast.layers[i], draft.cast.duration
    focus = i == draft.index
    lane = width - head
    tall = Size.TRACK if head else Space.XL
    top, bottom = Space.XS, tall - Space.XS
    keys = bottom - 7 if head else tall / 2
    x = position(total, lane)
    if not layer.visible:
        fill, ink = ft.Colors.with_opacity(.16, palette.on_surface_variant), palette.on_surface_variant
    elif focus:
        fill, ink = palette.primary, palette.on_primary
    else:
        fill, ink = palette.primary_container, palette.on_primary_container
    paint = ft.Paint(color=ink)
    thin = ft.Paint(color=ft.Colors.with_opacity(.5, ink), stroke_width=1)
    start, still, end = x(layer.delay), x(layer.end - layer.hold), x(layer.end)
    shapes = [grid(shell, total, lane, tall),
              cv.Rect(start, top, max(2., end - start), bottom - top, border_radius=Space.XS, paint=ft.Paint(color=fill))]
    for play in range(1, layer.plays):
        at = x(layer.delay + play * layer.take.duration)
        shapes.append(cv.Line(at, top, at, bottom, paint=thin))
    if layer.hold:  # the frozen tail
        shapes += [cv.Line(still, top, still, bottom, paint=thin), cv.Line(still, tall / 2, end, tall / 2, paint=thin)]
    if layer.intro:
        shapes.append(cv.Line(start, bottom, x(layer.delay + layer.intro), top, paint=thin))
    if layer.outro:
        shapes.append(cv.Line(x(layer.end - layer.outro), top, end, bottom, paint=thin))
    for m in layer.marks:
        at = x(layer.delay + layer.duration * m.time)
        shapes.append(cv.Path([cv.Path.MoveTo(at - 4, keys), cv.Path.LineTo(at, keys - 4),
                              cv.Path.LineTo(at + 4, keys), cv.Path.LineTo(at, keys + 4), cv.Path.Close()], paint=paint))
    shapes.append(playhead(shell, x(draft.time), tall))

    def seek(e):
        t = seconds(e.local_position.x, total, lane)
        if i != draft.index:
            draft.select(i)
        nearest = min(draft.times, key=lambda n: abs(n - t))
        change(draft.seek, nearest if abs(x(nearest) - x(t)) <= 4 else t)

    def toggle():
        layers = tuple(replace(item, visible=not item.visible) if n == i else item for n, item in enumerate(draft.cast.layers))
        draft.apply(replace(draft.cast, layers=layers), draft.index, draft.time)

    caption = layer.take.clip.label if layer.take.clip.key else tr("Setup pose", "初始姿态", "セットアップポーズ")
    label = f"{i + 1}  {layer.source.name}   ·   {caption}"
    parts = [cv.Canvas(shapes, width=lane, height=tall)]
    if head and still - start >= 36:
        parts.append(ft.Container(left=start + Space.SM, top=top + 1, width=still - start - 2 * Space.SM, content=ft.Text(
            caption, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.meta, color=ink))))
    strip = ft.GestureDetector(key=f"cast-track-{i}", on_tap_up=seek, on_pan_update=seek, drag_interval=40,
                               content=ft.Container(width=lane, height=tall, bgcolor=palette.surface,
                                                    content=ft.Stack(width=lane, height=tall, controls=parts)))
    color = palette.on_primary_container if focus and head else palette.primary if focus else palette.on_surface_variant
    if head:
        return ft.Row(spacing=0, controls=[
            ft.Container(width=head, height=tall, bgcolor=palette.primary_container if focus else None, tooltip=label,
                         border_radius=ft.BorderRadius.only(top_left=Radius.BADGE, bottom_left=Radius.BADGE),
                         on_click=lambda _e: change(draft.select, i), content=ft.Row(spacing=0, controls=[
                             _icon(StateIcon.VISIBLE.pick(layer.visible), tr(f"Toggle track {i + 1}", f"切换轨道 {i + 1} 的可见性",
                                   f"トラック {i + 1} の表示"), lambda: change(toggle), key=f"cast-track-visible-{i}", size=Size.ICON_SM),
                             ft.Text(f"{i + 1}  {layer.source.name}", expand=True, max_lines=1,
                                     overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label, color=color))])),
            strip])
    return ft.Container(border_radius=Radius.CONTROL, bgcolor=palette.lowest if focus else None, content=ft.Column(
        tight=True, spacing=0, controls=[
            ft.Container(width=width, on_click=lambda _e: change(draft.select, i), padding=ft.Padding.symmetric(horizontal=6),
                content=ft.Text(label, tooltip=label, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                                style=text_style(TYPE.label, color=color))),
            strip]))


def _checks(items):
    return ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
        ft.Container(width=width, content=ft.Checkbox(label=text, key=key, value=value,
                     on_change=lambda e, f=change: f(bool(e.control.value)))) for key, text, width, value, change in items])


def _numeric(shell, label, value, update, *, width=110, integer=False):
    return number_input(shell, label, value, (lambda v: update(round(v))) if integer else update, width=width, digits=5)


def _time_fields(shell, draft, change, width):
    layer, take = draft.layer, draft.layer.take
    start = tr("Source in (s)", "动作起点 (秒)", "開始 (秒)")
    stop = tr("Source out (s)", "动作终点 (秒)", "終了 (秒)")
    timing = [("delay", tr("Entry (s)", "出场 (秒)", "登場 (秒)"), layer.delay),
              ("plays", tr("Plays", "次数", "回数"), layer.plays),
              ("speed", tr("Speed", "倍速", "速度"), take.speed),
              ("hold", tr("End hold (s)", "定格 (秒)", "停止 (秒)"), layer.hold)]
    source = [("start", start, take.start), ("end", stop, take.end)]
    fades = [("intro", tr("Fade in (s)", "淡入 (秒)", "フェードイン"), layer.intro),
             ("outro", tr("Fade out (s)", "淡出 (秒)", "フェードアウト"), layer.outro)]
    checks = [("cast-reverse", tr("Reverse", "倒放", "逆再生"), 119, take.reverse, lambda v: change(draft.edit, reverse=v))]
    if take.clip.sound:
        fades.append(("gain", tr("Gain", "音量倍率", "ゲイン"), take.gain))
        checks.append(("cast-mute", tr("Mute", "静音", "消音"), 119, take.mute, lambda v: change(draft.edit, mute=v)))
    side = min(184, (width - Space.SM) / 2)

    def numbers(fields):
        return ft.Row(spacing=Space.SM, run_spacing=Space.SM, wrap=True, controls=[
            _numeric(shell, label, value, lambda v, k=key: change(draft.edit, **{k: v}), width=side, integer=key == "plays")
            for key, label, value in fields])

    return [
        heading(shell, AppIcon.TIME, tr("On the timeline", "时间线", "タイムライン")), numbers(timing),
        heading(shell, AppIcon.RANGE, tr("Source range", "动作截取", "使用範囲")), numbers(source),
        heading(shell, AppIcon.VOICE, tr("Fades and playback", "淡变与播放", "フェードと再生")), numbers(fades), _checks(checks),
        ft.Row(spacing=0, run_spacing=0, wrap=True, controls=[
            ft.TextButton(tr("Start here", "此处出场", "ここで登場"), on_click=lambda _e: change(draft.edit, delay=draft.time)),
            ft.TextButton(tr("Full motion", "完整动作", "モーション全体"),
                          on_click=lambda _e: change(draft.edit, start=0., end=take.clip.duration)),
            ft.TextButton(tr("Append copy", "接续副本", "後ろに複製"), key="cast-after", on_click=lambda _e: change(draft.duplicate, after=True))]),
        note(shell, tr("The sound follows the source selection and speed. The frozen tail is silent.",
                       "动作配音跟随截取范围与倍速，末尾定格部分静音。", "音声は範囲と速度に従い、末尾の静止中は無音です。"))]


def _menu(label, value, items, select, key):
    return ft.Dropdown(key=key, label=label, width=390, value=str(value), menu_height=310, dense=True,
                       options=[ft.DropdownOption(key=str(k), text=v) for k, v in items],
                       on_select=lambda e: select(e.control.value))


def _placement(shell, draft, change, width, auto, set_auto):
    layer = draft.layer
    current = layer.at(draft.time)
    at_key = draft.at_key
    inside = layer.delay <= draft.time <= layer.end
    prev = next((k for k in reversed(draft.times) if k < draft.time - 1e-6), None)
    after = next((k for k in draft.times if k > draft.time + 1e-6), None)

    def set_value(key, value):
        change(draft.place, static=not auto, **{key: value})

    fields = (("x", "X (%)", 100), ("y", "Y (%)", 100),
              ("scale", tr("Scale (%)", "大小 (%)", "拡大率 (%)"), 100),
              ("angle", tr("Angle (°)", "角度 (°)", "角度 (°)"), 1),
              ("alpha", tr("Opacity (%)", "不透明度 (%)", "不透明度 (%)"), 100))
    ease = {"smooth": tr("Smooth", "平滑", "滑らか"), "linear": tr("Linear", "线性", "直線"),
            "in": tr("Ease in", "缓入", "イーズイン"), "out": tr("Ease out", "缓出", "イーズアウト"),
            "hold": tr("Hold", "保持", "保持")}
    side = min(184, (width - Space.SM) / 2)
    return [
        heading(shell, AppIcon.MOVE, tr("Placement and keys", "站位与关键帧", "配置とキー")),
        ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
            _icon(AppIcon.PREVIOUS, tr("Previous key", "上一关键帧", "前のキー"), lambda: change(draft.seek, prev), disabled=prev is None),
            ft.Text(f"{len(draft.times)} ◆", style=text_style(TYPE.label)),
            _icon(AppIcon.NEXT, tr("Next key", "下一关键帧", "次のキー"), lambda: change(draft.seek, after), disabled=after is None),
            _icon(AppIcon.ADD_KEY, tr("Set key", "添加关键帧", "キーを追加"), lambda: change(draft.place),
                  key="cast-key", disabled=at_key or not inside),
            _icon(AppIcon.DELETE_KEY, tr("Delete key", "移除关键帧", "キーを削除"), lambda: change(draft.place, remove=True),
                  disabled=not at_key or len(draft.times) == 1),
            _icon(AppIcon.REPLAY, tr("Reset placement", "重置站位和关键帧", "配置とキーを初期化"), lambda: change(draft.reset))]),
        ft.Checkbox(key="cast-auto", value=auto or len(layer.marks) > 1, disabled=len(layer.marks) > 1,
                    label=tr("Auto key", "自动打帧", "自動キー"), on_change=lambda e: set_auto(bool(e.control.value))),
        ft.Row(spacing=Space.SM, run_spacing=Space.SM, wrap=True, controls=[
            _numeric(shell, label, getattr(current, key) * factor,
                     lambda v, k=key, f=factor: set_value(k, v / f), width=side) for key, label, factor in fields]),
        _menu(tr("To next key", "到下一帧的插值", "次のキーへ"), current.ease, ease.items(),
              lambda v: set_value("ease", v), f"cast-ease-{draft.index}"),
        note(shell, tr("Drag the preview to move the selected model. Positions use the canvas center as origin.",
                       "拖动预览可移动选中角色。以画布中心为原点，向右、向下为正。",
                       "プレビューで選択中のモデルをドラッグ。キャンバス中心を原点に、右と下が正です。"))]


def _layers(shell, draft, change):
    layer, source = draft.layer, draft.layer.source
    count = len(draft.cast.layers)
    blends = {"normal": tr("Normal", "正常", "通常"), "add": tr("Add", "相加", "加算"),
              "multiply": tr("Multiply", "正片叠底", "乗算"), "screen": tr("Screen", "滤色", "スクリーン")}
    rows = [heading(shell, AppIcon.LAYERS, tr("Motion and order", "动作与图层", "動きと重ね順")),
            _menu(tr("Motion", "动作", "モーション"), source.clips.index(layer.take.clip),
                  [(i, c.label if c.key else tr("Setup pose", "初始姿态", "セットアップポーズ"))
                   for i, c in enumerate(source.clips)],
                  lambda v: change(draft.edit, clip=source.clips[int(v)]), f"cast-motion-{draft.index}"),
            ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
                _icon(StateIcon.VISIBLE.pick(layer.visible), tr("Visibility", "显示或隐藏", "表示切替"),
                      lambda: change(draft.edit, visible=not layer.visible), key="cast-visible"),
                _icon(AppIcon.COPY, tr("Duplicate", "复制角色", "複製"), lambda: change(draft.duplicate),
                      key="cast-copy", disabled=count >= MAX_LAYERS),
                _icon(AppIcon.DELETE, tr("Remove", "移除角色", "削除"), lambda: change(draft.remove), disabled=count == 1),
                _icon(AppIcon.UP, tr("Bring forward", "向前一层", "前面へ"), lambda: change(draft.reorder, 1), disabled=draft.index == count - 1),
                _icon(AppIcon.DOWN, tr("Send backward", "向后一层", "背面へ"), lambda: change(draft.reorder, -1), disabled=not draft.index)]),
            heading(shell, AppIcon.SKIN, tr("Look", "外观", "見た目")),
            ft.Checkbox(key="cast-mirror", label=tr("Flip horizontally", "水平翻转", "左右反転"), value=layer.mirror,
                        on_change=lambda e: change(draft.edit, mirror=bool(e.control.value))),
            _menu(tr("Blending", "混合模式", "合成"), layer.blend, blends.items(),
                  lambda v: change(draft.edit, blend=v), f"cast-blend-{draft.index}")]
    if source.looks:
        label = tr("Expression", "表情", "表情") if source.kind == LIVE2D else tr("Skin", "皮肤", "スキン")
        rows.append(_menu(label, 1 + source.looks.index(layer.look) if layer.look else 0,
                          enumerate((tr("Default", "默认", "デフォルト"), *source.looks)),
                          lambda v: change(draft.edit, look=source.looks[int(v) - 1] if int(v) else ""), f"cast-look-{draft.index}"))
    rows.extend([ft.TextButton(tr("Arrange side by side", "横向均分站位", "横に整列"), on_click=lambda _e: change(draft.arrange),
                               key="cast-arrange"),
                 note(shell, tr("Drag to move. Up to 12 tracks and four visible models at a time.",
                                "拖动预览调整站位。最多 12 轨，同一时刻可显示 4 个角色。",
                                "ドラッグで移動。最大12トラック、同時に4体まで表示できます。"))])
    return rows


def _size(shell, draft, change, width):
    w, h = draft.cast.size
    options = ((960, 540), (1920, 1080), (1080, 1920), (1080, 1080), (3840, 2160))
    side = min(184, (width - Space.SM) / 2)
    return [heading(shell, AppIcon.SIZE, tr("Canvas size", "画布尺寸", "キャンバスサイズ")), ft.Row(wrap=True, spacing=Space.SM, controls=[
        _numeric(shell, tr("Width", "画布宽", "幅"), w, lambda v: change(draft.canvas, v, h), width=side, integer=True),
        _numeric(shell, tr("Height", "画布高", "高さ"), h, lambda v: change(draft.canvas, w, v), width=side, integer=True)]),
        ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
            ft.TextButton(f"{a} × {b}", on_click=lambda _e, x=a, y=b: change(draft.canvas, x, y)) for a, b in options])]


@ft.component
def CastPanel(trial):
    shell = use_shell()
    layout = shell.state.layout
    studio = layout.arrangement_studio
    draft = trial.draft
    cast, index, t = draft.snapshot
    space = layout.arrangement(Size.TRACK * max(2, len(cast.layers)), ratio=cast.size[0] / cast.size[1])
    right = space.fields
    _revision, refresh = ft.use_state(0)
    warning, report = ft.use_state(trial.notice)
    working, busy = ft.use_state(False)
    page, select = ft.use_state("layers")
    playing, play = ft.use_state(False)
    auto, set_auto = ft.use_state(False)

    def change(fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
        except REFUSED as exc:
            report(str(exc))
        else:
            report("")
            play(False)
            trial.drafts.schedule()
        refresh(_revision + 1)

    def finish(still=False):
        try:
            cast.checked()
        except REFUSED as exc:
            report(str(exc))
            return
        trial.keep()
        play(False)
        show_composition(trial, cast=cast, still=still)

    async def choose(kind, name):
        return await pickers.pick_source(tr(f"Locate {name} ({kind})", f"重新关联 {name} ({kind})", f"{name} ({kind}) を選択"))

    async def add():
        path = await pickers.pick_source(tr("Add a Live2D or Spine model", "添加 Live2D 或 Spine 模型", "Live2D または Spine モデルを追加"))
        if path:
            source = await cast_render.open_source(Path(path))
            if trial.valid():
                change(draft.add, source)
                select("layers")

    async def include():
        from .library_picker import pick_actor

        if entry := await pick_actor(shell):
            source = trial.primary if entry.path == trial.origin else await cast_render.open_source(Path(entry.path))
            if trial.valid():
                change(draft.add, source if source.primary else replace(source, name=entry.title))
                select("layers")

    async def read():
        paths = await pickers.pick_files(tr("Open a stage", "打开多角色舞台", "ステージを開く"), ["json"], multiple=False)
        if paths:
            await trial.resolve(Path(paths[0]), choose)
            trial.drafts.schedule()
            refresh(_revision + 1)

    async def write():
        label = tr("Save stage", "保存舞台清单", "ステージを保存")
        target = await shell._export_file(label, safe_name(trial.primary.name) + ".cast", ".json")
        if target:
            await asyncio.to_thread(cast.save, target)
            await shell.saved(label, target)

    async def run(action):
        if trial.working or not trial.valid():
            return
        trial.working = True
        busy(True)
        report("")
        play(False)
        try:
            await action()
        except (*REFUSED, RecursionError) as exc:
            report(str(exc))
        finally:
            trial.working = False
            busy(False)

    def task(action):
        return lambda: shell.page.run_task(run, action)

    tools = [
        _icon(AppIcon.ADD, tr("Add model", "添加模型", "モデル追加"), task(add), key="cast-add", disabled=len(cast.layers) >= MAX_LAYERS),
        *([_icon(AppIcon.MANAGED, tr("Add from library", "从资源库添加角色", "ライブラリから追加"), task(include),
                 key="cast-library", disabled=len(cast.layers) >= MAX_LAYERS)] if shell.library.state.entries else []),
        _icon(AppIcon.UNDO, tr("Undo", "撤销", "元に戻す"), lambda: change(draft.undo), key="cast-undo", disabled=not draft.history),
        _icon(AppIcon.REDO, tr("Redo", "重做", "やり直す"), lambda: change(draft.undo, True), key="cast-redo", disabled=not draft.future),
        _icon(AppIcon.OPEN_FILE, tr("Load stage", "打开舞台清单", "ステージを開く"), task(read), key="cast-read"),
        _icon(AppIcon.SAVE, tr("Save stage", "保存舞台清单", "ステージを保存"), task(write), key="cast-write"),
        _icon(AppIcon.REPLAY, tr("Reset stage", "重置舞台", "ステージを初期化"),
              lambda: change(draft.apply, trial.original), disabled=cast == trial.original)]
    modes = {"layers": tr("Layers", "角色", "モデル"), "timing": tr("Time", "时间", "時間"),
             "place": tr("Pose", "站位", "配置"), "tracks": tr("Canvas", "画布", "キャンバス")}
    preview = Canvas(trial, cast, index, t, space.picture, space.height,
                     playing, lambda x, y: change(draft.pan, x, y, static=not auto))
    actions = [
        _icon(AppIcon.CAPTURE, tr("Pose PNG", "当前画面 PNG", "PNG で保存"), lambda: finish(True), key="cast-png"),
        ft.FilledButton(tr("Preview and export", "预览与导出", "プレビューと書き出し"), key="cast-export",
                        icon=AppIcon.EXPORT, on_click=lambda _e: finish())]
    seek = transport(
        _icon(AppIcon.STOP if playing else AppIcon.START, tr("Loop preview (4 s)", "循环试看 4 秒", "4秒ループ再生"),
              lambda: play(not playing), on=playing, key="cast-play", style=play_style(shell) if studio else None),
        ft.Slider(expand=True, key="cast-time", value=t, min=0., max=cast.duration,
                  on_change=lambda e: change(draft.seek, e.control.value)),
        f"{t:.2f} / {cast.duration:.2f} s", actions if studio else None)

    def timeline(area, head=0.):
        return [_track(shell, draft, i, area, change, head) for i in reversed(range(len(cast.layers)))]

    tab = choice(page, modes, select)
    tab.key = "cast-tab"
    chooser = [_menu(tr("Selected layer", "当前角色", "選択レイヤー"), index, [
        (i, f"{i + 1}  ·  {cast.layers[i].source.name}") for i in reversed(range(len(cast.layers)))],
        lambda v: change(draft.select, int(v)), "cast-selected"), ft.Row(scroll=ft.ScrollMode.HIDDEN, controls=[tab])]
    if page == "layers":
        inspector = _layers(shell, draft, change)
        if space.tall_inspector:
            inspector.extend(_placement(shell, draft, change, right, auto, set_auto))
    elif page == "timing":
        inspector = _time_fields(shell, draft, change, right)
    elif page == "place":
        inspector = _placement(shell, draft, change, right, auto, set_auto)
    else:
        inspector = _size(shell, draft, change, right)
        inspector.extend([ft.TextButton(tr("Add primary model", "再添加主模型", "メインモデルを追加"),
                                         on_click=lambda _e: change(draft.add, trial.primary), disabled=len(cast.layers) >= MAX_LAYERS),
                          note(shell, tr("A stage file contains names and timing. Keep the original model files to reopen it.",
                                         "清单只记录编排和模型名称。请保留原模型，重开时按提示关联。",
                                         "ステージには配置と名前が保存されます。元のモデルを保管して読み込み時に指定してください。"))])
    # The fields keep their place in the tree when a keyboard makes the window short,
    # or the one being typed in would lose its focus.
    toolbar = ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[] if studio else tools)
    sidebar = pane(shell, framed=studio, expand=True, padding=Space.MD if studio else 0, content=ft.Column(
        spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            ft.Column(visible=studio, tight=True, spacing=Space.SM, controls=chooser if studio else []),
            ft.Column(key=f"cast-inspect-{page}", expand=True, scroll=ft.ScrollMode.ADAPTIVE, spacing=Space.SM, controls=[
                ft.Column(visible=not studio, tight=True, spacing=Space.XS, controls=[] if studio else timeline(right - Space.SM)),
                ft.Column(visible=not studio, tight=True, spacing=Space.SM, controls=[] if studio else [toolbar, *chooser]),
                ft.Column(tight=True, spacing=Space.SM, controls=inspector)])]))
    deck = empty()
    if layout.side_panel:
        bar = empty()
        if studio:
            w, h = cast.size
            bar = ft.Container(height=Size.TOUCH_TARGET, content=ft.Row(spacing=0, controls=[
                ft.Container(expand=True, alignment=ft.Alignment.CENTER_LEFT, content=ft.TextButton(
                    ft.Text(f"{w}×{h} px", max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), icon=AppIcon.SIZE,
                    key="cast-canvas", on_click=lambda _e: select("tracks"),
                    tooltip=tr("Change the canvas size", "调整画布尺寸", "キャンバスサイズを変更"))),
                *tools]))
            lane = space.deck - space.track_head
            deck = pane(shell, expand=True, padding=ft.Padding.symmetric(horizontal=Space.SM, vertical=Space.XS), content=ft.Column(
                spacing=0, controls=[
                    seek,
                    ft.Row(spacing=0, controls=[
                        ft.Container(width=space.track_head, padding=ft.Padding.only(left=Space.SM), content=note(shell, tr(
                            f"Tracks {len(cast.layers)}/{MAX_LAYERS}", f"轨道 {len(cast.layers)}/{MAX_LAYERS}",
                            f"トラック {len(cast.layers)}/{MAX_LAYERS}"), lines=1)),
                        ruler(shell, cast.duration, t, lane, lambda at: change(draft.seek, at), key="cast-ruler")]),
                    ft.Column(expand=True, scroll=ft.ScrollMode.ADAPTIVE, spacing=0,
                              controls=timeline(space.deck, space.track_head))]))
        view = pane(shell, framed=studio, well=True, width=space.stage, padding=ft.Padding.symmetric(horizontal=Space.SM) if studio else 0,
                    content=ft.Column(spacing=0 if studio else Space.XS, scroll=None if studio else ft.ScrollMode.AUTO,
                                      controls=[bar, preview, empty() if studio else seek]))
        body = ft.Row(height=space.top if studio else None, expand=not studio, vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                      spacing=Space.SM if studio else Space.MD, controls=[view, sidebar])
    else:
        playback = ft.Column(spacing=Space.XS, tight=True, visible=not layout.fold_preview, controls=[preview, seek])
        body = ft.Column(expand=True, spacing=Space.XS, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[playback, sidebar])
    footer = empty() if studio else ft.Row(alignment=ft.MainAxisAlignment.END, spacing=Space.XS, run_spacing=0, wrap=True, controls=actions)
    status = ([ft.ProgressBar()] if working else [ft.Text(warning, color=palette_for(shell.page).danger.fg,
              tooltip=warning, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)] if warning else [])
    return ft.Column(expand=True, spacing=Space.SM if studio else Space.XS, disabled=working, controls=[
        body, deck, *status, ft.Divider(height=1, visible=not studio), footer])


def show_cast(shell, *, editor=False):
    if (shell.stage == "editor") == editor:
        shell.arrange()
