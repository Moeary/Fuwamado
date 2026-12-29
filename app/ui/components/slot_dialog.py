"""Preview and key Spine slot colors on a detached skeleton."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ...presentation import curves
from ...presentation import slot_colors as paint
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note
from .stage_panel import stage_dialog, stage_form


class Trial:
    def __init__(self, store, slot):
        self.doc, self.slot = store.doc, slot
        self.animation = store.state.animation
        self.revision = store.state.revision
        self.previewed = False

    def restore(self, store):
        if self.previewed and store.doc is self.doc and store.state.revision == self.revision:
            self.doc.preview_slot()
        self.previewed = False


@ft.component
def SlotColor(trial):
    shell = use_shell()
    store, palette = shell.editor, palette_for(shell.page)
    slot, anim, doc = trial.slot, trial.animation, trial.doc
    if store.doc is not doc or store.state.animation != anim or store.state.revision != trial.revision:
        return ft.Container()
    session = doc.session
    tracks = paint.tracks(session, slot, anim)
    seconds, set_time = ft.use_state(store.time)
    value = paint.values_at(session, slot, anim, seconds)
    rgba, set_rgba = ft.use_state(paint.color(value))
    dark, set_dark = ft.use_state(paint.color(value, paint.DARK))
    two = any(k in ("rgba2", "rgb2", "twoColor") for k in tracks) or (
        "dark" in session.slot(slot) and not any(k in ("rgba", "rgb", "color") for k in tracks))
    mode, set_mode = ft.use_state("rgba")
    interpolation, set_interpolation = ft.use_state("")
    error, report = ft.use_state("")
    modes = {"rgba": "RGBA", "rgb": "RGB", "alpha": tr("Opacity", "透明度", "不透明度")}
    styles = {"": tr("Keep curve", "沿用曲线", "カーブを保持"), curves.LINEAR: tr("Linear", "线性", "リニア"),
              curves.STEPPED: tr("Hold", "阶梯", "ステップ"), curves.BEZIER: tr("Ease", "缓入缓出", "イーズ")}
    width = shell.state.layout.dialog_width(418)
    try:
        current = paint.parts(rgba)
        if two:
            paint.parts(dark, paint.DARK)
        valid = True
    except REFUSED:
        current, valid = value, False

    def build():
        return paint.key(session, slot, anim, seconds, rgba, mode=mode, interpolation=interpolation,
                         dark=dark if two and mode != "alpha" else None)

    def execute(*, preview=False, delete=None):
        if store.doc is not doc or store.state.revision != trial.revision:
            return
        try:
            operation = paint.remove(session, slot, anim, *delete) if delete else build()
            if preview:
                doc.preview_slot(operation)
                trial.previewed = True
                report("")
            else:
                operation.commit(session)
                trial.previewed = False
                store.changed()
                shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))

    def cancel(_event):
        trial.restore(store)
        shell.dismiss_dialog()

    def jump(time):
        trial.restore(store)
        store.locate(time)
        values = paint.values_at(session, slot, anim, time)
        set_rgba(paint.color(values))
        set_dark(paint.color(values, paint.DARK))
        set_time(time)

    def mark(channel, t):
        return ft.Chip(label=f"{channel}  {t:g}s", selected=abs(seconds - t) < curves.SAME_TIME, show_checkmark=False,
                       on_select=lambda _e: jump(t), on_delete=lambda _e: execute(delete=(channel, t)))

    def slider(key):
        number = max(0, min(255, round(current[key] * 255)))
        return ft.Row(spacing=Space.XS, controls=[
            ft.Text(key.upper(), width=16, style=text_style(TYPE.label)),
            ft.Slider(expand=True, value=number, min=0, max=255, divisions=255, height=25, padding=0,
                      disabled=key not in paint.FIELDS[mode],
                      on_change=lambda e: set_rgba(paint.color({**current, key: e.control.value / 255}))),
            ft.Text(f"{number}" if key != "a" else f"{number / 255:.0%}", width=44, text_align=ft.TextAlign.RIGHT)])

    def choices(options, selected, callback):
        return ft.Dropdown(width=min(176, width), dense=True, value=selected or "-",
                           options=[ft.DropdownOption(key=k or "-", text=v) for k, v in options.items()],
                           on_select=lambda e: callback("" if e.control.value == "-" else e.control.value))

    color = paint.color(current)
    keys = sorted((row.get("time", 0), channel) for channel, frames in tracks.items() for row in frames)
    return stage_form(shell, doc.player, width, [
        ft.Text(f"{slot} · {anim} · {seconds:g}s" if anim else slot + " · " + tr("Setup pose", "初始姿态", "セットアップポーズ"),
                max_lines=2, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label)),
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            ft.Container(bgcolor="#" + color[-2:] + color[:6], border_radius=Radius.CONTROL, width=42, height=42,
                         border=ft.Border.all(1, palette.outline_variant)),
            ft.TextField(value=rgba, label="RRGGBBAA", width=145, dense=True, on_change=lambda e: set_rgba(e.control.value or "")),
            *([ft.TextField(value=dark, label=tr("Dark RGB", "暗部 RGB", "暗色 RGB"), width=128, dense=True,
                            on_change=lambda e: set_dark(e.control.value or ""))] if two else []),
            ft.IconButton(AppIcon.REPLAY, tooltip=tr("White", "纯白", "白"), on_click=lambda _e: set_rgba("ffffffff"))]),
        *(slider(k) for k in paint.RGBA),
        ft.Row(wrap=True, controls=[choices(modes, mode, set_mode), *([choices(styles, interpolation, set_interpolation)] if anim else [])]),
        *([ft.Row(scroll=ft.ScrollMode.AUTO, spacing=Space.XS, controls=[mark(c, t) for t, c in keys])] if keys else []),
        ft.Text(error, color=palette.danger.fg) if error else note(shell, tr(
            "Use eight hexadecimal digits including opacity. Select a chip to visit that key.",
            "使用含透明度的八位十六进制色值。点击时间标签可定位该帧。", "不透明度を含む 8 桁のカラー値を入力します。キーの選択で移動します。")),
        ft.Row(wrap=True, spacing=Space.XS, alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Preview", "试用", "プレビュー"), disabled=not valid, on_click=lambda _e: execute(preview=True)),
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=cancel),
            ft.FilledButton(tr("Key", "写入关键帧", "キーを追加") if anim else tr("Apply", "应用", "適用"),
                            disabled=not valid, on_click=lambda _e: execute())])])


def show_color(shell, slot):
    store = shell.editor
    if not store.doc or store.state.busy:
        return
    store.pause()
    trial = Trial(store, slot)
    try:
        paint.values_at(store.doc.session, slot, store.state.animation, store.time)
    except REFUSED as exc:
        store.refused(str(exc))
        return
    shell.page.show_dialog(stage_dialog(shell, modal=True,
                           title=ft.Text(tr("Slot color", "插槽颜色与透明度", "スロットの色と不透明度")),
                           on_dismiss=lambda _e: trial.restore(store), content=component_content(SlotColor, trial)))
