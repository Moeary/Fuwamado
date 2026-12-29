"""Frame-accurate marks for the viewer and non-destructive takes for both editors."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

import flet as ft

from ...core import voice
from ...core.animation_render import safe_name
from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation.playback import clip, restore_range
from ..services.dialogs import component_content
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Space
from .form import choice, note, scroll_form


@dataclass(frozen=True)
class _Draft:
    span: tuple[float, float]
    fps: float
    frames: bool = False
    low: str | None = None
    high: str | None = None

    def label(self, index):
        text = self.high if index else self.low
        value = self.span[index] * (self.fps if self.frames else 1.)
        return text if text is not None else f"{value:.9f}".rstrip("0").rstrip(".")

    def parse(self, duration):
        # Do not round untouched values when changing units or moving one boundary.
        factor = self.fps if self.frames else 1.
        try:
            low = self.span[0] if self.low is None else float(self.low) / factor
            high = self.span[1] if self.high is None else float(self.high) / factor
        except ValueError:
            return None
        return restore_range((low, high), duration)

    def select(self, span):
        return replace(self, span=span, low=None, high=None)


class _Range:
    def __init__(self, store):
        self.store, self.player = store, store.player
        self.editor = store is store.shell.editor
        self.doc = store.doc if self.editor else None
        self.action = store.state.animation if self.editor else store.state.action
        self.duration = store.duration if self.editor else self.player.duration
        self.fps = store.frame_rate
        self.position = min(self.duration, max(0., store.time if self.editor else store.playhead))
        self.span = clip(store.state.play_range, self.duration)
        self.playing = store.state.playing if self.editor else not self.player.paused
        self.closed = self.pending = False
        self.name = self.sound = ""
        if self.doc:
            taken = set(self.doc.animations())
            if store.state.kind == LIVE2D:
                taken.update(self.doc.session.original_document["FileReferences"].get("Motions", {}))
                self.sound = self.doc.session.sound(self.action)
            base = safe_name(self.action)[:110] + "_clip"
            self.name = base
            number = 1
            while self.name in taken:
                number += 1
                self.name = f"{base}_{number}"
        if self.playing:
            if self.editor:
                store.pause()
            else:
                self.player.pause()
                store.state.paused = True

    def current(self):
        store = self.store
        if self.closed or not store.seekable:
            return False
        if self.editor:
            return (self.doc is store.doc and self.action == store.state.animation and not store.state.busy
                    and self.duration == store.duration)
        return self.player is store.player and self.action == store.state.action and not self.player.state.get("return_to")

    def close(self):
        if self.playing and self.current():
            if self.editor:
                if not self.store.state.playing:
                    self.store.toggle_play()
            else:
                self.player.resume()
                self.store.state.paused = False
        self.closed = True


def show_range(store, *, extract=False):
    if not store.seekable:
        return
    if store is store.shell.editor and store.state.busy:
        return
    if store is store.shell.viewer and store.player.state.get("return_to"):
        store.shell.notify("info", tr("Finish the current reaction first.", "请等待当前交互动作结束。", "反応が終わるまでお待ちください。"))
        return
    task = _Range(store)
    title = tr("Trim a copy", "提取为新动作", "切り出して複製") if extract else tr("Set an exact range", "精确选段", "範囲を指定")
    store.shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title),
        content=component_content(RangeEditor, task, extract), on_dismiss=lambda _e: task.close()))


@ft.component
def RangeEditor(task, extract):
    store, shell = task.store, task.store.shell
    draft, set_draft = ft.use_state(_Draft(task.span, task.fps))
    copy, set_copy = ft.use_state(extract and task.editor)
    name, set_name = ft.use_state(task.name)
    audio, set_audio = ft.use_state(bool(task.sound))
    match, set_match = ft.use_state(True)
    busy, set_busy = ft.use_state(False)
    problem, set_problem = ft.use_state("")
    total = task.duration
    span = draft.parse(total)
    current = span or draft.span
    units = tr("Frames", "帧", "フレーム") if draft.frames else tr("Seconds", "秒", "秒")

    def select(a, b):
        set_problem("")
        set_draft(draft.select((a, b)))

    def change_unit(value):
        if span:
            set_draft(replace(draft.select(span), frames=value))

    def cancel(_e):
        if not task.pending:
            task.close()
            shell.dismiss_dialog()

    async def apply(_e):
        if not span or task.pending or not task.current():
            return
        task.pending = True
        set_busy(True)
        try:
            if copy:
                data = None
                if task.sound and audio:
                    data = await asyncio.to_thread(lambda: voice.read(task.sound).clip(*span))
                if task.current():
                    store.extract_motion(name.strip(), *span, sound=data, match_runtime=match)
            else:
                store.set_range(*span)
            if not task.closed:
                task.close()
                shell.dismiss_dialog()
        except REFUSED as exc:
            set_problem(str(exc))
        finally:
            task.pending = False
            if not task.closed:
                set_busy(False)

    def entry(index):
        key = "high" if index else "low"
        label = tr("Out", "终点", "終了") if index else tr("In", "起点", "開始")
        return ft.TextField(key=f"range-{key}", label=f"{label} ({units})", dense=True,
                            expand=True, value=draft.label(index), disabled=busy,
                            on_change=lambda e: set_draft(replace(draft, **{key: e.control.value or ""})))

    controls = [
        ft.Row(wrap=True, alignment=ft.MainAxisAlignment.SPACE_BETWEEN, controls=[
            choice(draft.frames, {False: tr("Seconds", "秒", "秒"), True: tr("Frames", "帧", "コマ")},
                   change_unit, disabled=not span or busy),
            note(shell, f"{total:.5g} s  ·  {task.fps:g} fps")]),
        ft.RangeSlider(key="range-slider", min=0., max=total, start_value=current[0], end_value=current[1],
                       disabled=busy, on_change=lambda e: select(e.control.start_value, e.control.end_value)),
        ft.Row(controls=[entry(0), entry(1)]),
        ft.Row(wrap=True, spacing=0, controls=[
            ft.TextButton(tr("In here", "起点取当前帧", "現在位置を開始に"), disabled=busy or current[1] - task.position < .01,
                          on_click=lambda _e: select(task.position, current[1])),
            ft.TextButton(tr("Out here", "终点取当前帧", "現在位置を終了に"), disabled=busy or task.position - current[0] < .01,
                          on_click=lambda _e: select(current[0], task.position)),
            ft.TextButton(tr("Snap", "对齐整帧", "フレームに合わせる"), disabled=busy or not span,
                          on_click=lambda _e: select(*(min(total, round(t * task.fps) / task.fps) for t in current))),
            ft.TextButton(tr("Full", "完整动作", "全体"), disabled=busy, on_click=lambda _e: select(0., total))])]
    if span:
        length = span[1] - span[0]
        controls.append(note(shell, tr(f"{length:.5g} s  ·  {length * task.fps:.6g} frame intervals",
                                      f"选段 {length:.5g} 秒  ·  {length * task.fps:.6g} 帧",
                                      f"{length:.5g} 秒  ·  {length * task.fps:.6g} フレーム")))
    else:
        problem = tr("Select at least 0.01 s within the motion.", "请在动作内选择不少于 0.01 秒的区间。",
                     "モーション内で 0.01 秒以上を指定してください。")
    if task.editor:
        controls.append(ft.Checkbox(key="range-copy", value=copy, disabled=busy, on_change=lambda e: set_copy(e.control.value),
                        label=tr("Extract a copy and keep the source", "提取为新动作，保留原动作", "元を残して切り出す")))
    if copy:
        controls.append(ft.TextField(key="range-name", value=name, dense=True, disabled=busy, on_change=lambda e: set_name(e.control.value),
                                    label=tr("New motion name", "新动作名称", "新しいモーション名")))
        if task.sound:
            controls.append(ft.Checkbox(value=audio, disabled=busy, on_change=lambda e: set_audio(e.control.value),
                            label=tr("Trim the attached audio too", "同步裁剪绑定的声音", "音声も切り出す")))
        if store.state.kind != LIVE2D:
            controls.append(ft.Checkbox(value=match, disabled=busy, on_change=lambda e: set_match(e.control.value),
                            label=tr("Match playback at cuts with extra keys", "切点附近补帧，贴合原播放效果", "境界を補間し再生に合わせる")))
    if problem:
        controls.append(ft.Text(problem, color=palette_for(shell.page).danger.fg, selectable=True))
    controls.append(ft.Row(wrap=shell.state.layout.dialog_width(486) < 230, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), disabled=busy, on_click=cancel),
        ft.FilledButton(tr("Extract", "提取", "切り出す") if copy else tr("Set range", "设为区间", "範囲を設定"),
                        key="range-apply", disabled=busy or not span or (copy and not name.strip()), on_click=apply)]))
    height = (404 if copy else 308 if task.editor else 264) + (50 if shell.state.layout.compact else 0)
    return scroll_form(shell, shell.state.layout.dialog_width(486), controls, height=height, spacing=Space.SM)
