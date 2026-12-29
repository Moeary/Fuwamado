"""Map selected numeric channels, try a source time on the target rig, then import once."""
from __future__ import annotations

import asyncio
from bisect import bisect_left
from dataclasses import replace
from pathlib import Path

import flet as ft
import flet.canvas as cv

from ...core.animation_render import safe_name
from ...core.pose_library import Pose
from ...i18n import tr
from ...presentation import retarget
from ...presentation.pose_apply import REST
from ..icons import AppIcon
from ..services import pickers
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..stores.pose_library import Trial
from ..theme import palette_for
from ..tokens import Radius, Space
from .form import note, number_input, scroll_form, text_input
from .pose_library import Preview


class MappingTrial(Trial):
    def __init__(self, store, clip, *, table=False):
        super().__init__(store, setup=True)
        self.clip = clip
        self.signals = clip.signals if table else retarget.source(clip)
        self.samples = next(iter(self.signals.values())).times if table else None
        self.table = table
        self.tolerance = clip.options.tolerance if table else 0.
        self.rig = retarget.Rig.read(self.session)
        self.initial = clip.suggested(self.rig) if table else retarget.matching(self.signals, self.rig)
        self.targets = tuple(dict.fromkeys(key.name for key in self.rig.targets))
        if not self.targets:
            raise ValueError(tr("No target channels.", "当前模型没有可映射的通道。", "出力先がありません。"))

    def goal(self, links, time):
        output = {}
        for key, link in links.items():
            row = output.setdefault(link.target.name, [0.] if self.live else list(REST))
            i = 0 if self.live else retarget.FIELDS.index(link.target.axis)
            row[i] = link.map(self.signals[key].at(time), self.rig.targets[link.target])
        return Pose("", tuple((k, tuple(row)) for k, row in output.items()))


def _axis(key):
    return {"rotation": tr("Rotation °", "旋转 °", "回転 °"), "x": tr("Move X", "平移 X", "移動 X"),
            "y": tr("Move Y", "平移 Y", "移動 Y"), "scaleX": tr("Scale X", "缩放 X", "倍率 X"),
            "scaleY": tr("Scale Y", "缩放 Y", "倍率 Y"), "shearX": tr("Shear X", "斜切 X", "シアー X"),
            "shearY": tr("Shear Y", "斜切 Y", "シアー Y")}.get(key, key)


def _title(address):
    return address.name if address.axis == "Parameter" else address.name + " · " + _axis(address.axis)


@ft.component
def LinkSettings(trial, source, link, change, clock, report):
    shell = use_shell()
    signal = trial.signals[source]
    target = link.target
    limits = trial.rig.targets[target]
    low, high = signal.span

    def edit(**fields):
        try:
            change(replace(link, **fields).check())
        except REFUSED as exc:
            report(str(exc))

    def fit(_e):
        try:
            samples = [signal.at(t) for t in clock]
            change(link.fit(samples, limits))
        except REFUSED as exc:
            report(str(exc))

    span = f"{low:g} … {high:g}"
    return ft.Column(tight=True, spacing=Space.SM, controls=[
        *([] if trial.live else [
            ft.Dropdown(key=f"remap-axis-{target.axis}", value=target.axis, label=tr("Channel", "骨骼通道", "チャンネル"),
                        dense=True, menu_height=240, options=[ft.DropdownOption(key=axis, text=_axis(axis)) for axis in retarget.FIELDS],
                        on_select=lambda e: edit(target=replace(target, axis=e.control.value)))]),
        note(shell, tr("Source keys", "来源键值", "元の値") + " " + span +
             (f"   →   {limits[0]:g} … {limits[1]:g}" if limits else "")),
        ft.Row(wrap=True, spacing=Space.XS, controls=[
            number_input(shell, tr("Gain", "倍率", "倍率"), link.gain, lambda v: edit(gain=v), width=99, digits=6),
            number_input(shell, tr("Offset", "偏移", "オフセット"), link.bias, lambda v: edit(bias=v), width=99, digits=6),
            ft.IconButton(icon=AppIcon.MIRROR, tooltip=tr("Invert", "反向", "反転"),
                          on_click=lambda _e: change(link.invert(limits))),
            *([ft.IconButton(icon=AppIcon.FIT, tooltip=tr("Fit to target range", "将采样值铺满目标范围", "範囲を合わせる"),
                              on_click=fit)] if limits else [])])])


def plot(shell, signal, duration, width, t, scrub, clock):
    """A time-aligned view of the selected source after filtering, before clipping to a target."""
    w = max(92., width - 8)
    palette = palette_for(shell.page)
    low, high = signal.span
    count = min(220, int(w))
    h = 68
    points = []
    for i in range(count + 1):
        time = i / count * duration
        x = 4 + time * (w - 8) / duration
        y = h * .5 if low == high else h - 6 - (signal.at(time) - low) * (h - 12) / (high - low)
        points.append((cv.Path.LineTo if i else cv.Path.MoveTo)(x, y))
    cursor = 4 + t / duration * (w - 8)
    shapes = [
        cv.Path(points, paint=ft.Paint(color=palette.primary, stroke_width=1.75, style=ft.PaintingStyle.STROKE)),
        cv.Line(cursor, 1, cursor, h - 1, paint=ft.Paint(color=palette.danger.fg))]

    if len(clock) < 60:
        for stamp in clock:
            x = 4 + stamp / duration * (w - 8)
            y = h * .5 if low == high else h - 6 - (signal.at(stamp) - low) * (h - 12) / (high - low)
            shapes.append(cv.Circle(x, y, 2.2, paint=ft.Paint(color=palette.primary)))

    def seek(event):
        scrub(max(0., min(1., (event.local_position.x - 4) / (w - 8))) * duration)

    return ft.GestureDetector(key="remap-graph", on_tap_up=seek, on_pan_update=seek, drag_interval=32,
                              mouse_cursor=ft.MouseCursor.CLICK, content=ft.Container(
        width=w, height=h, bgcolor=palette.lowest, border_radius=Radius.CONTROL, content=cv.Canvas(shapes)))


@ft.component
def MappingEditor(trial, name, rename, back):
    shell = use_shell()
    width = shell.state.layout.dialog_width(710)
    wide = width > 590
    side = (width - 26) / 2 if wide else width - 12
    clip, rig, signals = trial.clip, trial.rig, trial.signals
    sources = tuple(signals)
    index, choose = ft.use_state(0)
    links, assign = ft.use_state(lambda: dict(trial.initial))
    fps, rate = ft.use_state(min(240., max(1., clip.settings.fps)))
    time, scrub = ft.use_state(0.)
    error, report = ft.use_state("")
    skipped, missing = ft.use_state(0)
    working, busy = ft.use_state(False)
    preserve, timestamps = ft.use_state(bool(trial.samples and len(trial.samples) <= retarget.MAX_FRAMES))
    samples = trial.samples if preserve else None
    source = sources[index]
    link = links.get(source)

    def bind(next_link):
        if next_link and any(k != source and v.target == next_link.target for k, v in links.items()):
            report(tr("Destination already in use.", "目标通道已经被其他轨道占用。", "出力先が重複しています。"))
            return
        result = dict(links)
        if next_link:
            result[source] = next_link
        else:
            result.pop(source, None)
        assign(result)
        report("")

    def select(value):
        choose(int(value))
        report("")

    def connect(value):
        if value == "-":
            bind(None)
        else:
            key = trial.targets[int(value)]
            axis = link.target.axis if link else "Parameter" if trial.live else (
                source.axis if source.axis in retarget.FIELDS else "rotation")
            target = retarget.Address(key, axis)
            if not trial.live:
                taken = {v.target for k, v in links.items() if k != source}
                if target in taken:
                    target = next((retarget.Address(key, a) for a in retarget.FIELDS if retarget.Address(key, a) not in taken), target)
            bind(replace(link, target=target) if link else retarget.Link(target))

    def match(_e):
        result = dict(links)
        taken = {v.target for v in links.values()}
        suggestions = trial.initial if trial.table else retarget.matching(signals, rig, normalize=True)
        for k, v in suggestions.items():
            if k not in result and v.target not in taken:
                result[k] = v
                taken.add(v.target)
        assign(result)
        report("")

    async def load(_e):
        try:
            paths = await pickers.pick_files(tr("Open mapping", "读取映射", "対応表を開く"), ["json"], multiple=False)
            if paths and trial.valid():
                saved, omitted = await asyncio.to_thread(retarget.load, Path(paths[0]), signals, rig)
                assign(saved)
                missing(omitted)
                report("")
        except REFUSED as exc:
            report(str(exc))

    async def save(_e):
        try:
            path = await shell._export_file(tr("Save mapping", "保存映射", "対応表を保存"), safe_name(name) + ".remap", ".json")
            if path:
                await asyncio.to_thread(retarget.save, path, links)
                await shell.saved(tr("Mapping saved", "映射已保存", "対応表を保存しました"), path)
        except REFUSED as exc:
            report(str(exc))

    async def apply(_e):
        if not trial.valid() or working:
            return
        busy(True)
        try:
            job = await asyncio.to_thread(retarget.transfer, clip, signals, rig, links, fps,
                                          tolerance=trial.tolerance, samples=samples)
            if trial.valid():
                trial.store.import_motions(((job, name.strip()),))
                shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))
        finally:
            busy(False)

    problem, clock = "", ()
    try:
        clock = retarget.schedule(clip.settings.duration, fps, samples)
        if len(links) * len(clock) > retarget.MAX_VALUES:
            raise ValueError("Maximum 1,000,000 samples.")
        t = min(clock, key=lambda v: abs(v - time))
        goal = trial.goal(links, t)
    except REFUSED as exc:
        goal, t, problem = Pose("", ()), 0., str(exc)

    target = str(trial.targets.index(link.target.name)) if link else "-"
    current = signals[source].at(t)
    mapped = ""
    if link and not problem:
        value = link.map(current, rig.targets[link.target])
        mapped = f"   →   {value:.4g}"
        if value != current * link.gain + link.bias:
            mapped += tr(" · clipped", " · 已限幅", " · 範囲内に制限")

    source_menu = ft.Dropdown(key=f"remap-source-{index}", value=str(index), label=tr("Source", "来源通道", "元チャンネル"),
                    width=side, dense=True, editable=True, enable_filter=True, menu_height=280,
                    options=[ft.DropdownOption(key=str(i), text=("✓  " if k in links else "") + _title(k)) for i, k in enumerate(sources)],
                    on_select=lambda e: select(e.control.value))
    target_menu = ft.Dropdown(key=f"remap-to-{index}-{target}", value=target, dense=True, width=side, editable=True, enable_filter=True,
                    label=(tr("Parameter", "目标参数", "出力パラメータ") if trial.live else tr("Bone", "目标骨骼", "出力ボーン")),
                    menu_height=280, options=[ft.DropdownOption(key="-", text=tr("Skip", "不导入", "スキップ")),
                        *(ft.DropdownOption(key=str(i), text=n) for i, n in enumerate(trial.targets))],
                    on_select=lambda e: connect(e.control.value))
    sample = bisect_left(clock, t)
    preview = ft.Column(tight=True, width=side, spacing=Space.XS, controls=[
        Preview(trial, goal, side),
        plot(shell, signals[source], clip.settings.duration, side, t, scrub, clock),
        ft.Row(spacing=0, controls=[
            ft.IconButton(AppIcon.PREVIOUS, key="remap-prev", disabled=not sample, on_click=lambda _e: scrub(clock[sample - 1])),
            ft.Slider(key="remap-time", min=0., max=clip.settings.duration, value=t, expand=True, padding=0,
                      on_change=lambda e: scrub(float(e.control.value))),
            ft.IconButton(AppIcon.NEXT, key="remap-next", disabled=sample + 1 >= len(clock),
                          on_click=lambda _e: scrub(clock[sample + 1])),
            ft.Text(f"{t:.3f} s")]),
        note(shell, f"{current:.4g}" + mapped)])
    columns = ft.Column(tight=True, width=side, controls=[source_menu, target_menu,
        *([LinkSettings(trial, source, link, bind, clock, report)] if link else [])])
    parts = [
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            text_input(shell, tr("Motion", "新动作名", "新しい名前"), name, width=min(side, 270), on_change=rename, key="remap-name"),
            number_input(shell, "FPS", fps, rate, width=84, disabled=preserve),
            note(shell, f"{clip.family} → {rig.kind}  ·  {clip.settings.duration:g} s")]),
        *([ft.Checkbox(value=preserve, key="remap-source-clock", disabled=working,
               label=tr("Preserve source times", "保留原采样时间", "元の時間を維持") + f"  ·  {len(trial.samples)}",
               on_change=lambda e: timestamps(bool(e.control.value)))] if trial.samples else []),
        *([ft.Row(vertical_alignment=ft.CrossAxisAlignment.START, controls=[preview, columns])] if wide else [preview, columns]),
        ft.Row(wrap=True, run_spacing=0, spacing=Space.XS, controls=[
            ft.TextButton(tr("Suggest links", "建议映射", "対応候補") if trial.table else
                          tr("Match names", "匹配同名", "同名を対応"), on_click=match),
            ft.TextButton(tr("Clear", "清空", "解除"), on_click=lambda _e: assign({})),
            ft.IconButton(icon=AppIcon.OPEN_FILE, tooltip=tr("Import map", "读取映射", "対応表を開く"), on_click=load),
            ft.IconButton(icon=AppIcon.SAVE, tooltip=tr("Save map", "保存映射", "対応表を保存"), disabled=not links, on_click=save)]),
        note(shell, tr(f"{len(links)} linked · {len(sources) - len(links)} skipped. Numeric channels only. Other tracks and events are excluded.",
                       f"映射 {len(links)} 条，跳过 {len(sources) - len(links)} 条。仅采样所选数值轨道，其他轨道和事件不会导入。",
                       f"対応 {len(links)} 件・スキップ {len(sources) - len(links)} 件。数値だけを取り込み、他のトラックやイベントは除外します。")),
        note(shell, tr("Linear keys. Output is limited to each target range.",
                       "生成线性关键帧，目标参数超限时自动截断。", "線形キーに変換し、パラメータの範囲内に制限します。") if trial.live else
             tr("Linear keys. Bone values are offsets from setup. Scale is a multiplier.",
                "生成线性关键帧，骨骼值相对初始姿态，缩放值为倍率。", "線形キーに変換。ボーンは初期値に対する差分、倍率は乗算です。"))]
    if skipped:
        parts.append(note(shell, tr(f"Ignored {skipped} unavailable links in the preset.", f"映射文件中有 {skipped} 条在此处不可用。",
                                    f"対応表の {skipped} 件を省略しました。")))
    if working:
        parts.append(ft.ProgressBar())
    if problem or error:
        parts.append(ft.Text(problem or error, color=palette_for(shell.page).danger.fg))
    parts.append(ft.Row(wrap=True, spacing=Space.XS, run_spacing=0, controls=[
        ft.TextButton(tr("Back", "返回", "戻る"), disabled=working, on_click=lambda _e: back()),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), disabled=working, on_click=lambda _e: shell.dismiss_dialog()),
        ft.FilledButton(tr("Import", "映射导入", "取り込む"), key="remap-apply",
                        disabled=not name.strip() or not links or bool(problem) or working, on_click=apply)]))
    return scroll_form(shell, width, parts, height=660, gutter=8)
