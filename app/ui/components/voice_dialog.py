"""Inspect a voice envelope and apply it to a Live2D parameter."""
from __future__ import annotations

import asyncio
import math
from bisect import bisect_right
from pathlib import Path

import flet as ft
import flet.canvas as cv

from ... import edition
from ...core import voice
from ...i18n import tr
from ...studio.soundtrack import DEMUX
from ..icons import AppIcon
from ..services import pickers
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Radius, Space
from .form import note
from .stage_panel import stage_dialog, stage_form


def _graph(shell, source, keys, offset, width, inspect, position):
    """RMS bars and the actual simplified curve share a single time axis."""
    palette = palette_for(shell.page)
    muted = ft.Paint(color=ft.Colors.with_opacity(.33, palette.on_surface_variant))
    accent = ft.Paint(color=palette.primary, stroke_width=1.8)
    columns = max(10, int(width / 3))
    shapes = []
    end = source.duration + offset

    def x(t):
        return (width - 8) * t / end + 4

    for i in range(columns):
        start = max(0, int((end * i / columns - offset) * voice.RATE))
        stop = max(0, math.ceil((end * (i + 1) / columns - offset) * voice.RATE))
        high = max(source.levels[start:stop], default=0)
        at = x((i + .5) / columns * end)
        shapes.append(cv.Rect(at - 1, 74 - high * 68, 2, high * 68, paint=muted))
    for (t, y), (u, z) in zip(keys, keys[1:], strict=False):
        shapes.append(cv.Line(x(t), 74 - y * 68, x(u), 74 - z * 68, paint=accent))
    if 0 <= position <= end:
        shapes.append(cv.Line(x(position), 2, x(position), 76, paint=ft.Paint(color=palette.danger.fg)))

    def sample(event):
        t = max(0, min(end, (event.local_position.x - 4) * end / (width - 8)))
        if not keys:
            return
        i = max(0, min(len(keys) - 2, bisect_right(keys, (t, 2)) - 1))
        a, left = keys[i]
        b, right = keys[i + 1]
        inspect(t, left + (right - left) * max(0, (t - a) / (b - a)))

    return ft.GestureDetector(on_tap_up=sample, mouse_cursor=ft.MouseCursor.CLICK, content=ft.Container(
        width=width, height=80, border_radius=Radius.CONTROL, bgcolor=palette.lowest,
        content=cv.Canvas(shapes=shapes, width=width, height=80)))


def _new_name(session):
    groups = session.original_document["FileReferences"].get("Motions", {})
    names = set(session.project.motions) | set(groups)
    return next(key for i in range(1, len(names) + 2) if (key := f"Voice{i}") not in names)


@ft.component
def VoiceEditor(doc, old, revision):
    shell = use_shell()
    store = shell.editor

    def active():
        return store.doc is doc and store.state.revision == revision and store.state.animation == old

    if not active():
        return ft.Container()
    width = shell.state.layout.dialog_width(462)
    session = doc.session
    current = session.sound(old)
    audio, set_audio = ft.use_state(None)
    pending, set_pending = ft.use_state(False)
    error, report = ft.use_state("")
    mode, set_mode = ft.use_state("new")
    name, set_name = ft.use_state(lambda: _new_name(session))
    attach, set_attach = ft.use_state(True)
    overwrite, set_overwrite = ft.use_state(False)
    position, set_position = ft.use_state(-1.0)
    key, set_key = ft.use_state(lambda: voice.target_id(session) or doc.state.parameter or next(iter(doc.limits), ""))
    initial = {"offset": "0", "fps": "24", "gain": "1", "gate": "0.04", "smooth_ms": "38", "tolerance": "0.015"}
    values, set_values = ft.use_state(initial)
    modes = {"new": tr("New motion", "新建动作", "新規モーション")}
    if old:
        modes.update({"insert": tr("Insert into current motion", "写入当前动作", "現在のモーションに挿入"),
                      "audio": tr("Attach sound only", "只绑定配音", "音声のみ追加")})
    create, keys = mode == "new", mode != "audio"
    bind = attach or not keys

    def reset():
        report("")
        set_position(-1.)
        set_overwrite(False)
        if active():
            store.show_pose()

    async def load(path):
        if not active() or pending:
            return
        reset()
        set_pending(True)
        try:
            result = await asyncio.to_thread(voice.read, path)
            if active():
                set_audio(result)
        except REFUSED as exc:
            report(str(exc))
        finally:
            set_pending(False)

    async def choose(_e):
        paths = await pickers.pick_files(tr("Choose voice", "选择配音", "音声を選択"),
                                         ["wav"] if edition.in_browser() else list(DEMUX), multiple=False)
        if paths:
            await load(paths[0])

    def detach(_e):
        if active() and store.edit(session.detach_sound, old):
            shell.dismiss_dialog()

    controls = [ft.Row(wrap=True, spacing=Space.XS, controls=[
        ft.OutlinedButton(tr("Choose audio…", "选择配音…", "音声を選択…"), icon=AppIcon.OPEN_FILE, disabled=pending, on_click=choose)])]
    if current:
        controls[0].controls.extend([
            ft.TextButton(tr("Use attached", "读取当前配音", "現在の音声"), disabled=pending, tooltip=Path(current).name,
                          on_click=lambda _e: shell.page.run_task(load, current)),
            ft.TextButton(tr("Detach", "解除绑定", "解除"), disabled=pending, on_click=detach)])
    if pending:
        controls.append(ft.ProgressBar())
    if not audio:
        info = tr("Use PCM WAV.", "请选择 PCM WAV。", "PCM WAV を選択してください。") if edition.in_browser() else tr(
            "PCM WAV works directly. Other audio formats need FFmpeg.", "可直接读取 PCM WAV，其他音频格式需 FFmpeg。",
            "PCM WAV は直接読み込めます。ほかの形式には FFmpeg が必要です。")
        controls.append(note(shell, info + " " + tr("Up to 10 min.", "最长 10 分钟。", "最長 10 分です。")))
    info = session._parameters_by_id.get(key, {})
    a, b = doc.limits.get(key, (0, 1))
    default = float(info.get("default", a))
    closed_default = default if a <= default < b else a
    problem = ""
    closed, opened = closed_default, b
    settings = None
    points = []
    conflict = False
    if audio:
        def update(field, value):
            reset()
            set_values({**values, field: value})

        def field(field, label, default=""):
            return ft.TextField(key=f"voice:{field}", label=label, expand=True, dense=True, value=values.get(field, default),
                                on_change=lambda e: update(field, e.control.value or ""))

        def select(event):
            reset()
            set_key(event.control.value)
            set_values({k: v for k, v in values.items() if k not in ("closed", "opened")})

        def switch(event):
            reset()
            set_mode(event.control.value)

        controls.append(ft.Dropdown(width=width, dense=True, value=mode, on_select=switch,
                        options=[ft.DropdownOption(key=k, text=v) for k, v in modes.items()]))
        if create:
            controls.append(ft.TextField(label=tr("Motion name", "新动作名", "モーション名"), value=name, dense=True,
                                         on_change=lambda e: set_name(e.control.value or "")))
        if keys:
            controls.append(ft.Dropdown(width=width, dense=True, value=key, menu_height=300, editable=True, enable_filter=True,
                            on_select=select, label=tr("Mouth parameter", "口型参数", "口のパラメーター"),
                            options=[ft.DropdownOption(key=i, text=i if i == title else f"{title}  ·  {i}") for i, title in doc.names.items()]))
        controls.append(ft.Row(spacing=Space.XS, controls=[
            field("offset", tr("Offset ±s", "偏移 ±秒", "開始 ±秒")),
            ft.TextButton(tr("Start", "开头", "先頭"), on_click=lambda _e: update("offset", "0")),
            ft.TextButton(tr("Playhead", "播放头", "再生位置"), on_click=lambda _e: update("offset", f"{store.time:.9g}"))]))
        if keys:
            controls.extend([
                ft.Row(spacing=Space.XS, controls=[field("closed", tr("Closed", "闭口", "閉"), str(closed_default)),
                       field("opened", tr("Open", "张口", "開"), str(b)), field("fps", "FPS (1–60)")]),
                ft.Row(spacing=Space.XS, controls=[field("gain", tr("Gain", "增益", "感度")), field("gate", tr("Gate", "门限", "しきい値"))]),
                ft.Row(spacing=Space.XS, controls=[field("smooth_ms", tr("Smooth (ms)", "平滑 (ms)", "平滑化 (ms)")),
                       field("tolerance", tr("Tolerance", "精简容差", "許容差"))])])
        try:
            settings = voice.Settings(**{k: float(values[k]) for k in initial}) if keys else voice.Settings(offset=float(values["offset"]))
            settings.validate(audio)
            if keys:
                closed, opened = float(values.get("closed", closed_default)), float(values.get("opened", b))
                if not info or not (a <= closed <= b and a <= opened <= b):
                    raise ValueError
                points = voice.samples(audio, settings)
        except (ValueError, OverflowError):
            problem = tr(f"Check values ({a:g}–{b:g}), offset, FPS, gain (0–5), gate (0–<1), smoothing (0–500), tolerance (0–0.25).",
                         f"请检查参数 ({a:g}～{b:g})、偏移、帧率、增益 (0～5)、门限 (0 至小于 1)、平滑 (0～500) 和容差 (0～0.25)。",
                         f"値 ({a:g}～{b:g})、開始、FPS、感度 (0～5)、しきい値 (0 以上 1 未満)、平滑化 (0～500)、許容差 (0～0.25) を確認してください。")
        if not problem:
            end = audio.duration + settings.offset
            count = len(points)
            touches = 0
            if not create and keys:
                touches = sum(settings.offset - 1e-6 <= f["time"] <= end + 1e-6 for f in session.keyframes(old, key))
            conflict = bool(touches or (not create and bind and current))

            def inspect(t, fraction):
                if active() and doc.player:
                    pose = doc.pose("" if create else old, t)
                    pose[key] = closed + (opened - closed) * fraction
                    doc.player.set_pose(pose)
                    set_position(t)

            detail = f"{audio.filename} · {end:.3f} s"
            if keys:
                detail += " · " + tr(f"{count} keys · click to inspect", f"{count} 帧 · 点击波形查看姿态", f"{count} キー · クリックで確認")
            controls.extend([note(shell, detail), _graph(shell, audio, points, settings.offset, width, inspect, position)])
        if keys:
            controls.append(ft.Checkbox(label=tr("Attach aligned WAV to the motion", "为动作绑定对齐后的 WAV", "同期した WAV をモーションに追加"),
                            value=attach, on_change=lambda e: (reset(), set_attach(bool(e.control.value)))))
        if conflict:
            message = tr(f"Replace {touches} existing keys", f"覆盖区间内 {touches} 个已有键", f"範囲の {touches} キーを上書き")
            if bind and current:
                message += " + " + tr("replace sound", "替换原配音", "元の音声を置換")
            controls.append(ft.Checkbox(label=message, value=overwrite, on_change=lambda e: set_overwrite(bool(e.control.value))))

    def apply(_e):
        if not active() or problem or not settings or pending:
            return
        try:
            doc.lip_sync(audio, settings, name.strip() if create else old, key if keys else "", closed, opened,
                         create=create, attach=bind, replace=overwrite)
        except REFUSED as exc:
            report(str(exc))
            return
        shell.dismiss_dialog()

    if problem or error:
        controls.append(ft.Text(problem or error, color=palette_for(shell.page).danger.fg))
    controls.append(ft.Row(alignment=ft.MainAxisAlignment.END, wrap=True, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog()),
        ft.FilledButton(tr("Apply", "应用", "適用"), on_click=apply,
                        disabled=bool(not audio or pending or problem or (conflict and not overwrite) or (create and not name.strip())))]))
    if audio:
        return stage_form(shell, shell.editor.player, width, controls, height=634)
    return ft.Column(width=width, tight=True, spacing=Space.SM, controls=controls)


def show_voice(shell):
    store = shell.editor
    doc = store.doc
    if not doc or store.state.busy:
        return
    store.pause()
    shell.page.show_dialog(stage_dialog(shell,
        modal=True, scrollable=True,
        title=ft.Text(tr("Voice and lip sync", "配音与口型", "音声とリップシンク")),
        content=component_content(VoiceEditor, doc, store.state.animation, store.state.revision),
        on_dismiss=lambda _e: store.show_pose() if store.doc is doc else None))
