"""The dialog of the animation export: format, size, rate, range and background."""
from __future__ import annotations

import asyncio
import math
from dataclasses import replace
from functools import partial
from pathlib import Path

import flet as ft

from ... import edition
from ...core import animation_batch, animation_render
from ...core.animation_render import ExportOptions
from ...i18n import tr
from ...presentation.pixels import Lens
from ...studio.animation_export import FORMATS, VIDEO_FORMATS, video_size
from ...studio.soundtrack import DEMUX
from ..icons import AppIcon
from ..services import pickers, pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import PICTURE_GROUNDS, TYPE, Size, Space
from .color_dialog import show_color
from .export_profiles import ProfilesPage, open_profiles
from .form import choice, note, row, scroll_form
from .pixel_inspector import Pixels, Plate
from .stage import backdrop
from .stage_panel import zoom_preview

WHITE, BLACK, GREEN = (PICTURE_GROUNDS[name] for name in ("white", "black", "green"))


def _problem(name: str, duration: float | None = None) -> str:
    if name == "start" and duration:
        return tr(f"Start before the animation ends at {duration:g} s.", f"起点须早于动作末尾 {duration:g} 秒。",
                  f"開始はアニメーションの終端 {duration:g} 秒より前にしてください。")
    return {
        "format": tr("Choose an output format.", "请选择输出格式。", "出力形式を選んでください。"),
        "number": tr("Enter a number. Pixel sizes must be whole numbers.", "请输入数字，像素尺寸须为整数。", "数値を入力してください。サイズは整数です。"),
        "range": tr("Use 0 ≤ start < end.", "时间范围须满足 0 ≤ 开始 < 结束。", "0 ≤ 開始 < 終了 にしてください。"),
        "rate": tr("FPS and speed must be positive.", "帧率与倍速须大于零。", "FPS と速度は正の値にしてください。"),
        "interval": tr("Each frame may advance up to 60 seconds. Raise FPS or reduce speed.",
                       "单帧最多推进 60 秒，请提高帧率或降低倍速。", "1 フレームあたり最大 60 秒です。FPS を上げるか速度を下げてください。"),
        "plays": tr("Use 0–65535 plays. 0 means forever.", "播放次数为 0–65535，0 表示无限循环。", "再生回数は 0～65535。0 は無限です。"),
        "palette": tr("Use 2–256 colors and alpha threshold 1–255.", "颜色数量为 2–256，透明阈值为 1–255。", "色数は 2～256、透明の閾値は 1～255。"),
        "video_quality": tr("Choose a video quality.", "请选择视频质量。", "動画品質を選んでください。"),
        "background": tr("Use #RRGGBB.", "请使用 #RRGGBB。", "#RRGGBB を入力してください。"),
        "quality": tr("Use WebP quality 0–100.", "WebP 质量范围为 0–100。", "WebP 品質は 0～100。"),
        "precision": tr("GIF supports up to 100 FPS, WebP, APNG and sheets up to 1000.", "GIF 最高 100 FPS，WebP、APNG 和图集最高 1000 FPS。",
                        "GIF は最大 100 FPS、WebP・APNG・シートは最大 1000 FPS です。"),
        "grid": tr("The frames and borders must fit the page. Try automatic columns (0).",
                   "帧和留边须能放入单页，请减小尺寸或将列数设为 0 自动排列。",
                   "フレームと余白がページ内に収まるようにしてください。列数 0 は自動です。"),
        "size": tr("Sides must be 16 to 4096 pixels.", "边长须在 16 至 4096 像素之间。", "一辺は 16～4096 ピクセルにしてください。"),
        "frames": tr("Too many frames.", "帧数过多。", "フレーム数が多すぎます。"),
        "memory": tr("Needs too much memory: choose a smaller size, rate or range.", "所需内存过大：请减小尺寸、帧率或时长。",
                     "メモリが不足します。サイズ・レート・範囲を小さくしてください。"),
        "audio": tr("Check the audio file, volume (0–4), offset (±24 h) and speed (1/128–128×).",
                    "请检查音频文件、音量 (0～4)、偏移 (±24 小时) 与倍速 (1/128～128 倍)。",
                    "音声ファイル、音量 (0～4)、オフセット (±24 時間)、速度 (1/128～128 倍) を確認してください。"),
        "encoder": tr("Video needs ffmpeg. Install it or choose its file in the settings.",
                      "导出视频需要 ffmpeg，请安装或在设置中指定。", "動画には ffmpeg が必要です。設定で指定してください。"),
    }[name]


def _summary(options: ExportOptions, *, compact: bool = False) -> str:
    width, height = video_size((options.width, options.height), options.format)
    size = f"{width} × {height} px"
    if options.format == "pose":
        if options.trim_pose and not options.background:
            size = tr(f"Up to {size}", f"最大 {size}", f"最大 {size}")
        return f"PNG  ·  {size}  ·  {options.start:.3f} s"
    count = options.frames
    frames = tr(f"{count} frames", f"{count} 帧", f"{count} フレーム")
    if options.format == "sheet":
        grid = options.grid
        cols, rows = grid.layout(count)
        pages = math.ceil(count / grid.capacity)
        shape = f"{cols * grid.cell[0]} × {rows * grid.cell[1]} px"
        cost = tr(f"{pages} pages + JSON · first {shape}", f"{pages} 页图集 + JSON · 首页 {shape}",
                  f"{pages} ページ + JSON · 先頭 {shape}")
    else:
        cost = tr("Streamed", "逐帧写入", "逐次書き出し")
    join = "\n" if compact else "  ·  "
    return f"{size}  ·  {frames}  ·  {options.output_seconds:.3f} s{join}{cost}"


@ft.component
def OutputPreview(options, keep_view, render, back, begin, initial=0):
    """Inspect an exact output index without modifying the selection or its timebase."""
    shell = use_shell()
    cache, set_cache = ft.use_state({})
    playing, set_playing = ft.use_state(False)
    error, set_error = ft.use_state(None)
    cursor, seek = ft.use_state(initial)
    replay, set_replay = ft.use_state(options.frames <= 240)
    times, _ = ft.use_state(lambda: tuple(options.timeline()))
    viewer, stamp = ft.use_ref(), ft.use_ref()
    lens, magnify = ft.use_state(None)
    zoom_lock, _ = ft.use_state(lambda: asyncio.Lock())
    palette = palette_for(shell.page)
    count, seconds = len(times), times[cursor]
    sample = replace(options, start=seconds).sample_clip() or options.sample_clip()
    request = (playing, cursor, replay)
    stamp.current = request
    result = cache.get(playing)
    pending = not result or result[0] != request
    failed = error and error[0] == request
    still = options.format == "pose"

    async def load():
        if not pending:
            return
        try:
            if playing:
                frames = []
                await render(sample, keep_view, on_frame=frames.append)
                data = await asyncio.to_thread(pictures.preview_loop, frames, sample.output_seconds)
                size, plate = frames[0].size, None
            else:
                if cursor or result:
                    await asyncio.sleep(.115)
                    if request != stamp.current:
                        return
                check = replace(options, inspect=animation_render.Inspection(cursor, replay)) if cursor else options
                frame = await render(check, keep_view)
                size = frame.size
                plate = await asyncio.to_thread(Plate.prepare, frame, 2 * Size.DIALOG_MAX_WIDTH)
                data = plate.overview
            if request == stamp.current:
                set_cache({**cache, playing: (request, size, data, plate)})
                set_error(None)
            return
        except animation_render.EmptyPoseError:
            detail = tr("The pose is empty. Check the view and hidden parts.",
                        "画面为空，请检查视角与隐藏的部件。", "表示位置と非表示のパーツを確認してください。")
        except InterruptedError:
            detail = tr("The model has changed.", "模型已切换，请重新打开导出窗口。", "モデルが切り替わりました。")
        except Exception as exc:
            detail = str(exc) or type(exc).__name__
        if request == stamp.current:
            set_error((request, detail))

    inspecting = lens is not None and not playing

    async def pixels(_e):
        if inspecting:
            magnify(None)
            return
        async with zoom_lock:
            if not pending and not playing and viewer.current is not None and request == stamp.current:
                current = viewer.current
                matrix = await current.get_transform()
                if request == stamp.current:
                    magnify(Lens.from_view(result[1], (current.width, current.height), matrix))

    def magnifier(icon, tip, factor=None):
        async def click(_event):
            if inspecting:
                magnify(None if factor is None else lens.magnify(1 if factor > 1 else -1))
                return
            async with zoom_lock:
                if viewer.current is not None and request == stamp.current:
                    await zoom_preview(viewer.current, factor)

        return ft.IconButton(icon, tooltip=tip, disabled=pending, on_click=click)

    def move(index):
        set_playing(False)
        seek(max(0, min(count - 1, index)))

    ft.use_effect(load, [request])
    layout = shell.state.layout
    available_w = max(Size.TOUCH_TARGET, min(Size.DIALOG_MAX_WIDTH, layout.width - 128))
    available_h = max(Size.TOUCH_TARGET, min(Size.SMALL_DIALOG, layout.height - (264 if still else 370)))
    body = []
    if failed:
        body.append(ft.Text(error[1], style=text_style(TYPE.body, color=palette.danger.fg)))
    else:
        w, h = result[1] if result else video_size((options.width, options.height), options.format)
        scale = min(available_w / w, available_h / h)
        if not pending:
            dw, dh = max(1, w * scale), max(1, h * scale)
            art = ft.Container(width=dw, height=dh, content=ft.Image(
                src=result[2], fit=ft.BoxFit.CONTAIN, key="clip" if playing else "first" if not cursor else f"output-{cursor}"),
                **backdrop(shell, "checker"))

            def pinpoint(event):
                p = event.local_position
                magnify(Lens(0., 0., 8).at((w, h), int(p.x * w / dw), int(p.y * h / dh)))

            board = ft.Container(alignment=ft.Alignment.CENTER, content=art if playing else ft.GestureDetector(
                key="inspect-point", content=art, on_double_tap_down=pinpoint, on_double_tap=lambda _e: None))
        else:
            board = ft.Container(alignment=ft.Alignment.CENTER, content=ft.ProgressRing())
        image = ft.InteractiveViewer(ref=viewer, key="loop-view" if playing else "still-view", width=available_w,
                                     height=available_h, min_scale=1, max_scale=12, content=board)
        if inspecting and not pending:
            image = Pixels(result[3], lens, magnify, available_w, available_h)
        if pending:
            detail = tr("Rendering the preview…", "正在渲染预览…", "プレビューを描画中…")
        elif playing:
            title = tr("Loop sample", "循环试播", "ループ再生")
            detail = f"{title}  ·  {sample.start:.3f}–{sample.end:.3f} s  ·  {sample.speed:g}×"
        else:
            title = (tr("Pose", "当前姿态", "現在のポーズ") if still else
                     tr("Before encoding", "编码前", "エンコード前"))
            detail = f"{title}  ·  {w} × {h} px  ·  {seconds:.3f} s"
        if options.audio:
            detail += "  ·  " + tr("Silent preview", "静音预览", "無音プレビュー")
        tools = ft.Row(spacing=0, controls=[
            ft.Container(content=note(shell, detail), expand=True),
            *([ft.IconButton(AppIcon.PIXELS, key="inspect-pixels", disabled=pending, on_click=pixels,
                             icon_color=palette.primary if inspecting else None,
                             tooltip=tr("Inspect pixels and transparency", "原像素与透明度检查", "ピクセルと透明度を確認"))] if not playing else []),
            magnifier(AppIcon.ZOOM_OUT, tr("Zoom out of preview", "缩小预览", "プレビューを縮小"), 1 / 1.5),
            magnifier(AppIcon.ZOOM_IN, tr("Zoom in and drag to inspect", "放大预览，可拖动画面", "拡大してドラッグで移動"), 1.5),
            magnifier(AppIcon.FIT, tr("Fit preview", "查看完整预览", "プレビュー全体を表示")),
        ])
        body.extend([image, tools])
    if count > 1 and not playing:
        body.append(ft.Row(spacing=0, controls=[
            ft.IconButton(AppIcon.PREVIOUS, key="output-previous", disabled=not cursor, on_click=lambda _e: move(cursor - 1),
                          tooltip=tr("Previous output frame", "上一输出帧", "前の出力フレーム")),
            ft.Slider(key="output-scrub", min=0, max=count - 1, divisions=count - 1, value=cursor, label=str(cursor + 1),
                      expand=True, padding=0, height=30, on_change=lambda e: move(round(e.control.value))),
            ft.IconButton(AppIcon.NEXT, key="output-next", disabled=cursor == count - 1, on_click=lambda _e: move(cursor + 1),
                          tooltip=tr("Next output frame", "下一输出帧", "次の出力フレーム")),
            note(shell, f"{cursor + 1} / {count}")]))
        body.append(ft.Checkbox(key="output-replay", value=replay, on_change=lambda e: set_replay(bool(e.control.value)),
            label=tr("Replay from start for physics", "从头演算物理与动态效果", "物理演算を先頭から再生"),
            tooltip=tr("Off seeks directly. Physics and loops may differ.", "关闭可快速定位，物理和循环效果可能有差异。",
                       "オフで直接シーク。物理演算やループが異なることがあります。")))
    actions = [ft.TextButton(tr("Back", "返回调整", "戻る"), on_click=back)]
    if sample is not None:
        label = (tr("Selected frame", "所选帧", "選択フレーム") if cursor else tr("First frame", "首帧", "先頭")) if playing else tr("Play sample", "试播", "試し再生")
        actions.append(ft.TextButton(label, on_click=lambda _e: set_playing(not playing), tooltip=None if playing else
                       tr("Play up to 4 seconds at reduced size", "低分辨率试播，最长 4 秒", "縮小して最大 4 秒再生します")))
    actions.append(ft.FilledButton(tr("Export…", "导出…", "書き出す…"), disabled=pending or bool(failed), on_click=begin))
    body.append(ft.Row(alignment=ft.MainAxisAlignment.SPACE_BETWEEN, spacing=Space.XS, wrap=True, controls=actions))
    return ft.Column(tight=True, width=Size.DIALOG_MAX_WIDTH, spacing=Space.XS,
                     horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=body)


@ft.component
def ExportForm(player, start: float, end: float, speed: float, on_export, still: bool = False, pose_values=(), manual_count: int = 0,
               playhead: float | None = None, duration: float | None = None, on_preview=None, clips=(), back=None, sound="", reel=None, cast=None):
    shell = use_shell()
    compact = not shell.state.layout.toolbar
    native = getattr(player, "render_size", None)
    composition = cast or reel
    if cast:
        native = cast.size
    aspect = native[0] / native[1] if native else max(1, player.width or 1) / max(1, player.height or 1)
    width = max(16, min(512, round(4096 * aspect)))
    height = max(16, min(4096, round(width / aspect)))
    if (still or cast) and native and min(native) >= 16:
        width, height = native
    options, set_options = ft.use_state(lambda: ExportOptions(
        format="pose" if still else "apng" if cast else "gif", width=width, height=height,
        start=start, end=end, speed=speed, pose_values=pose_values, audio_cues=composition.sounds if composition else (),
        scene=shell.scenery.layout, include_scene=shell.scenery.visible))
    if player is shell.editor.player:
        selection = tuple(s.take.clip for s in reel.sections) if reel else clips
        keyed = any(shell.editor.camera.track(c.key) for c in selection) if selection else bool(shell.editor.camera.track())
    else:
        keyed = bool(player is shell.viewer.player and shell.viewer.state.camera_active)
    keep_view, set_keep_view = ft.use_state(False if cast else still or keyed or shell.scenery.current.active)
    linked, set_linked = ft.use_state(True)
    drafts, set_drafts = ft.use_state({})
    previewing, set_previewing = ft.use_state(False)
    library, show_profiles = ft.use_state(None)
    sample_index, set_sample_index = ft.use_state(0)
    palette = palette_for(shell.page)

    def selector(label, value, choices, select):
        if compact or len(choices) > 5:
            # Long format lists need a bounded width even on a desktop.
            return ft.Dropdown(
                label=label, value=value or " ", dense=True, width=Size.DIALOG_MAX_WIDTH,
                options=[ft.DropdownOption(key=key or " ", text=text) for key, text in choices.items()],
                on_select=lambda e: select(e.control.value.strip()))
        return row(shell, label, choice(value, choices, select))

    def pair(label: str, *fields):
        group = ft.Row(tight=not compact, spacing=Space.SM, controls=list(fields))
        return group if compact else row(shell, label, group)

    def number(name: str, label: str, kind=float) -> ft.Control:
        value = getattr(options, name)

        def change(event: ft.Event, *, commit: bool = False) -> None:
            fields = dict(drafts)
            text = event.control.value
            if commit and name not in fields and text == f"{value:g}":
                return  # merely tabbing through a preset must not round its exact time
            if commit:
                fields.pop(name, None)
            else:
                fields[name] = text
            set_drafts(fields)
            try:
                raw = float(text)
                if not math.isfinite(raw) or (kind is int and not raw.is_integer()):
                    raise ValueError
            except (ValueError, OverflowError, TypeError):
                # On blur removing the draft restores the last number, even on frozen controls.
                return
            changed = kind(raw)
            changes = {name: changed}
            if linked and 16 <= changed <= 4096:
                if name == "width":
                    changes["height"] = round(changed / aspect)
                elif name == "height":
                    changes["width"] = round(changed * aspect)
            set_options(replace(options, **changes))

        def commit(e):
            change(e, commit=True)

        if compact:
            label += {"start": " (s)", "end": " (s)", "width": " (px)", "height": " (px)"}.get(name, "")
        return ft.TextField(key=f"{name}:", label=label, value=drafts.get(name, f"{value:g}"), width=None if compact else 100,
                            expand=compact, dense=True, on_change=change, on_blur=commit, on_submit=commit)

    def preset(size):
        set_drafts({k: v for k, v in drafts.items() if k not in ("width", "height")})
        set_options(replace(options, width=size[0], height=size[1]))
        set_linked(True)

    def sizes():
        # Scale the long side. Portrait and landscape previews fit the same presets.
        presets = [(w, round(w / aspect)) if aspect >= 1 else (round(w * aspect), w) for w in (512, 1024, 2048, 4096)]
        if native:
            presets.insert(0, native)
        items = []
        for size in dict.fromkeys(presets):
            if min(size) < 16:
                continue
            label = f"{size[0]} × {size[1]}"
            if size == native:
                label = tr("Preview", "原画面", "プレビュー") + "  ·  " + label
            items.append(ft.PopupMenuItem(content=label, checked=size == (options.width, options.height),
                                          on_click=lambda _e, chosen=size: preset(chosen)))
        return ft.PopupMenuButton(icon=AppIcon.SIZE, items=items, tooltip=tr("Size presets", "常用尺寸", "サイズを選択"))

    def ranges():
        if not duration or not math.isfinite(duration) or duration <= 0:
            return []

        def choose(a, b):
            set_drafts({k: v for k, v in drafts.items() if k not in ("start", "end")})
            set_options(replace(options, start=a, end=b))

        choices = [(tr("Entire animation", "完整动画", "アニメーション全体"), 0.0, duration)]
        if (start, end) != (0, duration):
            choices.append((tr("Original range", "初始区间", "元の範囲"), start, end))
        if playhead is not None and 0 < playhead < duration:
            choices += [(tr("Start to playhead", "开头至播放头", "先頭から再生位置まで"), 0.0, playhead),
                        (tr("Playhead to end", "播放头至末尾", "再生位置から末尾まで"), playhead, duration)]
        items = [ft.PopupMenuItem(content=f"{title}  ·  {a:.3f}–{b:.3f} s", checked=(a, b) == (options.start, options.end),
                                  on_click=lambda _e, a=a, b=b: choose(a, b)) for title, a, b in choices]
        return [ft.PopupMenuButton(icon=AppIcon.RANGE, items=items, tooltip=tr("Choose range", "选择区间", "範囲を選択"))]

    def toggle_ratio(_e):
        if not linked and 16 <= options.width <= 4096:
            set_options(replace(options, height=round(options.width / aspect)))
        set_linked(not linked)

    sound_count = len(composition.sounds) if composition else sum(bool(c.sound) for c in clips)
    has_audio = options.format in VIDEO_FORMATS and (options.audio_motion or options.audio_path)

    def set_audio(path="", *, by_motion=False):
        set_drafts({k: v for k, v in drafts.items() if not k.startswith("audio_")})
        set_options(replace(options, audio_path=path, audio_motion=by_motion))

    async def choose_audio(_e):
        paths = await pickers.pick_files(tr("Select audio", "选择音轨", "音声を選択"), list(DEMUX), multiple=False)
        if paths:
            set_audio(paths[0])

    problem = (composition.problem(options) if composition else animation_batch.problem(clips, options) if clips
               else options.problem(duration=duration))
    for key, text in drafts.items():
        if key.startswith("audio_") and not has_audio:
            continue
        if key.startswith("sheet_") and options.format != "sheet":
            continue
        if key.startswith("gif_") and options.format != "gif" or key == "quality" and options.format != "webp":
            continue
        if key == "plays" and options.format not in ("gif", "webp", "apng"):
            continue
        try:
            value = float(text)
            if not math.isfinite(value) or (
                    key in ("width", "height", "sheet_columns", "sheet_padding", "plays", "quality", "gif_threshold", "gif_colors")
                    and not value.is_integer()):
                problem = "number"
        except (TypeError, ValueError):
            problem = "number"
    background = options.background or (WHITE if options.format == "mp4" else "")
    labels = {"": tr("Transparent", "透明", "透明"), WHITE: tr("White", "白色", "白"),
              BLACK: tr("Black", "黑色", "黒"), GREEN: tr("Green", "绿幕", "緑")}
    if options.format == "mp4":
        labels.pop("")
    if background not in labels:
        labels[background] = background

    def apply_profile(profile):
        set_options(profile.apply(options, aspect))
        set_drafts({})
        set_linked(profile.linked)
        set_keep_view(profile.keep_view)

    if library is not None:
        return ProfilesPage(library, replace(options, background=background), keep_view, linked, aspect,
                            not problem, apply_profile, lambda: show_profiles(None))

    def change_format(value):
        set_drafts({k: v for k, v in drafts.items() if k in ("width", "height", "fps", "speed", "start", "end")})
        set_options(replace(options, format=value))

    def color(value):
        set_options(replace(options, background=value))

    def begin(_event) -> None:
        if problem:
            return
        shell.dismiss_dialog()
        shell.page.run_task(on_export, replace(options, background=background), keep_view)

    if previewing:
        render, sample = on_preview, replace(options, background=background)
        initial = 0
        if reel and sample_index:
            # Inspect a later edit without changing the actual export range.
            at = reel.sections[sample_index].start - options.speed * .7
            if options.start < at < options.end:
                initial = min(enumerate(sample.timeline()), key=lambda p: abs(p[1] - at))[0]
        if clips:
            clip = clips[sample_index]
            sample = clip.full(sample)

            async def render(item, view, *, on_frame=None):
                return await on_preview(clip, item, view, on_frame=on_frame)

        return OutputPreview(sample, keep_view, render, lambda _e: set_previewing(False), begin, initial)

    controls = []
    if cast:
        controls.append(ft.Row(spacing=Space.SM, controls=[
            ft.IconButton(AppIcon.PREVIOUS, key="cast-back", tooltip=tr("Edit cast", "返回多角色舞台", "複数モデルのステージに戻る"),
                          on_click=lambda _e: back()),
            note(shell, tr(f"{len(cast.layers)} layers", f"{len(cast.layers)} 层", f"{len(cast.layers)} レイヤー")
                 + f"   ·   {cast.duration:g} s")]))
    if reel:
        controls.append(ft.Row(spacing=Space.SM, controls=[
            ft.IconButton(AppIcon.PREVIOUS, key="montage-back", tooltip=tr("Edit sequence", "编辑串联片段", "シーケンスを編集"),
                          on_click=lambda _e: back()),
            ft.Dropdown(expand=True, dense=True, value=str(sample_index), label=tr("Preview from", "试播起点", "試し再生の開始位置"),
                        menu_height=300, options=[
                            ft.DropdownOption(key="0", text=tr("Selection start", "所选范围起点", "範囲の始点")),
                            *(ft.DropdownOption(key=str(i), text=f"{i + 1} · {s.start:.2f} s  {s.take.clip.label}",
                                               disabled=not options.start <= s.start < options.end)
                              for i, s in enumerate(reel.sections) if i)],
                        on_select=lambda e: set_sample_index(int(e.control.value)))]))
    if clips:
        controls.append(ft.Row(spacing=Space.SM, controls=[
            ft.IconButton(AppIcon.PREVIOUS, tooltip=tr("Change selection", "重选动作", "選び直す"), on_click=lambda _e: back()),
            ft.Dropdown(expand=True, dense=True, value=str(sample_index), label=tr("Preview motion", "试播动作", "試し再生"),
                        options=[ft.DropdownOption(key=str(i), text=c.label) for i, c in enumerate(clips)],
                        on_select=lambda e: set_sample_index(int(e.control.value)))]))
    profiles = ft.TextButton(tr("Presets", "预设", "プリセット"), icon=AppIcon.MIXER, key="export-presets",
                             on_click=lambda _e: open_profiles(shell, show_profiles))
    if not still:
        names = {"png": tr("PNG sequence", "PNG 序列", "PNG 連番"), "webp": "WebP", "webm": "WebM", "mov": "MOV · ProRes 4444",
                 "sheet": tr("Sprite sheets + JSON", "精灵图集 + JSON", "スプライトシート + JSON")}
        formats = {f: names.get(f, f.upper()) for f in FORMATS if f not in VIDEO_FORMATS or not edition.in_browser()}
        fmt = selector(tr("Format", "格式", "形式"), options.format, formats, change_format)
        controls.append(ft.Row(spacing=Space.XS, controls=[ft.Container(expand=True, content=fmt), profiles]))
    controls.append(pair(
        tr("Size (pixels)", "尺寸（像素）", "サイズ（ピクセル）"), number("width", tr("Width", "宽", "幅"), int),
        ft.IconButton(AppIcon.LOCK if linked else AppIcon.UNLOCK, on_click=toggle_ratio,
                      tooltip=tr("Unlock aspect ratio", "解除宽高比锁定", "縦横比の固定を解除") if linked else
                      tr("Match the preview aspect ratio", "锁定为预览宽高比", "プレビューの縦横比に固定")),
        number("height", tr("Height", "高", "高さ"), int), sizes()))
    if not still:
        if not clips:
            controls.append(pair(tr("Range (seconds)", "范围（秒）", "範囲（秒）"), number("start", tr("From", "从", "開始")),
                                 number("end", tr("To", "到", "終了")), *ranges()))
        controls.append(pair(tr("Rate and speed", "帧率与速度", "レートと速度"), number("fps", "FPS"), number("speed", tr("Speed", "倍速", "速度"))))
    controls += [
        ft.Row(spacing=Space.XS, controls=[
            ft.Dropdown(label=tr("Background", "背景", "背景"), dense=True, expand=True, value=background or " ",
                        options=[ft.DropdownOption(key=k or " ", text=text) for k, text in labels.items()],
                        on_select=lambda e: color(e.control.value.strip())),
            ft.IconButton(icon=AppIcon.SKIN, key="export-color", tooltip=tr("Custom background…", "自定义背景颜色…", "背景色を選択…"),
                          on_click=lambda _e: show_color(shell, background or WHITE, color)),
            *([profiles] if still else [])]),
        ft.Checkbox(label=(tr("Use the main model’s framing", "沿用主模型取景", "主モデルの構図を使用") if cast else
                           tr("Apply camera tracks and framing", "应用镜头轨道和取景", "カメラトラックと構図を適用") if keyed and not still else
                           tr("Use the current zoom and position", "使用当前缩放与位置", "現在の拡大率と位置を使う")), value=keep_view,
                    on_change=lambda e: set_keep_view(bool(e.control.value)))]
    if options.scene.active:
        controls.append(ft.Checkbox(key="export-scene", value=options.include_scene,
                    label=tr("Include background and foreground layers", "合成布景与前景图层", "背景・前景レイヤーを合成"),
                    on_change=lambda e: set_options(replace(options, include_scene=bool(e.control.value)))))
    if options.format in ("mp4", "webm"):
        controls.append(selector(tr("Video quality", "视频质量", "動画品質"), options.video_quality, {
            "small": tr("Small", "小体积", "軽量"), "standard": tr("Standard", "标准", "標準"), "high": tr("High", "精细", "高画質")},
            lambda q: set_options(replace(options, video_quality=q))))
    if options.format == "mov":
        controls.append(note(shell, tr("ProRes 4444 preserves alpha and odd dimensions. Large files. Requires FFmpeg with prores_ks.",
            "ProRes 4444 支持透明通道与奇数尺寸，文件较大。需要 FFmpeg 的 prores_ks 编码器。",
            "ProRes 4444 は透明と奇数サイズに対応。ファイルは大きく、FFmpeg の prores_ks が必要です。")))
    if options.format in VIDEO_FORMATS:
        audio_controls = [ft.TextButton(tr("Choose audio…", "选择音轨…", "音声を選択…"), on_click=choose_audio)]
        if sound or sound_count:
            use = (tr(f"Motion audio ({sound_count}/{len(clips)})", f"各自动作配音 ({sound_count}/{len(clips)})",
                      f"各モーションの音声 ({sound_count}/{len(clips)})") if clips else
                   tr("Use motion audio", "使用动作配音", "モーションの音声"))
            if composition:
                use = tr(f"Mix {sound_count} voices", f"混合 {sound_count} 段配音", f"{sound_count} クリップの音声を合成")
            audio_controls.append(ft.TextButton(use, on_click=lambda _e: set_audio(sound, by_motion=bool(clips or composition)),
                                               disabled=bool(options.audio_motion or (sound and options.audio_path == sound))))
        if has_audio:
            audio_controls.append(ft.IconButton(AppIcon.REMOVE, tooltip=tr("Mute video", "移除音轨", "音声を外す"), on_click=lambda _e: set_audio()))
        controls.append(ft.Row(spacing=Space.XS, wrap=True, controls=audio_controls))
        if has_audio:
            source = Path(options.audio_path).name if options.audio_path else tr("Per motion", "按动作匹配", "モーションごと")
            controls.extend([
                note(shell, source + "  ·  " + tr("Positive offsets delay sound on the source timeline. Preview is silent.",
                                                   "正值推迟原时间轴上的起音。预览静音。", "正の値で元の音声を遅らせます。プレビューは無音です。")),
                pair(tr("Audio", "音轨", "音声"), number("audio_offset", tr("Offset (s)", "偏移 (秒)", "遅延 (秒)")),
                     number("audio_gain", tr("Gain (×)", "音量 (倍)", "音量 (倍)")))])
    if still and not background:
        controls.append(ft.Checkbox(label=tr("Trim transparent margins", "裁去透明边距", "透明な余白を取り除く"),
                                    value=options.trim_pose, on_change=lambda e: set_options(replace(options, trim_pose=bool(e.control.value)))))
    if options.format == "sheet":
        controls.extend([
            selector(tr("Page limit", "图集边长上限", "ページの最大辺"), str(options.sheet_size),
                     {str(n): str(n) for n in (1024, 2048, 4096, 8192)}, lambda n: set_options(replace(options, sheet_size=int(n)))),
            pair(tr("Grid", "图集布局", "配置"), number("sheet_columns", tr("Columns", "列数", "列数"), int),
                 number("sheet_padding", tr("Border (px)", "留边 (px)", "余白 (px)"), int)),
            note(shell, tr("0 columns for automatic layout. Extrude 0–64 pixels per edge to avoid bleeding.",
                           "列数 0 自动排列。每边扩展 0～64 像素，防止采样串色。", "列数 0 は自動です。各辺を 0～64 ピクセル拡張し、色のにじみを抑えます。"))])
    if options.format in ("gif", "webp", "apng"):
        repeats = [number("plays", tr("Plays", "播放次数", "再生回数"), int)]
        if options.format == "webp":
            repeats.append(number("quality", tr("Effort", "压缩强度", "圧縮度") if options.lossless_webp else tr("Quality", "质量", "品質"), int))
        controls.append(pair(tr("Animation", "动图", "アニメ"), *repeats))
        controls.append(note(shell, tr("0 plays forever. 1 plays once.", "0 无限循环，1 只播放一次。", "0 は無限ループ、1 は一度だけ再生。")))
    if options.format == "gif":
        controls.append(pair(tr("Palette", "调色板", "パレット"),
                        number("gif_colors", tr("Colors", "色数", "色数"), int),
                        number("gif_threshold", tr("Alpha cut", "透明阈值", "透明閾値"), int)))
    if options.format == "webp":
        controls.append(ft.Checkbox(
            label=tr("Lossless WebP", "无损 WebP", "可逆圧縮 WebP"), value=options.lossless_webp,
            on_change=lambda e: set_options(replace(options, lossless_webp=bool(e.control.value)))))
    if manual_count and not still:
        controls.append(ft.Checkbox(
            label=tr(f"Keep manual values throughout ({manual_count})", f"整段保留手调参数（{manual_count} 项）",
                     f"手動の値を全体に適用（{manual_count} 件）"), value=options.include_manual,
            on_change=lambda e: set_options(replace(options, include_manual=bool(e.control.value)))))
    actions = []
    if on_preview:
        actions.extend([
            ft.TextButton(tr("Preview", "预览", "プレビュー"), disabled=bool(problem), on_click=lambda _e: set_previewing(True)),
            ft.Container(expand=True)])
    if problem:
        summary = ft.Text(_problem(problem, duration), style=text_style(TYPE.meta, color=palette.danger.fg))
    elif clips:
        count, frames = len(clips), sum(c.full(options).frames for c in clips)
        total = tr(f"{count} motions · {frames} frames in total", f"共 {count} 个动作 · {frames} 帧",
                   f"{count} モーション · 計 {frames} フレーム")
        summary = note(shell, total + "\n" + _summary(clips[sample_index].full(options), compact=compact))
    else:
        summary = note(shell, _summary(options, compact=compact))
    controls += [
        summary,
        ft.Row(alignment=ft.MainAxisAlignment.END, spacing=Space.XS, controls=[*actions,
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog()),
            ft.FilledButton(tr("Export…", "导出…", "書き出す…"), disabled=bool(problem), on_click=begin)])]
    if compact or shell.state.layout.short or not still:
        return scroll_form(shell, Size.DIALOG_MAX_WIDTH, controls, height=600, spacing=Space.SM,
                           footer=1 if shell.state.layout.short else 2)
    return ft.Column(tight=True, width=Size.DIALOG_MAX_WIDTH, spacing=Space.SM, controls=controls)


def show_composition(trial, *, cast=None, reel=None, still=False):
    """Open output settings over the arrangement, keeping the timeline and its undo stack mounted."""
    shell = trial.shell
    composition = cast or reel
    title = tr("Export stage", "导出多角色舞台", "ステージの書き出し") if cast else tr(
        "Export sequence", "导出动作串联", "シーケンスの書き出し")
    content = component_content(ExportForm, trial.player, trial.draft.time if still else 0., composition.duration,
                                1. if cast else trial.store.state.speed, partial(trial.save, composition),
                                still=still, manual_count=trial.manual, on_preview=partial(trial.preview, composition),
                                duration=composition.duration, back=shell.dismiss_dialog, reel=reel, cast=cast)
    shell.page.show_dialog(ft.AlertDialog(modal=True, scrollable=True, title=ft.Text(title), content=content))


def show_viewer_export(shell):
    store = shell.viewer
    state = store.state
    if store.player is not None and state.exporting is None:
        show_export(shell, store.player, shell.export_animation, speed=state.speed,
                    start=state.play_range[0] if state.play_range else 0.,
                    end=state.play_range[1] if state.play_range else min(store.player.duration or 0., 60.),
                    manual_count=state.held, playhead=store.playhead, duration=store.player.duration,
                    sound=shell.audio.source(store, state.actions[state.action].motion) if state.action is not None else "")


def show_export(shell, player, on_export, *, start: float = 0.0, end: float = 0.0, speed: float = 1.0,
                still: bool = False, pose_values=(), manual_count: int = 0,
                playhead: float | None = None, duration: float | None = None, on_preview=None, sound="") -> None:
    """``on_export(options, keep_view)`` runs after the user confirmed."""
    title = (tr("Export current pose", "导出当前姿态", "現在のポーズを書き出す") if still else
             tr("Export animation", "导出动画", "アニメーションを書き出す"))
    async def preview(options, keep_view, *, on_frame=None):
        if on_preview:
            return await on_preview(options, keep_view, on_frame=on_frame)
        if shell.viewer.player is not player:
            raise InterruptedError
        return await animation_render.export(player, None, options, keep_view=keep_view,
                                             cancelled=lambda: shell.viewer.player is not player, on_frame=on_frame)

    shell.page.show_dialog(ft.AlertDialog(
        modal=True, scrollable=True, title=ft.Text(title),
        content=component_content(ExportForm, player, start, end or 3.0, speed, on_export, still, pose_values, manual_count, playhead, duration, preview, (), None, sound)))
