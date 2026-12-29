"""Review a gesture, audition a sample, and confirm before replacing existing motion keys."""
from __future__ import annotations

import flet as ft
import flet.canvas as cv

from ...i18n import tr
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note
from .stage_panel import stage_dialog, stage_form


def _plot(shell, width, updates, start, end, position, play):
    palette = palette_for(shell.page)
    colors = palette.primary, palette.warning.fg, palette.success.fg, palette.info.fg
    shapes = []
    w, h = max(100., width - 20), 96
    index = 0

    def x(t):
        return 4 + (w - 8) * (t - start) / (end - start)

    for track, frames in updates:
        for channel in track.channels:
            color = colors[index % len(colors)]
            index += 1
            values = [f[channel] for f in frames]
            low, high = min(values), max(values)
            factor = (h - 16) / (high - low) if low != high else 0.
            line = []
            for i, f in enumerate(frames):
                y = h - 8 - (f[channel] - low) * factor if factor else h / 2
                line.append((cv.Path.LineTo if i else cv.Path.MoveTo)(x(f["time"]), y))
            shapes.append(cv.Path(line, paint=ft.Paint(color=color, stroke_width=1.8, style=ft.PaintingStyle.STROKE)))
    if position is not None:
        shapes.append(cv.Line(x(position), 1, x(position), h, paint=ft.Paint(color=palette.danger.fg)))

    def seek(event):
        fraction = max(0., min(1., (event.local_position.x - 4) / (w - 8)))
        play(start + fraction * (end - start))

    return ft.GestureDetector(key="record-graph", on_tap_up=seek, on_pan_update=seek, drag_interval=40,
                              mouse_cursor=ft.MouseCursor.CLICK, content=ft.Container(
        width=w, height=h, bgcolor=palette.lowest, border_radius=Radius.CONTROL, content=cv.Canvas(shapes)))


@ft.component
def Recording(take, lanes):
    shell = use_shell()
    palette = palette_for(shell.page)
    width = shell.state.layout.dialog_width(450)
    selected, select = ft.use_state(tuple(range(len(lanes))))
    smoothing, smooth = ft.use_state(1)
    tolerance, reduce = ft.use_state(.002)
    recover, return_to_motion = ft.use_state(True)
    replace, allow = ft.use_state(False)
    position, locate = ft.use_state(None)
    error, report = ft.use_state("")
    start, end = lanes[0].start, lanes[0].end
    conflicts = sum(lanes[i].overlaps for i in selected)
    problem = error
    try:
        updates = [(lanes[i].track, lanes[i].keys(smoothing, tolerance)) for i in selected]
    except REFUSED as exc:
        updates = []
        problem = str(exc)

    def clear():
        report("")
        locate(None)
        take.restore()

    def toggle(index):
        clear()
        allow(False)
        select(tuple(sorted(set(selected) ^ {index})))

    def audition(seconds):
        if updates:
            try:
                take.inspect(updates, seconds)
                locate(seconds)
            except REFUSED as exc:
                report(str(exc))

    def save(_event):
        try:
            frames = [(track, lanes[i].merge(keys, take.store.duration, take.fps, replace=replace, recover=recover))
                      for i, (track, keys) in zip(selected, updates, strict=True)]
            take.apply(frames)
            shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))

    def cancel(_event):
        take.restore()
        shell.dismiss_dialog()

    def options(label, values, chosen, setter, name):
        def change(e):
            clear()
            setter(next(v for v in values if str(v) == e.control.value))
        return ft.Dropdown(key=name, label=label, width=max(102., (width - 25) / 2), dense=True,
                           value=str(chosen), on_select=change,
                           options=[ft.DropdownOption(key=str(v), text=text) for v, text in values.items()])

    count = sum(len(keys) for _, keys in updates)
    body = [
        ft.Text(f"{start:.3f} – {end:.3f} s · {take.fps:g} fps · " +
                tr(f"{count} keys", f"{count} 帧", f"{count} キー"), style=text_style(TYPE.label)),
        _plot(shell, width, updates, start, end, position, audition),
        note(shell, tr("Click or drag the graph to check the pose.", "点按或拖动曲线可在舞台试姿。", "グラフをドラッグして試します。")),
        ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
            options(tr("Smooth ±", "平滑半径", "平滑化 ±"), {v: f"{v} f" for v in (0, 1, 2, 4, 8)}, smoothing, smooth, "smooth"),
            options(tr("Tolerance", "简化误差", "許容誤差"), {v: f"{100 * v:g} %" for v in (0., .002, .005, .01, .025, .05)},
                    tolerance, reduce, "tolerance")]),
        *[ft.Checkbox(label=lane.track.label, key=f"record-lane:{i}", value=i in selected,
                      on_change=lambda _e, index=i: toggle(index)) for i, lane in enumerate(lanes)],
        ft.Checkbox(label=tr("Rejoin the original motion in one frame", "前后各用一帧衔接原动作", "前後 1 コマで元の動作に戻す"),
                    value=recover, on_change=lambda _e: return_to_motion(not recover))]
    if conflicts:
        body.append(ft.Checkbox(key="record-replace", value=replace, on_change=lambda _e: allow(not replace),
                     label=tr(f"Replace {conflicts} keys in this interval", f"允许替换区间内的 {conflicts} 个原关键帧",
                              f"区間内の既存キー {conflicts} 個を置き換える")))
    if problem:
        body.append(ft.Text(problem, color=palette.danger.fg))
    body.append(ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=cancel),
        ft.FilledButton(tr("Apply take", "写入录制", "記録を適用"), key="record-apply",
                        disabled=not updates or (not replace and conflicts > 0), on_click=save)]))
    return stage_form(shell, shell.editor.player, width, body, height=540)


def review(shell, take, lanes):
    shell.page.show_dialog(stage_dialog(shell, title=ft.Text(tr("Review take", "检查录制", "記録の確認")),
                           modal=True, on_dismiss=lambda _e: take.restore(), content=component_content(Recording, take, lanes)))
