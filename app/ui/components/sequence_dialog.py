"""Edit Spine 4.1+ sequence keys without changing the source atlas."""
from __future__ import annotations

import io

import flet as ft

from ...i18n import tr
from ...studio.spine_sequence import frame_at
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note, text_input
from .slot_dialog import Trial
from .stage_panel import stage_dialog, stage_form


class SequenceTrial(Trial):
    def __init__(self, store, binding):
        super().__init__(store, binding.ref.slot)
        self.binding = binding
        self.keys = binding.keys(self.doc.session, self.animation)
        self.paths = {r["name"]: r for r in self.doc.session.atlas_regions()}
        self.cache = {}

    def thumb(self, path):
        if path not in self.paths:
            return None
        if path not in self.cache:
            if len(self.cache) >= 24:
                self.cache.pop(next(iter(self.cache)))
            buf = io.BytesIO()
            image = self.doc.region_image(self.paths[path])
            image.thumbnail((300, 160))
            image.save(buf, "PNG")
            self.cache[path] = buf.getvalue()
        return self.cache[path]

    def settings(self, t):
        row = next((k for k in self.keys if abs(k["time"] - t) < 1e-6), None)
        if row is not None:
            return row["mode"], row["index"], str(row["delay"])
        i = frame_at(self.binding.spec, self.keys, t, self.doc.session.project.version)
        return "hold", i, "0.1"


@ft.component
def SequencePanel(trial):
    shell = use_shell()
    store, palette = shell.editor, palette_for(shell.page)
    doc, animation, binding = trial.doc, trial.animation, trial.binding
    if store.doc is not doc or store.state.revision != trial.revision or store.state.animation != animation:
        return ft.Container()
    modes = {"hold": tr("Hold", "保持单帧", "固定"),
             "once": tr("Once", "播放一次", "一度だけ"), "loop": tr("Loop", "循环", "ループ"),
             "pingpong": tr("Ping-pong", "往返", "往復"), "onceReverse": tr("Reverse", "倒放一次", "逆再生"),
             "loopReverse": tr("Reverse loop", "倒放循环", "逆ループ"),
             "pingpongReverse": tr("Reverse ping-pong", "反向往返", "逆往復")}
    spec, keys = binding.spec, trial.keys
    width = shell.state.layout.dialog_width(390)
    t, set_time = ft.use_state(store.time)
    (mode, index, delay), change = ft.use_state(trial.settings(t))
    error, report = ft.use_state("")
    if animation:
        shown = frame_at(spec, [{"mode": mode, "index": index, "time": t, "delay": 1.}], t, doc.session.project.version)
    else:
        shown = index
    path = spec.path(shown)

    def jump(seconds):
        trial.restore(store)
        store.locate(seconds)
        set_time(seconds)
        change(trial.settings(seconds))
        report("")

    def execute(*, preview=False, remove=False):
        if store.doc is not doc or store.state.revision != trial.revision or store.state.animation != animation:
            return
        try:
            seconds = float(delay) if animation and mode != "hold" and not remove else 0.
            operation = binding.change(doc.session, animation, t, index, mode=mode, delay=seconds, remove=remove)
            if preview:
                trial.previewed = True
                doc.preview_slot(operation)
                report("")
            else:
                operation.commit(doc.session)
                trial.previewed = False
                store.changed()
                shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))

    def choose(new_mode):
        change((new_mode, shown if new_mode == "hold" else index, "0.1" if delay in ("0", "0.0") else delay))

    def dismiss(_event):
        trial.restore(store)
        shell.dismiss_dialog()

    body = [ft.Text(f"{binding.ref.slot}  /  {binding.ref.name}", max_lines=2, style=text_style(TYPE.label))]
    if not binding.existing:
        body.append(note(shell, tr("Use adjacent atlas images as a sequence. Other motions retain this attachment’s setup image.",
                                   "将图集中连续编号的图片用作序列，其他动作保留这一附件的初始帧。",
                                   "連番画像を使用します。他のモーションのセットアップ画像は変わりません。")))
    thumb = trial.thumb(path)
    body.extend([ft.Container(bgcolor=palette.lowest, height=96, border_radius=Radius.CONTROL,
                              alignment=ft.Alignment.CENTER, content=ft.Image(src=thumb, fit=ft.BoxFit.CONTAIN) if thumb else None),
                 ft.Text(f"{shown + 1} / {spec.count}    {path}", max_lines=2, style=text_style(TYPE.label)),
                 ft.Slider(max=max(1, spec.count - 1), divisions=max(1, spec.count - 1), min=0,
                           value=min(index, spec.count - 1), disabled=spec.count == 1, height=28,
                           on_change=lambda e: change((mode, int(e.control.value), delay)))])
    if animation:
        body.extend([
            ft.Dropdown(label=tr("Mode", "播放方式", "再生モード"), key=f"mode:{mode}", value=mode, dense=True,
                        options=[ft.DropdownOption(key=k, text=v) for k, v in modes.items()],
                        on_select=lambda e: choose(e.control.value)),
            ft.Row(controls=[
                text_input(shell, tr("Delay (s)", "帧间隔（秒）", "間隔（秒）"), delay, key=f"delay:{t}:{mode}",
                           width=144, disabled=mode == "hold", on_change=lambda v: change((mode, index, v))),
                ft.Text(f"{t:.3f} s", style=text_style(TYPE.body))]),
            ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=[
                ft.Chip(label=f'{k["time"]:.3f}', selected=abs(k["time"] - t) < 1e-6, show_checkmark=False,
                        on_select=lambda _e, seconds=k["time"]: jump(seconds)) for k in keys])])
        if any(abs(k["time"] - t) < 1e-6 for k in keys):
            body.append(ft.TextButton(tr("Delete key", "删除当前关键帧", "キーを削除"),
                                      icon=AppIcon.DELETE_KEY, on_click=lambda _e: execute(remove=True)))
    if error:
        body.append(ft.Text(error, color=palette.danger.fg))
    body.append(ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=dismiss),
        ft.TextButton(tr("Try", "试用", "試す"), on_click=lambda _e: execute(preview=True)),
        ft.FilledButton(tr("Key", "写入帧", "キー追加") if animation else tr("Set default", "设为初始帧", "初期設定"),
                        on_click=lambda _e: execute())]))
    return stage_form(shell, doc.player, width, body)


def show_sequence(shell, slot):
    store = shell.editor
    if store.state.busy or not store.doc or not (binding := store.doc.sequence(slot)):
        return
    store.pause()
    try:
        trial = SequenceTrial(store, binding)
    except REFUSED as exc:
        store.refused(str(exc))
        return
    shell.page.show_dialog(stage_dialog(shell, modal=True,
                           title=ft.Text(tr("Image sequence", "序列帧", "画像シーケンス")),
                           on_dismiss=lambda _e: trial.restore(store), content=component_content(SequencePanel, trial)))
