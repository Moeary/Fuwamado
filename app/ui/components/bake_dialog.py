"""Inspect the effects sampled from an entire motion before adding an editable copy."""
from __future__ import annotations

import asyncio

import flet as ft
import flet.canvas as cv

from ...core.models import SPINE
from ...i18n import tr
from ...live2d import baking
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Space
from .form import note, scroll_form, text_input


class Trial:
    def __init__(self, store, *, prefix="Baked"):
        self.store = store
        self.doc = store.doc
        self.source = store.state.animation
        self.revision = store.state.revision
        self.spine = store.state.kind == SPINE
        if self.spine:
            used = set(self.doc.animations())
            self.mix = self.doc.state.mixer, self.doc.state.skin
        else:
            used = (set(self.doc.session.original_document["FileReferences"].get("Motions", {}))
                    | set(self.doc.session.project.motions) | set(self.doc.session.project.document["FileReferences"].get("Motions", {})))
        self.name = next(f"{prefix}_{i}" for i in range(1, len(used) + 2) if f"{prefix}_{i}" not in used)
        self.closed = False
        self.busy = False
        self.cache = None

    def close(self, _e):
        self.closed = True

    def stale(self):
        return (self.closed or self.doc is not self.store.doc or self.store.state.animation != self.source
                or self.revision != self.store.state.revision or self.spine and self.mix != (self.doc.state.mixer, self.doc.state.skin))


def _plot(shell, width, keys, duration):
    palette = palette_for(shell.page)
    values = [k["value"] for k in keys]
    low, high = min(values), max(values)
    # Bound the number of Flet controls when sampling a long motion.
    stride = max(1, (len(keys) + 599) // 600)
    path = [(cv.Path.MoveTo if not i else cv.Path.LineTo)(
        key["time"] / duration * (width - 2), 26 if high == low else 49 - 46 * (key["value"] - low) / (high - low))
        for i, key in enumerate([*keys[:-1:stride], keys[-1]])]
    return ft.Column(spacing=2, tight=True, controls=[
        cv.Canvas([cv.Path(path, paint=ft.Paint(style=ft.PaintingStyle.STROKE, color=palette.primary, stroke_width=2))],
                  width=width, height=52),
        note(shell, f"{low:.4g} … {high:.4g}     ·     {len(keys)} " + tr("keys", "个关键帧", "キー"))])


@ft.component
def BakePanel(trial):
    shell = use_shell()
    store, doc = trial.store, trial.doc
    rate, set_rate = ft.use_state(f"{min(120, max(1, store.frame_rate)):g}")
    precision, reduce = ft.use_state(.002)
    manual, include = ft.use_state(bool(doc.active_values()))
    progress, update = ft.use_state(None)
    result, show = ft.use_state(None)
    focus, select = ft.use_state("")
    error, report = ft.use_state("")
    if trial.stale():
        return ft.Container()
    busy = progress is not None
    width = shell.state.layout.dialog_width(456)
    palette = palette_for(shell.page)
    dynamics = doc.state.dynamics
    effects = [name for active, name in (
        (dynamics.physics, tr("Physics", "物理", "物理演算")),
        (dynamics.breath, tr("Breathing", "呼吸", "呼吸")),
        (dynamics.blink, tr("Blink", "眨眼", "まばたき")),
        (dynamics.expression, dynamics.expression if isinstance(dynamics.expression, str) else " + ".join(dynamics.expression)),
    ) if active]
    enabled = bool(effects or manual)
    bake, tracks = result or (None, {})

    def close(_event):
        trial.close(None)
        shell.dismiss_dialog()

    def invalidate(change, value):
        change(value)
        report("")
        show(None)

    async def run(_event):
        if trial.busy or trial.stale():
            return
        trial.busy = True
        show(None)
        report("")
        update(0.)
        last = -1.

        def step(part):
            nonlocal last
            if not trial.stale() and part >= last + .01:
                last = part
                update(part)

        try:
            fps = float(rate)
            if not trial.cache or trial.cache[:2] != (fps, manual):
                sampled = await baking.sample(doc, trial.source, fps=fps, manual=manual, cancelled=trial.stale, progress=step)
                trial.cache = (fps, manual, sampled)
            sampled = trial.cache[2]
            keys = await asyncio.to_thread(sampled.curves, doc.session, precision)
            if not trial.stale():
                select(next(iter(keys), ""))
                show((sampled, keys))
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not trial.stale():
                report(str(exc))
        finally:
            trial.busy = False
            if not trial.stale():
                update(None)

    def apply(_event):
        if tracks and not trial.stale():
            try:
                store.bake_motion(trial.name.strip(), bake, tracks)
                close(None)
            except REFUSED as exc:
                report(str(exc))

    async def save(_event):
        if tracks and not trial.stale():
            try:
                await shell.editing.export_json(tr("Save baked motion", "保存烘焙动作", "ベイクを書き出す"),
                                                (trial.name.strip() or "Baked") + ".motion3", bake.motion(doc.session, tracks))
            except REFUSED as exc:
                report(str(exc))

    parts = [
        note(shell, f"{trial.source}    ·    {store.duration:.3f} s    " + " · ".join(effects), lines=2),
        text_input(shell, tr("New motion", "新动作名称", "新規モーション名"), trial.name,
                   on_change=lambda text: setattr(trial, "name", text), key="bake-name"),
        ft.Row(controls=[
            text_input(shell, "FPS", rate, on_change=lambda t: invalidate(set_rate, t), width=86, disabled=busy),
            ft.Dropdown(key="bake-tolerance", dense=True, expand=True, label=tr("Max error", "最大误差", "最大誤差"),
                        value=str(precision), disabled=busy, options=[
                            ft.DropdownOption(key=str(p), text=f"{p:.2%}" if p else tr("Every frame", "逐帧保留", "全フレーム"))
                            for p in (0., .0005, .001, .002, .005, .01)],
                        on_select=lambda e: invalidate(reduce, float(e.control.value)))])]
    if doc.active_values():
        parts.append(ft.Checkbox(label=tr("Include held parameters", "包含手动调节的参数", "手動の値を含める"),
                                 value=manual, disabled=busy, on_change=lambda e: invalidate(include, e.control.value)))
    if not enabled:
        parts.append(note(shell, tr("Turn on an effect or adjust a parameter first.", "请先开启效果或调节参数。",
                                    "効果を有効にするか、パラメータを調整してください。")))
    if busy:
        parts.append(ft.ProgressBar(value=progress))
    elif tracks:
        count = sum(map(len, tracks.values()))
        parts.append(ft.Text(tr(f"{len(tracks)} tracks  ·  {count} keys  ·  {len(bake.times)} samples",
                                f"{len(tracks)} 条轨道  ·  {count} 个关键帧  ·  采样 {len(bake.times)} 次",
                                f"{len(tracks)} トラック  ·  {count} キー  ·  {len(bake.times)} サンプル")))
        if bake.clipped:
            parts.append(ft.Text(tr(f"{bake.clipped} values clamped to model limits.",
                                    f"{bake.clipped} 个采样值已限制在模型范围内。",
                                    f"{bake.clipped} 個の値をモデルの範囲内に調整しました。"), color=palette.warning.fg))
        if bake.flattened:
            parts.append(note(shell, tr("Converted to parameter tracks", "已展开到参数轨道", "パラメータに展開")
                              + "   ·   " + ", ".join(bake.flattened)))
        parts.extend([ft.Dropdown(key="bake-track", value=focus, dense=True, menu_height=240,
                                  options=[ft.DropdownOption(key=k, text=k) for k in tracks],
                                  on_select=lambda e: select(e.control.value)), _plot(shell, width - 12, tracks[focus], store.duration)])
    elif result:
        parts.append(note(shell, tr("No changed parameters.", "采样没有检测到参数变化。", "変化したパラメータはありません。")))
    parts.append(note(shell, tr("Samples the whole motion. Keeps the original and disables live effects in the editor to avoid applying them twice.",
                                "采样整个动作，保留原动作与未受影响的曲线。创建副本后会关闭编辑器实时效果，避免重复叠加。",
                                "モーション全体をサンプリングします。元の動きは残り、効果の二重適用を防ぐため編集時の効果をオフにします。")))
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg, selectable=True))
    parts.append(ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=close),
        ft.TextButton(tr("Sample", "采样", "サンプル"), key="bake-run", disabled=busy or not enabled, on_click=run),
        ft.IconButton(icon=AppIcon.DOWNLOAD, tooltip=".motion3.json", disabled=not tracks, on_click=save),
        ft.FilledButton(tr("Create copy", "创建副本", "複製"), key="bake-apply", disabled=not tracks, on_click=apply)]))
    return scroll_form(shell, width, parts, height=504, spacing=Space.SM, gutter=8)


@ft.component
def SpineBakePanel(trial):
    from ...presentation import spine_bake

    shell = use_shell()
    store, doc = trial.store, trial.doc
    width = shell.state.layout.dialog_width(460)
    rate, set_rate = ft.use_state(f"{min(120, max(1, store.frame_rate)):g}")
    tolerance, set_tolerance = ft.use_state(0.)
    events, include = ft.use_state(True)
    progress, update = ft.use_state(None)
    result, show = ft.use_state(None)
    focus, select = ft.use_state(0)
    error, report = ft.use_state("")
    if trial.stale():
        return ft.Container()
    bake, tracks = result or (None, {})
    overlays = [row.name for row in doc.state.mixer if not row.muted]
    busy = progress is not None
    ready = bool(bake and (tracks or bake.extras))
    palette = palette_for(shell.page)

    def close(_event):
        trial.close(None)
        shell.dismiss_dialog()

    def change(setter, value):
        report("")
        show(None)
        setter(value)

    async def run(_event):
        if trial.stale() or trial.busy:
            return
        show(None)
        report("")
        update(0.)
        trial.busy = True
        last = -1.

        def step(part):
            nonlocal last
            if part - last > .015 and not trial.stale():
                update(part)
                last = part
        try:
            fps = float(rate)
            if not trial.cache or trial.cache[:2] != (fps, events):
                baked = await spine_bake.sample(doc, trial.source, fps=fps, events=events, cancelled=trial.stale, progress=step)
                trial.cache = (fps, events, baked)
            baked = trial.cache[2]
            keys = await asyncio.to_thread(baked.curves, tolerance)
            if not trial.stale():
                select(0)
                show((baked, keys))
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not trial.stale():
                report(str(exc))
        finally:
            trial.busy = False
            if not trial.stale():
                update(None)

    def apply(_e):
        if ready and not trial.stale():
            try:
                store.bake_motion(trial.name.strip(), bake, tracks)
                close(None)
            except REFUSED as exc:
                report(str(exc))

    async def export(_e):
        if ready and not trial.stale():
            try:
                name = trial.name.strip() or "Baked"
                await shell.editing.export_json(tr("Export Spine animation", "导出 Spine 动作", "Spine アニメを書き出す"),
                                                name + ".spine", bake.payload(doc.session, tracks, name))
            except REFUSED as exc:
                report(str(exc))

    parts = [
        note(shell, f"{trial.source}  ·  {store.duration:.3f} s    +   " + " + ".join(overlays), lines=2),
        text_input(shell, tr("New motion", "新动作名称", "新規モーション名"), trial.name,
                   key="bake-name", on_change=lambda text: setattr(trial, "name", text)),
        ft.Row(spacing=Space.SM, controls=[
            text_input(shell, "FPS", rate, on_change=lambda t: change(set_rate, t), width=92, disabled=busy),
            ft.Dropdown(key="bake-tolerance", dense=True, expand=True, label=tr("Bone tolerance", "骨骼简化容差", "ボーンの許容誤差"),
                        value=str(tolerance), disabled=busy, options=[
                            ft.DropdownOption(key=str(p), text=f"{p:.2%}" if p else tr("Every frame", "逐帧保留", "全フレーム"))
                            for p in (0., .0005, .001, .002, .005, .01)],
                        on_select=lambda e: change(set_tolerance, float(e.control.value)))]),
        ft.Checkbox(value=events, disabled=busy, label=tr("Include forward track events", "包含正放轨道事件", "順再生トラックのイベントを含む"),
                    on_change=lambda e: change(include, bool(e.control.value)))]
    if not overlays:
        parts.append(note(shell, tr("Enable a track in the mixer first.", "请先在动作混合里启用轨道。", "合成トラックを有効にしてください。")))
    if busy:
        parts.append(ft.ProgressBar(value=progress))
    if result:
        count = sum(map(len, tracks.values()))
        parts.append(ft.Text(tr(f"{count} bone keys · {bake.extras} other keys and events",
                                f"{count} 个骨骼关键帧 · {bake.extras} 个其他关键帧与事件",
                                f"ボーン {count} キー · その他のキーとイベント {bake.extras}")))
        if bake.omitted:
            warning = (tr("Only the base survives for these channels", "以下通道只保留主动作", "次のトラックはベースのみ")
                       if bake.native else tr("This bridge bakes bones and events. Base-only channels",
                                             "当前运行库仅烘焙骨骼和事件。以下通道保留主动作",
                                             "このランタイムはボーンとイベントに対応。次のトラックはベースのみ"))
            parts.append(ft.Text(warning + " · " + ", ".join(sorted(bake.omitted)), color=palette.warning.fg))
        if tracks:
            choices = [(key, axis) for key in tracks for axis in spine_bake.BONE_FIELDS[key[1]]]
            key, axis = choices[focus]
            parts.extend([ft.Dropdown(key="bake-track", dense=True, value=str(focus), menu_height=230,
                   options=[ft.DropdownOption(key=str(i), text=f"{k[0]} · {k[1]} / {field}") for i, (k, field) in enumerate(choices)],
                   on_select=lambda e: select(int(e.control.value))),
                   _plot(shell, width - 12, [{"time": r["time"], "value": r[axis]} for r in tracks[key]], store.duration)])
    parts.append(note(shell, tr("Creates a separate motion for the current skin. The mixer turns off on the copy.",
                        "按当前皮肤生成独立动作。副本会关闭混合，撤销后恢复原轨道。",
                        "現在のスキンで複製を作成。合成はオフになり、元に戻すと再開します。")))
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg, selectable=True))
    parts.append(ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=close),
        ft.TextButton(tr("Sample", "采样", "サンプル"), key="bake-run", disabled=busy or not overlays, on_click=run),
        ft.IconButton(icon=AppIcon.DOWNLOAD, tooltip=".spine.json", disabled=not ready, on_click=export),
        ft.FilledButton(tr("Create copy", "创建副本", "複製"), key="bake-apply", disabled=not ready, on_click=apply)]))
    return scroll_form(shell, width, parts, height=528, gutter=8)


def show_bake(shell):
    store = shell.editor
    if not store.doc or store.state.busy or not store.state.animation or not store.duration:
        return
    store.pause()
    trial = Trial(store)
    shell.page.show_dialog(ft.AlertDialog(modal=True, on_dismiss=trial.close, title=ft.Text(
        tr("Bake mixer tracks", "烘焙混合轨道", "トラックをベイク") if trial.spine else tr("Bake effects", "烘焙效果", "効果をベイク")),
        content=component_content(SpineBakePanel if trial.spine else BakePanel, trial)))
