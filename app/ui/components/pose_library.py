"""Capture a subset, try a blend and write it to the motion only after review."""
from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from ...core.animation_render import safe_name
from ...core.pose_library import Book, Pose
from ...i18n import tr
from ..icons import AppIcon
from ..services import pickers, pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..stores.pose_library import Trial
from ..theme import palette_for
from ..tokens import Space
from .form import note, scroll_form, text_input
from .stage import backdrop
from .stage_panel import use_scrubber, zoom_preview


@ft.component
def Preview(trial, goal, width):
    shell = use_shell()
    picture, display = ft.use_state(None)
    error, report = ft.use_state("")
    stamp = ft.use_ref()
    stamp.current = goal
    scrub = use_scrubber(trial)

    async def paint():
        await asyncio.sleep(.01)
        if goal != stamp.current or not trial.valid():
            return
        try:
            image = await trial.preview(goal, scrub=scrub)
            data = await asyncio.to_thread(pictures.export_preview, image, 768)
            if goal == stamp.current and trial.valid():
                display(data)
                report("")
        except InterruptedError:
            return
        except REFUSED as exc:
            if goal == stamp.current and trial.valid():
                report(str(exc))

    ft.use_effect(paint, [goal])
    height = 158 if width < 350 else 198
    viewport = ft.use_ref()
    lock, _ = ft.use_state(lambda: asyncio.Lock())

    async def zoom(factor, point=None):
        async with lock:
            if viewport.current is not None and trial.valid():
                await zoom_preview(viewport.current, factor, point)

    async def focus(e):
        await zoom(2.5, e.local_position)

    async def add(_e):
        await zoom(2)

    async def fit(_e):
        await zoom(None)

    if error:
        return ft.Text(error)
    if not picture:
        return ft.Container(width=width, height=height, alignment=ft.Alignment.CENTER, content=ft.ProgressRing())
    image = ft.Image(key="pose-sample", width=width, height=height, fit=ft.BoxFit.CONTAIN, src=picture, gapless_playback=True)
    view = ft.InteractiveViewer(key="pose-magnifier", ref=viewport, width=width, height=height, min_scale=1., max_scale=16.,
        content=ft.GestureDetector(key="pose-focus", on_double_tap_down=focus, on_double_tap=lambda _e: None,
                                   content=ft.Container(width=width, height=height, content=image)))
    return ft.Container(width=width, height=height, **backdrop(shell, trial.store.state.backdrop), content=ft.Stack([
        view, ft.IconButton(icon=AppIcon.ZOOM_IN, key="pose-zoom", right=0, top=0, on_click=add,
                            tooltip=tr("Double-click a detail to zoom in", "双击局部放大", "ダブルクリックで拡大")),
        ft.IconButton(icon=AppIcon.FIT, key="pose-fit", right=0, top=40, on_click=fit,
                      tooltip=tr("Fit pose", "还原预览", "全体表示"))]))


def _combo(key, label, choices, index, change, **fields):
    return ft.Dropdown(key=f"{key}-{index}", value=str(index), dense=True, label=label, menu_height=280, **fields,
             options=[ft.DropdownOption(key=str(i), text=text) for i, text in choices.items()],
             on_select=lambda e: change(next(i for i in choices if str(i) == e.control.value)))


@ft.component
def Mask(trial, entries, selected, select, width):
    shell = use_shell()
    query, search = ft.use_state("")
    all_names = tuple(k for k, _ in entries.rows if k in trial.keys)
    match = [k for k in all_names if query.casefold() in k.casefold()]
    limit = 100
    visible = frozenset(match)
    active = visible.intersection(trial.active)
    single = visible.intersection({trial.picked})
    noun = tr("Parameters", "参数", "パラメータ") if trial.live else tr("Bones", "骨骼", "ボーン")

    def pick(text, keys):
        return ft.TextButton(text, on_click=lambda _e: select(frozenset(keys)))

    def row(key):
        return ft.Checkbox(key=f"mask-{key}", label=key, tooltip=key, value=key in selected,
                    on_change=lambda e: select(selected | {key} if e.control.value else selected - {key}))

    missing = len(entries.rows) - len(all_names)
    return ft.Column(tight=True, width=width, spacing=Space.XS, controls=[
        text_input(shell, f"{noun} · {len(selected)} / {len(all_names)}", query, on_change=search,
                   key="pose-filter", prefix_icon=AppIcon.SEARCH),
        ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
            pick(tr("All", "全选", "すべて"), visible), pick(tr("None", "清空", "解除"), ()),
            *([pick(tr("Active", "已驱动", "使用中"), active)] if active else []),
            *([pick(tr("Selected", "当前所选", "選択中"), single)] if single else [])]),
        ft.Container(height=120, content=ft.ListView(spacing=0, controls=[row(k) for k in match[:limit]])),
        *([note(shell, tr(f"First {limit} results. Filter by ID.", f"显示前 {limit} 项，请输入 ID 缩小范围。", f"先頭 {limit} 件。ID で検索してください。"))]
          if len(match) > limit else []),
        *([note(shell, tr(f"{missing} IDs not on this model.", f"当前模型缺少 {missing} 项，已跳过。", f"{missing} 件はモデルにないため省略。"))] if missing else [])])


@ft.component
def PoseEditor(trial):
    shell = use_shell()
    width = shell.state.layout.dialog_width(700)
    wide = width > 585
    side = (width - 24) / 2 if wide else width - 10
    index, choose = ft.use_state(-1)
    source, choose_source = ft.use_state(-1)
    amount, change_amount = ft.use_state(1.)
    selected, select = ft.use_state(frozenset(trial.active or trial.keys))
    label, rename = ft.use_state("")
    count, duration = ft.use_state("0")
    ease, easing = ft.use_state("smooth")
    approved, approve = ft.use_state(None)
    error, report = ft.use_state("")
    revision, refresh = ft.use_state(0)
    poses = trial.book.poses
    choices = {-1: tr("Current pose", "当前姿态", "現在のポーズ"), -2: tr("Neutral", "默认姿态", "初期ポーズ"),
               **{i: p.name for i, p in enumerate(poses)}}

    def item(i):
        return trial.base if i == -1 else trial.neutral if i == -2 else trial.book.poses[i]

    def switch(i):
        choose(i)
        change_amount(1.)
        names = frozenset(k for k, _ in item(i).rows if k in trial.keys)
        select(names if i >= 0 else names.intersection(trial.active) or names)
        report("")
        approve(None)

    def changed(i):
        refresh(revision + 1)
        choose_source(-1)
        switch(i)

    def history(forward):
        trial.undo(forward)
        changed(-1)

    def remove():
        trial.update(trial.book.without(index))
        changed(-1)

    def add(_e):
        try:
            trial.update(trial.book.add(Pose(label.strip(), goal.rows)))
            changed(len(trial.book.poses) - 1)
            rename("")
        except REFUSED as exc:
            report(str(exc))

    async def load(_e):
        try:
            paths = await pickers.pick_files(tr("Import poses", "合并姿态库", "ポーズを取り込む"), ["json"], multiple=False)
            if paths and trial.valid():
                incoming = await asyncio.to_thread(Book.load, Path(paths[0]))
                trial.update(trial.book.merge(incoming))
                changed(len(poses) if incoming.poses else -1)
        except REFUSED as exc:
            report(str(exc))

    async def save(_e):
        try:
            path = await shell._export_file(tr("Export pose library", "导出姿态库", "ポーズを書き出す"),
                                            safe_name(trial.store.state.name) + ".poses", ".json")
            if path:
                await asyncio.to_thread(trial.book.save, path)
                await shell.saved(tr("Poses saved", "姿态库已导出", "ポーズを保存しました"), path)
        except REFUSED as exc:
            report(str(exc))

    def finish(key):
        if not trial.valid():
            report(tr("The model or cursor has changed.", "模型或播放位置已变更，请重新打开。", "モデルまたは再生位置が変更されました。"))
            return
        try:
            trial.save()
            if not key or plan and trial.apply(plan, authorized):
                shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))

    problem, plan, frames = "", None, 0
    if trial.motion:
        if count.isascii() and count.isdecimal() and len(count) <= 7:
            frames = int(count)
        else:
            problem = tr("Enter a whole number of frames.", "请输入整数帧数。", "フレーム数を整数で入力してください。")
    begin = item(source) if frames and source != -1 else None
    if begin:
        begin = trial.blend(begin, 1., trial.keys)
    target = item(index)
    goal = trial.blend(target, amount, selected, begin)
    signature = goal, begin, frames, ease
    if trial.motion and goal.rows and not problem:
        try:
            plan = trial.plan(goal, frames / trial.store.frame_rate, ease, begin)
        except REFUSED as exc:
            problem = str(exc)
    authorized = approved == signature
    can_key = bool(plan and plan.changes and (not plan.conflicts or authorized))
    name_ok = bool(label.strip() and label.strip() not in choices.values() and len(label.strip()) <= 128)
    mask = Mask(trial, target, selected, select, side)
    sample = Preview(trial, goal, side)
    line = ft.Row(spacing=Space.XS, controls=[
        _combo("pose-choice", tr("Target", "目标姿态", "目標ポーズ"), choices, index, switch, expand=True),
        ft.IconButton(icon=AppIcon.DELETE, tooltip=tr("Remove", "移出姿态库", "削除"), disabled=index < 0, on_click=lambda _e: remove())])
    parts = [
        line, *([ft.Row(spacing=Space.SM, controls=[sample, mask])] if wide else [sample]),
        ft.Row(controls=[ft.Text(tr("Blend", "混合", "ブレンド")),
            ft.Slider(key="pose-weight", min=0., max=1., divisions=100, value=amount, expand=True,
                      on_change=lambda e: change_amount(float(e.control.value))), ft.Text(f"{amount:.0%}")]),
        ft.Row(spacing=Space.XS, controls=[
            text_input(shell, tr("Pose name", "新姿态名", "ポーズ名"), label, expand=True, key="pose-name", on_change=rename),
            ft.FilledTonalButton(tr("Keep", "收藏", "追加"), key="pose-add", on_click=add, disabled=not (name_ok and goal.rows))]),
        ft.Row(wrap=True, spacing=Space.XS, run_spacing=0, controls=[
            ft.IconButton(icon=AppIcon.UNDO, tooltip=tr("Undo library change", "撤销收藏操作", "追加・削除を戻す"),
                          disabled=not trial.history, on_click=lambda _e: history(False)),
            ft.IconButton(icon=AppIcon.REDO, tooltip=tr("Redo library change", "重做收藏操作", "やり直す"),
                          disabled=not trial.redo, on_click=lambda _e: history(True)),
            ft.TextButton(tr("Import…", "合并导入…", "取り込む…"), on_click=load),
            ft.TextButton(tr("Export…", "导出…", "書き出す…"), on_click=save, disabled=not poses)]),
        *([] if wide else [mask]),
        note(shell, tr("Base parameters before expressions and physics.", "记录表情和物理生效前的参数值。", "表情・物理演算の適用前の値です。") if trial.live else
             tr("Bone offsets from setup, before mixing or constraints.", "记录相对初始姿态的骨骼偏移，不包含混合与约束结果。", "合成・制約前のボーンの相対値です。"))]
    if trial.motion:
        parts.append(ft.Row(wrap=True, controls=[
            text_input(shell, tr("Frames", "过渡帧数", "フレーム数"), count, on_change=duration, width=106, key="pose-length"),
            *([_combo("pose-ease", tr("Easing", "插值", "補間"), {
                "linear": tr("Linear", "线性", "線形"), "smooth": tr("Smooth", "平滑", "滑らか"), "in": tr("Ease in", "缓入", "加速"),
                "out": tr("Ease out", "缓出", "減速"), "stepped": tr("Hold", "保持", "保持")}, ease, easing, width=121)] if frames else []),
            *([_combo("pose-start", tr("From", "起始姿态", "開始ポーズ"), choices, source, choose_source, width=min(268, width - 12))] if frames else [])]))
        if plan:
            t, end = plan.start, plan.end
            parts.append(note(shell, (f"{t:.3f} → {end:.3f} s" if frames else f"{t:.3f} s") + f"   ·   {len(plan.changes)} " +
                              tr("tracks", "条轨道", "トラック")))
            if plan.conflicts:
                n = plan.conflicts
                parts.append(ft.Checkbox(key="pose-overwrite", value=authorized, label=tr(f"Replace {n} existing keys",
                             f"允许替换范围内已有的 {n} 个关键帧", f"既存の {n} キーを置き換える"),
                             on_change=lambda e: approve(signature if e.control.value else None)))
    else:
        parts.append(note(shell, tr("Select a motion to insert keys.", "请选择动作后再写入关键帧。", "キーを記録するにはモーションを選択してください。")))
    if error or problem:
        parts.append(ft.Text(error or problem, color=palette_for(shell.page).danger.fg))
    parts.append(ft.Row(wrap=True, run_spacing=0, spacing=Space.XS, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog()),
        ft.TextButton(tr("Save library", "保存姿态库", "保存"), key="pose-save", on_click=lambda _e: finish(False)),
        ft.FilledButton(tr("Key", "写入", "記録"), key="pose-write", on_click=lambda _e: finish(True), disabled=not can_key)]))
    return scroll_form(shell, width, parts, height=710, gutter=8)


def show_poses(shell):
    store = shell.editor
    if not store.doc or store.state.busy or not store.player or store.recorder.take:
        return
    store.pause()
    title = tr("Pose library", "姿态库", "ポーズライブラリ")
    try:
        trial = Trial(store)
    except REFUSED as exc:
        shell.failed(title, exc)
        return
    shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title),
                           on_dismiss=lambda _e: setattr(trial, "closed", True),
                           content=component_content(PoseEditor, trial)))
