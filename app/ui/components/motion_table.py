"""Inspect and transfer a performance table, or sample the editable numeric tracks to CSV/TSV."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import flet as ft

from ...core import motion_table
from ...core.animation_render import SourceFileError, safe_name
from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation import motion_table as mapping
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Space
from .form import choice, note, number_input, scroll_form, text_input
from .motion_dialog import _suggestions
from .retarget_dialog import MappingEditor, MappingTrial, _title


def _seconds(shell, a, b, update, reset):
    return ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.XS, controls=[
        number_input(shell, tr("In (s)", "起点 (秒)", "開始 (秒)"), a, lambda v: update(start=v), width=110, digits=6),
        number_input(shell, tr("Out (s)", "终点 (秒)", "終了 (秒)"), b, lambda v: update(end=v), width=110, digits=6),
        ft.TextButton(tr("Full", "全程", "全体"), on_click=lambda _e: reset())])


@ft.component
def Input(doc, revision, table):
    shell = use_shell()
    store = shell.editor
    suggested, rename = ft.use_state(lambda: _suggestions(doc, (table,))[0])
    settings, change = ft.use_state(lambda: mapping.Options(table.fps, table.unit, face=store.state.kind == LIVE2D))
    mapping_trial, inspect = ft.use_state(None)
    working, busy = ft.use_state(False)
    error, report = ft.use_state("")

    def current():
        return doc is store.doc and revision == store.state.revision

    if not current():
        return ft.Container()
    if mapping_trial is not None:
        return MappingEditor(mapping_trial, suggested, rename, lambda: inspect(None))

    def update(**patch):
        report("")
        if "unit" in patch or "fps" in patch and settings.unit in ("code", "frame", "row"):
            patch.update(start=0., end=None)
        change(replace(settings, **patch))

    async def preview(_e):
        if not current() or working:
            return
        busy(True)
        try:
            take = await asyncio.to_thread(mapping.prepare, table, settings)
            if current():
                inspect(MappingTrial(store, take, table=True))
        except REFUSED as exc:
            report(str(exc))
        finally:
            busy(False)

    problem, duration = "", 0.
    try:
        duration = table.clock(settings.fps, settings.unit)[-1]
        settings.clock(table)
    except REFUSED as exc:
        problem = str(exc)
    width = shell.state.layout.dialog_width(438)
    labels = {"seconds": tr("Seconds", "秒", "秒"), "ms": tr("Milliseconds", "毫秒", "ミリ秒"),
              "frame": tr("Frame", "帧号", "フレーム"), "code": tr("Timecode", "时码", "タイムコード"),
              "row": tr("One row per frame", "每行一帧", "1 行 1 フレーム")}
    controls = [
        ft.Text(table.name, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=table.name),
        note(shell, tr(f"{len(table.stamps)} samples · {len(table.channels)} channels · {duration:g} s",
                       f"{len(table.stamps)} 个采样 · {len(table.channels)} 条通道 · {duration:g} 秒",
                       f"{len(table.stamps)} サンプル · {len(table.channels)} チャンネル · {duration:g} 秒")),
        note(shell, " · ".join(tuple(table.channels)[:8]), lines=2),
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            number_input(shell, tr("Source FPS", "来源 FPS", "元の FPS"), settings.fps, lambda v: update(fps=v), width=122, digits=4),
            choice(settings.unit, {k: labels[k] for k in ("seconds", "ms")}, lambda v: update(unit=v))
            if settings.unit in ("seconds", "ms") else note(shell, labels[settings.unit])]),
        _seconds(shell, settings.start, duration if settings.end is None else settings.end, update,
                 lambda: update(start=0., end=None)),
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            number_input(shell, tr("Smooth (ms)", "平滑 (毫秒)", "平滑化 (ms)"), settings.smoothing * 1000,
                         lambda v: update(smoothing=v / 1000.), width=134),
            number_input(shell, tr("Error (%)", "减帧误差 (%)", "許容誤差 (%)"), settings.tolerance * 100,
                         lambda v: update(tolerance=v / 100.), width=134)]),
        note(shell, tr("The first timestamp is zero. Error is relative to each channel’s travel. Set both to 0 for raw data.",
                       "首行时间归零。减帧误差按各通道的变化幅度计算。两项填 0 可保留原采样的变化。",
                       "先頭を 0 秒とし、誤差は各チャンネルの振幅に対する割合で指定します。両方 0 で元の変化を維持します。"))]
    if table.missing or table.ignored:
        controls.append(note(shell, tr(f"Interpolate {table.missing} gaps · skip {table.ignored} empty columns",
                                       f"插补 {table.missing} 个缺失值，跳过 {table.ignored} 个空列",
                                       f"欠損 {table.missing} 個を補間、空列 {table.ignored} 個を除外")))
    if store.state.kind == LIVE2D:
        controls.append(ft.Checkbox(key="table-face", label=tr("Suggest face and gaze links", "建议面部与视线映射", "顔・視線の対応候補"),
                                    value=settings.face, on_change=lambda e: update(face=bool(e.control.value))))
        if settings.face:
            controls.extend([
                ft.Dropdown(key="table-angles", width=width, dense=True, value=settings.angles,
                            label=tr("Head and body angles", "头部与身体角度", "頭と体の角度"),
                            options=[ft.DropdownOption(key=k, text=v) for k, v in (
                                ("degrees", tr("Degrees", "度", "度")), ("radians", tr("Radians", "弧度", "ラジアン")),
                                ("unit", tr("Normalized", "归一化", "正規化") + "  −1 … 1"))],
                            on_select=lambda e: update(angles=e.control.value)),
                ft.Checkbox(key="table-center", value=settings.neutral, on_change=lambda e: update(neutral=bool(e.control.value)),
                            label=tr("Zero angles at In", "以起点角度为中立姿态", "開始時の角度を基準にする")),
                ft.Checkbox(key="table-percent", value=settings.percent, on_change=lambda e: update(percent=bool(e.control.value)),
                            label=tr("Face weights from 0 to 100", "表情权重使用 0–100", "表情の値を 0～100 として扱う"))])
    if working:
        controls.append(ft.ProgressBar())
    if problem or error:
        controls.append(ft.Text(problem or error, color=palette_for(shell.page).danger.fg))
    controls.append(ft.Row(wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), disabled=working, on_click=lambda _e: shell.dismiss_dialog()),
        ft.FilledButton(tr("Preview mapping", "映射与试看", "対応を確認"), key="table-try",
                        on_click=preview, disabled=working or bool(problem))]))
    return scroll_form(shell, width, controls, height=630)


def show_input(shell, table):
    store = shell.editor
    shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(tr("Performance table", "表演数据表", "モーション表")),
                           content=component_content(Input, store.doc, store.state.revision, table)))


def output_title():
    return tr("Export motion table", "导出动作表", "モーション表を書き出す")


@ft.component
def Output(doc, revision, signals):
    shell = use_shell()
    store = shell.editor
    state = store.state
    width = shell.state.layout.dialog_width(468)
    rate, change = ft.use_state(min(240., max(1., store.frame_rate)))
    selected, select = ft.use_state(lambda: frozenset(signals))
    segment, trim = ft.use_state(state.play_range or (0., store.duration))
    query, search = ft.use_state("")
    kind, fmt = ft.use_state("csv")
    keep, preserve = ft.use_state(True)
    working, busy = ft.use_state(False)
    start, end = segment
    visible = tuple(key for key in signals if all(word in _title(key).casefold() for word in query.casefold().split()))
    subset = {key: value for key, value in signals.items() if key in selected}

    def current():
        return doc is store.doc and state.revision == revision

    def update(**fields):
        trim((fields.get("start", start), fields.get("end", end)))

    problem = ""
    clock = ()
    try:
        if not 0. <= start < end <= store.duration + 1e-7:
            raise ValueError(tr("Check the range.", "请检查选区。", "範囲を確認してください。"))
        clock = mapping.output_times(subset, start, end, rate, keep_keys=keep)
        if len(selected) * len(clock) > motion_table.MAX_CELLS or len(selected) > motion_table.MAX_COLUMNS:
            raise ValueError(tr("Reduce the channel count, range or rate.", "请减少通道数、缩短选区或降低帧率。",
                                "チャンネル数、範囲、レートを減らしてください。"))
    except REFUSED as exc:
        problem = str(exc)

    async def save(_e):
        if working or problem or not selected or not current():
            return
        busy(True)
        try:
            path = await shell._export_file(output_title(), safe_name(state.animation), "." + kind)
            if path is None or not current():
                return
            source = Path(state.path)
            shell.dismiss_dialog()
            await store.run(output_title(), lambda progress, stop: motion_table.write(
                doc.session, path, subset, clock, start, source=source, progress=progress, cancelled=stop))
            shell._remember_folder(path)
            await shell.saved(tr("Motion table saved", "已导出动作表", "モーション表を保存しました"), path)
        except SourceFileError:
            shell._source_warning()
        except InterruptedError:
            return
        except REFUSED as exc:
            shell.editing.failed(output_title(), exc)
        finally:
            busy(False)

    def row(key):
        return ft.Checkbox(value=key in selected, label=_title(key), tooltip=_title(key),
                           on_change=lambda e: select(selected | {key} if e.control.value else selected - {key}))

    controls = [
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            choice(kind, {"csv": "CSV", "tsv": "TSV"}, fmt), number_input(shell, "FPS", rate, change, digits=5)]),
        _seconds(shell, start, end, update, lambda: trim((0., store.duration))),
        ft.Checkbox(key="table-keep-keys", value=keep, on_change=lambda e: preserve(bool(e.control.value)),
                    label=tr("Include keys between sampled frames", "补入采样帧之间的原关键帧", "サンプル間の元のキーも含める")),
        note(shell, tr("Includes the end sample. Time starts at zero. Only authored parameter and bone channels are sampled.",
                       "时间归零并包含终点。仅采样已写入的参数与骨骼通道，临时手调或动态效果请先打帧或烘焙。",
                       "開始を 0 秒として終点を含みます。記録されたパラメータとボーンだけをサンプリングします。")),
        text_input(shell, tr("Channels", "筛选通道", "チャンネル"), query, on_change=search,
                   key="table-filter", prefix_icon=AppIcon.SEARCH),
        ft.Row(wrap=True, spacing=Space.XS, controls=[
            ft.TextButton(tr("Select results", "选中结果", "検索結果を選択"), on_click=lambda _e: select(selected.union(visible))),
            ft.TextButton(tr("Clear", "清空", "クリア"), on_click=lambda _e: select(frozenset())),
            note(shell, f"{len(selected)} / {len(signals)}  ·  {len(clock)} × {len(selected)}")]),
        ft.ListView(width=width, height=174, spacing=0, controls=[row(k) for k in visible[:128]])]
    if len(visible) > 128:
        controls.append(note(shell, tr("First 128 shown. Filter to locate others.", "显示前 128 条，其余可搜索定位。", "先頭 128 件を表示。絞り込み可能です。")))
    if problem:
        controls.append(ft.Text(problem, color=palette_for(shell.page).danger.fg))
    controls.append(ft.Row(wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), disabled=working, on_click=lambda _e: shell.dismiss_dialog()),
        ft.FilledButton(tr("Export…", "导出…", "書き出す…"), key="table-save", on_click=save,
                        disabled=bool(working or problem or not selected))]))
    return scroll_form(shell, width, controls, height=532)


async def export_table(shell):
    store = shell.editor
    doc, name, revision = store.doc, store.state.animation, store.state.revision
    if doc is None or not name or store.state.busy:
        return
    store.pause()
    try:
        tracks = await store.run(output_title(), lambda _progress, _stop: mapping.authored(doc.session, name))
        if store.doc is not doc or store.state.revision != revision or name != store.state.animation:
            return
        if not tracks:
            raise ValueError(tr("Key a parameter or bone first.", "请先为参数或骨骼打帧。", "パラメータまたはボーンにキーを追加してください。"))
    except REFUSED as exc:
        shell.editing.failed(output_title(), exc)
        return
    shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(output_title()),
                           content=component_content(Output, doc, revision, tracks)))
