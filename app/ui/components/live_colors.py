"""Multiply and screen colors on the active Live2D model with a reversible on-stage preview."""
from __future__ import annotations

import asyncio
import math
from pathlib import Path

import flet as ft

from ...core import recipes
from ...core.animation_render import safe_name
from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation.live_colors import Draft, hex_color
from ...studio import live2d_colors as paint
from ..icons import AppIcon, StateIcon
from ..services import pickers
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import PICTURE_SWATCHES, Radius, Space
from .color_dialog import parse
from .form import choice, note, text_input
from .stage_panel import stage_dialog, stage_form


def title():
    return tr("Live2D colors", "Live2D 调色", "Live2D の配色")


class Trial:
    def __init__(self, store, editor):
        self.store, self.player = store, store.player
        self.doc = store.doc if editor else None
        self.name = store.state.animation if editor else ""
        self.revision = store.state.revision if editor else None
        self.closed = self.scrubbed = False
        self.original_time = store.time if editor else 0.
        self.context = self.doc.bake_context() if editor else None
        self.key = store.state.key if editor else None
        if editor:
            parts = [k["id"] for k in self.doc.parts]
            layers = [k["id"] for k in self.doc.drawables]
            base, tracks = self.doc.colors, self.doc.color_tracks(self.name)
            self.group = tuple(("layer", k) for k in self.doc.state.selection if k in layers)
        else:
            parts = list(self.player.info.get("parts") or ())
            layers = list(self.player.info.get("drawables") or ())
            base, tracks = store.colors, ()
            self.group = ()
        self.options = {"model": ("",), "part": tuple(parts), "layer": tuple(layers)}
        self.valid = {(k, name) for k, values in self.options.items() for name in values}
        self.draft = Draft(base, tracks, self.group or (paint.MODEL,), self.original_time, store.duration if editor else 0.)

    def active(self):
        return (not self.closed and self.player is self.store.player and
                (not self.doc or self.store.doc is self.doc and self.revision == self.store.state.revision
                 and self.store.state.animation == self.name))

    def preview(self, bypass=False):
        base = () if bypass else self.draft.base
        if self.doc:
            if self.draft.seconds != self.store.time:
                self.scrubbed = True
                self.store.locate(self.draft.seconds)
            self.doc.paint(base, () if bypass else self.draft.tracks, self.draft.seconds)
        else:
            self.player.set_palette(base, {} if bypass else self.store.color_tracks)

    def restore(self, _e=None):
        if self.active():
            if self.doc:
                if self.store.time != self.original_time:
                    self.store.locate(self.original_time)
                if self.scrubbed:
                    self.store.state.key = self.key
                    self.doc.restore_bake_context(self.context)
                    self.store.show_track()
                self.store.show_pose()
            else:
                self.player.set_palette(self.store.colors, self.store.color_tracks)
        self.closed = True

    def save(self):
        if not self.active():
            return
        self.preview()
        if self.doc:
            self.doc.save_colors(self.name, self.draft.base, self.draft.tracks)
            self.store.changed()
        else:
            self.store.set_colors(self.draft.base)
        self.closed = True
        self.store.shell.dismiss_dialog()


@ft.component
def PalettePanel(trial):
    shell = use_shell()
    draft, palette, layout = trial.draft, palette_for(shell.page), shell.state.layout
    width = layout.dialog_width(365)
    part, choose_part = ft.use_state("selected" if trial.group else "model")
    offset, focus = ft.use_state(0)
    revision, update = ft.use_state(0)
    error, report = ft.use_state("")
    bypass, hide = ft.use_state(False)
    if not trial.active():
        return ft.Container()

    def change(fn, *args, **kwargs):
        if not trial.active():
            return
        try:
            fn(*args, **kwargs)
            hide(False)
            trial.preview()
            report("")
        except REFUSED as exc:
            report(str(exc))
        update(revision + 1)

    def disable_preview(_e):
        hide(not bypass)
        trial.preview(not bypass)
        update(revision + 1)

    def scope(kind):
        choose_part(kind)
        draft.choose(trial.group if kind == "selected" else ((kind, trial.options[kind][0]),))
        change(draft.sync)

    def set_motion(active):
        draft.motion = active
        change(draft.choose, draft.targets)

    def easing(e):
        draft.ease = e.control.value
        if draft.key:
            change(draft.put)
        else:
            update(revision + 1)

    def cancel(_e):
        trial.restore()
        shell.dismiss_dialog()

    def save(_e):
        try:
            trial.save()
        except REFUSED as exc:
            report(str(exc))

    async def load(_e):
        try:
            files = await pickers.pick_files(title(), ["json"], multiple=False)
            if files:
                change(draft.load, await asyncio.to_thread(recipes.read, Path(files[0])), trial.valid)
        except (*REFUSED, RecursionError) as exc:
            report(str(exc))

    async def export(_e):
        try:
            name = safe_name(trial.store.state.name) + ".colors"
            target = await shell._export_file(title(), name, ".json")
            if target and trial.active():
                await asyncio.to_thread(recipes.save, target, draft.preset())
                await shell.saved(tr("Palette saved", "调色方案已保存", "配色を保存しました"), target)
        except REFUSED as exc:
            report(str(exc))

    def hex_value(raw):
        text = parse(raw)
        if not text:
            report(tr("Use #RRGGBB.", "请填写 #RRGGBB。", "#RRGGBB を指定してください。"))
            return
        change(draft.put, {offset + i: int(text[2 * i + 1:2 * i + 3], 16) / 255 for i in range(3)})

    value = draft.value(draft.targets[0])
    rgb = value[offset:offset + 3]
    current = hex_color(rgb)
    labels = {"model": tr("Model", "整模", "モデル"), "part": tr("Part", "部件", "パーツ"), "layer": "ArtMesh"}
    options = {k: v for k, v in labels.items() if trial.options[k]}
    if trial.group:
        options["selected"] = tr(f"Selection ({len(trial.group)})", f"选区 ({len(trial.group)})", f"選択 ({len(trial.group)})")
    body = []
    body.append(ft.Row(spacing=0, controls=[
        ft.Dropdown(key="grade-target", expand=True, value=part, dense=True, label=tr("Target", "调色对象", "対象"),
                    options=[ft.DropdownOption(key=k, text=v) for k, v in options.items()], on_select=lambda e: scope(e.control.value)),
        ft.IconButton(icon=AppIcon.UPLOAD, tooltip=tr("Open palette", "打开调色方案", "配色を開く"), on_click=load),
        ft.IconButton(icon=AppIcon.DOWNLOAD, tooltip=tr("Save palette", "保存调色方案", "配色を保存"), on_click=export)]))
    if part not in ("model", "selected"):
        body.append(ft.Dropdown(key=f"grade-{part}", value=draft.targets[0][1], dense=True, width=width, editable=True,
                                enable_filter=True, menu_height=280,
                                options=[ft.DropdownOption(key=name, text=name) for name in trial.options[part]],
                                on_select=lambda e: change(draft.choose, ((part, e.control.value),))))
    if draft.duration:
        body.append(choice(draft.motion, {
            False: tr("Base color", "基础色", "基本色"), True: tr("Motion keys", "动作关键帧", "モーションキー")}, set_motion))
    if draft.motion:
        keys = draft.keys
        before = next((k.time for k in reversed(keys) if k.time < draft.seconds - 1e-6), None)
        after = next((k.time for k in keys if k.time > draft.seconds + 1e-6), None)
        body.append(ft.Row(spacing=0, controls=[
            ft.IconButton(icon=AppIcon.PREVIOUS, disabled=before is None, on_click=lambda _e: change(draft.jump, before),
                          tooltip=tr("Previous key", "上一关键帧", "前のキー")),
            ft.Slider(key="grade-time", expand=True, min=0, max=draft.duration, padding=0, value=draft.seconds,
                      on_change=lambda e: change(draft.jump, e.control.value)),
            ft.IconButton(icon=AppIcon.NEXT, disabled=after is None, on_click=lambda _e: change(draft.jump, after),
                          tooltip=tr("Next key", "下一关键帧", "次のキー")),
            text_input(shell, "s", f"{draft.seconds:.4f}".rstrip("0").rstrip("."), lambda t: change(draft.jump, float(t)) if
                       _finite(t) else report(tr("Invalid time", "时间无效", "無効な時間")), width=86, key=f"grade-at-{draft.seconds}")]))
        eases = {"linear": tr("Linear", "线性", "線形"), "smooth": tr("Smooth", "平滑", "滑らか"),
                 "in": tr("Ease in", "缓入", "イーズイン"), "out": tr("Ease out", "缓出", "イーズアウト"),
                 "hold": tr("Hold", "保持", "ステップ")}
        custom = not isinstance(draft.ease, str)
        body.append(ft.Row(spacing=0, controls=[
            ft.Dropdown(expand=True, dense=True, value=None if custom else draft.ease,
                        hint_text=tr("Custom", "自定义", "カスタム"),
                        label=tr(f"Ease · {len(keys)} keys", f"插值 · {len(keys)} 帧", f"補間 · {len(keys)} キー"),
                        options=[ft.DropdownOption(key=k, text=v) for k, v in eases.items()], on_select=easing),
            ft.IconButton(icon=AppIcon.ADD_KEY, key="grade-key", tooltip=tr("Insert key", "添加关键帧", "キー追加"),
                          on_click=lambda _e: change(draft.put)),
            ft.IconButton(icon=AppIcon.DELETE_KEY, key="grade-delete", tooltip=tr("Remove key", "删除当前关键帧", "キー削除"),
                          disabled=not any(any(abs(k.time - draft.seconds) <= 1e-6 for k in track.keys)
                                           for target in draft.targets if (track := draft.track(target))),
                          on_click=lambda _e: change(draft.put, delete=True))]))
    elif any(draft.track(target) for target in draft.targets):
        body.append(note(shell, tr("Motion keys override the base color.", "此动作的关键帧将覆盖基础色。", "モーションのキーが基本色に優先します。")))
    body.append(choice(offset, {0: tr("Multiply", "正片叠底", "乗算"), 3: tr("Screen", "滤色", "スクリーン")}, focus))
    body.append(ft.Row(spacing=Space.SM, controls=[
        ft.Container(width=56, height=34, bgcolor=current, border_radius=Radius.CONTROL, border=ft.Border.all(1, palette.outline_variant)),
        text_input(shell, "RGB", current, hex_value, key=f"grade-hex-{current}", expand=True),
        ft.TextButton(tr("Clear track", "清空轨道", "トラック消去") if draft.motion else tr("Reset", "还原", "初期化"),
                      key="grade-reset", on_click=lambda _e: change(draft.put, reset=True))]))
    for i, label in enumerate("RGB"):
        channel = i + offset
        body.append(ft.Row(spacing=Space.SM, controls=[ft.Text(label, width=16), ft.Slider(
            key=f"grade-{channel}", min=0, max=255, value=round(rgb[i] * 255), height=26, expand=True, padding=0,
            on_change=lambda e, c=channel: change(draft.put, {c: round(e.control.value) / 255}, group=f"c{c}"),
            on_change_end=lambda _e: setattr(draft, "group", "")), ft.Text(str(round(rgb[i] * 255)), width=32)]))
    body.append(ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=[
        ft.Container(width=24, height=24, bgcolor=color, border_radius=Radius.CONTROL,
                     on_click=lambda _e, c=color: hex_value(c), tooltip=color,
                     border=ft.Border.all(2 if current == color else 1, palette.primary if current == color else palette.outline_variant))
        for color in PICTURE_SWATCHES]))
    if len(draft.targets) > 1:
        body.append(note(shell, tr("Values shown for the first mesh. Only edited channels change on all.",
                                   "读数对应首个网格，仅修改过的通道会同步到其余选区。",
                                   "最初のメッシュの値を表示。編集したチャンネルだけを一括変更します。")))
    body.append(note(shell, tr("Colors appear in previews and renders. A plain Cubism file cannot store this palette.",
                               "调色保留在工程、预览和渲染成品中。标准 Cubism 文件无法保存此方案。",
                               "配色はプロジェクト、プレビュー、レンダーで有効です。標準の Cubism ファイルには保存されません。")))
    actions = ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.IconButton(icon=AppIcon.UNDO, disabled=not draft.history, on_click=lambda _e: change(draft.undo),
                      tooltip=tr("Undo", "撤销", "元に戻す")),
        ft.IconButton(icon=AppIcon.REDO, disabled=not draft.future, on_click=lambda _e: change(draft.undo, True),
                      tooltip=tr("Redo", "重做", "やり直す")),
        ft.IconButton(icon=StateIcon.VISIBLE.pick(not bypass), key="grade-bypass", on_click=disable_preview,
                      tooltip=tr("Show original colors", "对比原色", "元の色と比較")),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), key="grade-cancel", on_click=cancel),
        ft.FilledButton(tr("Apply", "应用", "適用"), key="grade-save", on_click=save,
                        disabled=not draft.changed and not (trial.doc and trial.doc.colors != trial.doc.saved_colors))])
    if error:
        body.append(ft.Text(error, color=palette.danger.fg, max_lines=2))
    return stage_form(shell, trial.player, width, [*body, actions], identity="grade-preview")


def _finite(text):
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


def show_colors(shell, *, editor=False):
    store = shell.editor if editor else shell.viewer
    if store.state.kind != LIVE2D or not store.player or editor and (not store.doc or store.state.busy):
        return
    if editor:
        store.pause()
    trial = Trial(store, editor)
    shell.page.show_dialog(stage_dialog(shell, modal=True, title=ft.Text(title()),
                           on_dismiss=trial.restore, content=component_content(PalettePanel, trial)))
