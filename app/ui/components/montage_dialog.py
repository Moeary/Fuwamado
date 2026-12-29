"""Compose a single export from one model's actions. No source document mutations."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import flet as ft
import flet.canvas as cv

from ...core.animation_render import SourceFileError, safe_name
from ...core.montage import MAX_TAKES, Reel, Take
from ...i18n import tr
from ...presentation.montage_edit import Arrangement, Draft
from ..icons import AppIcon
from ..services import pickers
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .arrange_parts import empty, grid, heading, pane, play_style, playhead, position, ruler, seconds, transport
from .cast_dialog import Canvas
from .export_dialog import show_composition
from .form import note


def _labels():
    return {"cut": tr("Cut", "硬切", "カット"), "dissolve": tr("Dissolve", "叠化", "ディゾルブ"),
            "wipe": tr("Wipe", "横向擦除", "ワイプ"), "slide": tr("Slide", "推移", "スライド"),
            "dip": tr("Fade through background", "淡出再淡入", "フェード")}


def _issue(issue):
    return {
        "number": tr("Enter finite numbers.", "请输入有效数字。", "有効な数値を入力してください。"),
        "range": tr("Keep the range inside the motion.", "起点和终点须在动作内，终点应晚于起点。", "モーション内で範囲を指定してください。"),
        "rate": tr("Speed 0.0625–16×, gain 0–4.", "倍速范围 0.0625–16，音量范围 0–4。", "再生速度は 0.0625–16 倍、音量は 0–4 です。"),
        "overlap": tr("Shorten transitions. A take must fit both adjacent transitions.",
                      "请缩短转场。片段两侧的转场时长之和不能超过片段时长。", "前後のトランジションの合計をクリップの長さ以内にしてください。"),
    }[issue]


def _initial(store, clips, selected, marked):
    if store.sequence_draft and store.sequence_draft[0] == clips:
        return store.sequence_draft[1:]
    if store.reel_data:
        try:
            saved = Reel.read(store.reel_data, clips)
            return Draft(Arrangement(tuple(s.take for s in saved.sections))), 0.
        except REFUSED:
            pass  # some motions may have been renamed
    by_key = {c.key: c for c in clips}
    rows = tuple(Take.full(by_key[k]) for k in selected[:MAX_TAKES] if k in by_key) or (Take.full(clips[0]),)
    if marked and len(rows) == 1 and rows[0].clip.key == marked[0] and marked[2] <= rows[0].end:
        rows = (replace(rows[0], start=marked[1], end=marked[2]),)
    return Draft(Arrangement(rows)), 0.


def _timeline(shell, reel, index, t, width, select, *, named=False):
    """One continuous clock, with the overlap of consecutive takes shaded."""
    palette = palette_for(shell.page)
    total, tall = reel.duration, Size.REEL if named else Space.XL
    x = position(total, width)
    shapes, labels = [grid(shell, total, width, tall)], []
    for i, part in enumerate(reel.sections):
        start, end, clear = x(part.start), x(part.end), x(part.start + part.fade)
        fill, ink = ((palette.primary, palette.on_primary) if i == index else
                     (palette.primary_container, palette.on_primary_container))
        shapes.append(cv.Rect(start, 3, max(1., end - start - 1), tall - 6, border_radius=Space.XS, paint=ft.Paint(color=fill)))
        if part.fade:
            shapes += [cv.Rect(start, 3, clear - start, tall - 6, paint=ft.Paint(color=palette.on_surface_variant)),
                       cv.Line(start, tall - 3, clear, 3, paint=ft.Paint(color=palette.surface, stroke_width=1))]
        until = x(part.end - reel.sections[i + 1].fade) if i + 1 < len(reel.sections) else end
        if named and until - clear >= 40:
            for top, text, role in ((Space.SM, part.take.clip.label, TYPE.card_title), (Space.SM + 21, f"{part.take.duration:.2f} s", TYPE.meta)):
                labels.append(ft.Container(left=clear + Space.SM, top=top, width=until - clear - 2 * Space.SM, content=ft.Text(
                    text, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(role, color=ink))))
    shapes.append(playhead(shell, x(t), tall))

    def jump(e):
        at = seconds(e.local_position.x, total, width)
        select(max(i for i, part in enumerate(reel.sections) if part.start <= at), at)

    return ft.GestureDetector(key="sequence-track", on_tap_up=jump, content=ft.Container(
        width=width, height=tall, bgcolor=palette.surface, content=ft.Stack(width=width, height=tall, controls=[
            cv.Canvas(shapes, width=width, height=tall), *labels])))


@ft.component
def SequenceEditor(trial):
    store, clips, marked = trial.store, trial.clips, trial.marked
    shell, palette = use_shell(), palette_for(store.shell.page)
    (draft, position), update = ft.use_state(lambda: _initial(store, clips, trial.selected, marked))
    choice, choose = ft.use_state(draft.current.take.clip.key)
    status, report = ft.use_state("")
    current, issue = draft.parsed()
    index, take, rows = current.selected, current.take, current.rows
    reel = None if issue else Reel.build(rows)
    layout = shell.state.layout
    studio = layout.arrangement_studio
    size = trial.size(reel)
    space = layout.arrangement(Size.REEL + Space.XS, ratio=size[0] / size[1], shelf=True)
    transitions = _labels()
    compact = layout.small_inspector
    listing = ft.use_ref()
    playing, play = ft.use_state(False)
    working, busy = ft.use_state(False)

    def remember(value, t):
        if not trial.valid():
            return
        # A tab switch unmounts this editor. Keep the cursor with the draft even
        # when a partially typed number makes the timeline temporarily unavailable.
        store.sequence_draft = (clips, value, t)
        trial.drafts.schedule()
        play(False)
        update((value, t))

    def set_draft(value, at=None):
        if not trial.valid():
            return
        cursor = position if at is None else at
        selection, error = value.parsed()
        if not error:
            changed = Reel.build(selection.rows)
            store.reel_data = changed.data()
            if at is None and selection.selected != index:
                cursor = changed.sections[selection.selected].start
            cursor = min(cursor, changed.duration)
        remember(value, cursor)

    async def reveal():
        if listing.current and len(rows) > 2:
            try:
                await listing.current.scroll_to(offset=max(0, (index - 1) * 30), duration=120)
            except RuntimeError:
                pass  # the settings form opened meanwhile

    ft.use_effect(reveal, [index, len(rows)])

    def commit(value, at=None):
        report("")
        set_draft(draft.commit(value), at)

    def begin(_e):
        if reel and trial.valid() and not trial.working:
            store.reel_data = reel.data()
            commit(current)
            show_composition(trial, reel=reel)

    def file_action(task):
        async def perform(_e):
            if trial.working or not trial.valid():
                return
            trial.working = True
            play(False)
            busy(True)
            try:
                await task()
            finally:
                trial.working = False
                busy(False)
        return perform

    async def read():
        paths = await pickers.pick_files(tr("Open sequence", "打开串联清单", "シーケンスを開く"), ["json"], multiple=False)
        if not paths or not trial.valid():
            return
        try:
            loaded = await asyncio.to_thread(Reel.load, Path(paths[0]), clips)
            commit(Arrangement(tuple(s.take for s in loaded.sections)), 0.)
        except (*REFUSED, RecursionError) as exc:
            report(str(exc))

    async def write():
        if not reel:
            return
        title = tr("Save sequence", "保存串联清单", "シーケンスを保存")
        target = await shell._export_file(title, safe_name(store.state.name) + ".montage", ".json")
        if not target or not trial.valid():
            return
        try:
            await asyncio.to_thread(reel.save, target)
        except SourceFileError:
            report(tr("Choose a different file name.", "请选择其他文件名，避免覆盖素材。", "別のファイル名を選んでください。"))
        except REFUSED as exc:
            report(str(exc))
        else:
            if trial.valid():
                store.reel_data = reel.data()
            await shell.saved(title, target)

    def icon(art, label, action, disabled=False, *, key=None, style=None):
        return ft.IconButton(icon=ft.Icon(art, semantics_label=label), key=key, tooltip=label, disabled=disabled, style=style,
                             on_click=lambda _e: action())

    def field(key, label):
        return ft.TextField(expand=True, key=f"take-{index}-{key}", label=label, dense=True, value=draft.label(key),
                            on_change=lambda e: set_draft(draft.typed(key, e.control.value)))

    def select(i, seconds=None):
        commit(replace(current, selected=i), seconds)

    def row(i, t):
        length = f"{t.duration:.2f} s"
        if reel and not studio:
            length = f"{reel.sections[i].start:.2f}   ·   {length}"
        children = [
            ft.Text(f"{i + 1:02}", style=text_style(TYPE.meta)),
            ft.Text(t.clip.label, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=t.clip.label),
            *([ft.Icon(AppIcon.REPLAY, size=15)] if t.reverse else []),
            *([ft.Icon(AppIcon.COMPARE, size=15, tooltip=transitions[t.transition])]
              if i and not compact and t.transition != "cut" else []),
            ft.Text(length, style=text_style(TYPE.meta))]
        return ft.Container(bgcolor=palette.primary_container if i == index else None, key=f"take-row-{i}",
                            padding=ft.Padding.symmetric(horizontal=Space.SM, vertical=Space.XS),
                            border_radius=Radius.CONTROL, on_click=lambda _e: select(i), disabled=blocked, content=ft.Row(
                                controls=children, spacing=Space.SM))

    blocked = issue in ("number", "rate", "range")
    at_limit = len(rows) >= MAX_TAKES
    count = len(rows)
    files = [
        ft.IconButton(AppIcon.UPLOAD, tooltip=tr("Load sequence", "载入串联清单", "読み込む"), on_click=file_action(read)),
        ft.IconButton(AppIcon.SAVE, tooltip=tr("Save sequence", "保存串联清单", "保存"), disabled=bool(issue), on_click=file_action(write))]
    history = [
        icon(AppIcon.UNDO, tr("Undo", "撤销", "元に戻す"), lambda: set_draft(draft.undo()), not (draft.past or draft.fields)),
        icon(AppIcon.REDO, tr("Redo", "重做", "やり直す"), lambda: set_draft(draft.redo()), bool(draft.fields) or not draft.future)]
    # A landscape phone's inspector can be only 224 pixels across: files go with the tools.
    beside = layout.short and layout.side_panel
    # The floating label of the dropdown extends above its field.
    adding = ft.Container(padding=ft.Padding.only(top=Space.SM), content=ft.Row(spacing=Space.XS, controls=[
            ft.Dropdown(expand=True, key="take-choice", dense=True, menu_height=280,
                        label=tr("Motion to add", "插入动作", "追加する動き"), value=choice,
                        options=[ft.DropdownOption(key=c.key, text=c.label) for c in clips], on_select=lambda e: choose(e.control.value)),
            icon(AppIcon.ADD, tr("Insert", "插入", "挿入"),
                 lambda: commit(current.insert(Take.full(next(c for c in clips if c.key == choice)))), blocked or at_limit, key="take-add"),
            *([] if studio or beside else files)]))
    listed = ft.Container(height=None if space.shelf else 10 + 30 * min(max(2, count), 3 if compact else 4), expand=bool(space.shelf),
                          border=ft.Border.all(1, palette.outline_variant), border_radius=Radius.CARD, padding=Space.XS,
                          content=ft.ListView(ref=listing, item_extent=30, controls=[row(i, t) for i, t in enumerate(rows)]))
    tools = ft.Row(spacing=0, run_spacing=0, wrap=True, controls=[
            icon(AppIcon.UP, tr("Move up", "上移", "上へ"), lambda: commit(current.move(-1)), index == 0 or blocked),
            icon(AppIcon.DOWN, tr("Move down", "下移", "下へ"), lambda: commit(current.move(1)), index == len(rows) - 1 or blocked),
            icon(AppIcon.COPY, tr("Duplicate", "复制片段", "複製"), lambda: commit(current.insert(take)), at_limit or blocked, key="take-copy"),
            icon(AppIcon.DELETE, tr("Remove", "移除片段", "削除"), lambda: commit(current.remove()), len(rows) == 1),
            *([] if studio else history), *(files if beside else [])])
    controls = [
        heading(shell, AppIcon.RANGE, tr("Selected take", "当前片段", "選択中のクリップ")),
        ft.Row(controls=[ft.Text(f"{index + 1} · {take.clip.label}", max_lines=1, expand=True, overflow=ft.TextOverflow.ELLIPSIS),
                         note(shell, f"{take.clip.duration:.3f} s")]),
        ft.RangeSlider(key=f"trim-take-{index}", min=0, max=take.clip.duration, start_value=take.start, end_value=take.end,
                       disabled=blocked,
                       on_change_end=lambda e: commit(current.change(start=e.control.start_value, end=e.control.end_value))
                       if e.control.start_value < e.control.end_value else set_draft(replace(draft, fields=()))),
        ft.Row(spacing=Space.SM, controls=[field("start", tr("From (s)", "起点 (秒)", "開始 (秒)")),
                                         field("end", tr("To (s)", "终点 (秒)", "終了 (秒)")),
                                         field("speed", tr("Speed", "倍速", "速度"))]),
        ft.Row(spacing=Space.XS, controls=[
            ft.Checkbox(key="take-reverse", label=tr("Reverse", "倒放", "逆再生"), value=take.reverse, disabled=blocked, expand=True,
                        on_change=lambda e: commit(current.change(reverse=e.control.value))),
            icon(AppIcon.FIT, tr("Full range", "完整区间", "全範囲"),
                 lambda: commit(current.change(start=0., end=take.clip.duration)), blocked),
            *([icon(AppIcon.RANGE, tr("Use marks", "使用选段", "マークを使う"),
                    lambda: commit(current.change(start=marked[1], end=marked[2])), blocked)]
              if marked and marked[0] == take.clip.key else [])])]
    if index:
        controls.append(heading(shell, AppIcon.COMPARE, tr("Transition", "转场", "切り替え")))
        controls.append(ft.Row(spacing=Space.SM, controls=[
            ft.Dropdown(expand=2, key=f"take-transition-{index}", label=tr("Transition in", "入场转场", "トランジション"),
                        dense=True, value=take.transition, disabled=blocked, menu_height=230,
                        options=[ft.DropdownOption(key=k, text=v) for k, v in transitions.items()],
                        on_select=lambda e: commit(current.change(transition=e.control.value))),
            *([field("overlap", tr("Seconds", "时长 (秒)", "秒数"))] if take.transition != "cut" else [])]))
    if take.clip.sound:
        controls.append(heading(shell, AppIcon.VOICE, tr("Sound", "声音", "音声")))
        controls.append(ft.Row(controls=[
            ft.Checkbox(label=tr("Mute", "静音", "消音"), value=take.mute, disabled=blocked,
                        on_change=lambda e: commit(current.change(mute=e.control.value))),
            field("gain", tr("Gain (0–4)", "音量 (0–4)", "音量 (0–4)"))]))
    controls += [
        note(shell, tr("Save a JSON recipe to reuse the sequence. Motions stay unchanged.",
                       "可保存 JSON 串联清单供下次使用。原动作保持不变。", "JSON で保存して再利用できます。元のモーションは変更しません。")),
        ft.Text(status or _issue(issue), color=palette.danger.fg, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS)
        if status or issue else note(shell, tr(f"{count} takes · {reel.duration:.3f} s", f"{count} 段 · 共 {reel.duration:.3f} 秒",
                                                f"{count} クリップ · 計 {reel.duration:.3f} 秒"))]
    export = ft.FilledButton(tr("Preview and export", "预览与导出", "プレビューと書き出し"), key="take-settings",
                             icon=AppIcon.EXPORT, disabled=bool(issue), on_click=begin)

    if reel:
        t = min(position, reel.duration)
        picture = Canvas(trial, reel, None, t, space.picture, space.height, playing, None)
        seek = transport(
            icon(AppIcon.STOP if playing else AppIcon.START, tr("Loop preview (4 s)", "循环试看 4 秒", "4秒ループ再生"),
                 lambda: play(not playing), key="sequence-play", style=play_style(shell) if studio else None),
            ft.Slider(expand=True, key="sequence-time", value=t, min=0., max=reel.duration,
                      on_change=lambda e: remember(draft, e.control.value)),
            f"{t:.2f} / {reel.duration:.2f} s", [export] if studio else None)
        strip = [seek, _timeline(shell, reel, index, t, space.deck if studio else space.picture, select, named=studio)]
        if studio:
            strip.insert(1, ruler(shell, reel.duration, t, space.deck, lambda at: remember(draft, at), key="sequence-ruler"))
    else:
        picture = ft.Container(width=space.picture, height=space.height, alignment=ft.Alignment.CENTER,
                               content=ft.Text(_issue(issue), color=palette.danger.fg, text_align=ft.TextAlign.CENTER))
        strip = [ft.Container(height=Size.TOUCH_TARGET, content=ft.Row(alignment=ft.MainAxisAlignment.END, controls=[export])),
                 note(shell, _issue(issue))] if studio else []

    # The fields keep their place in the tree when a keyboard makes the window short,
    # or the one being typed in would lose its focus.
    shelved = bool(space.shelf)
    inspector = pane(shell, framed=studio, expand=True, padding=Space.MD if studio else 0, content=ft.Column(
        scroll=ft.ScrollMode.AUTO, spacing=Space.SM if layout.side_panel else Space.XS, controls=[
            empty() if shelved else adding, empty() if shelved else listed, empty() if shelved else tools,
            ft.Column(tight=True, spacing=Space.SM if layout.side_panel else Space.XS, controls=controls)]))
    deck = empty()
    if layout.side_panel:
        shelf, bar = empty(), empty()
        if shelved:
            shelf = pane(shell, width=space.shelf, padding=Space.MD, content=ft.Column(spacing=Space.SM, controls=[
                heading(shell, AppIcon.MONTAGE, tr(f"Takes ({count})", f"片段 ({count})", f"クリップ ({count})")),
                adding, listed, tools]))
        if studio:
            bar = ft.Container(height=Size.TOUCH_TARGET, content=ft.Row(spacing=0, controls=[
                *history, ft.Container(expand=True), *files]))
            deck = pane(shell, expand=True, padding=ft.Padding.symmetric(horizontal=Space.SM, vertical=Space.XS),
                        content=ft.Column(spacing=0, scroll=ft.ScrollMode.ADAPTIVE, controls=strip))
        view = pane(shell, framed=studio, well=True, width=space.stage, padding=ft.Padding.symmetric(horizontal=Space.SM) if studio else 0,
                    content=ft.Column(spacing=0 if studio else Space.XS, scroll=None if studio else ft.ScrollMode.AUTO,
                                      controls=[bar, picture, *([] if studio else strip)]))
        body = ft.Row(height=space.top if studio else None, expand=not studio, vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                      spacing=Space.SM if studio else Space.MD, controls=[shelf, view, inspector])
    else:
        playback = ft.Column(tight=True, spacing=Space.XS, visible=not layout.fold_preview, controls=[picture, *strip])
        body = ft.Column(expand=True, spacing=Space.XS, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[playback, inspector])
    footer = empty() if studio else ft.Row(alignment=ft.MainAxisAlignment.END, controls=[export])
    return ft.Column(expand=True, spacing=Space.SM if studio else Space.XS, disabled=working, controls=[
        body, deck, ft.ProgressBar() if working else ft.Divider(height=1, visible=not studio), footer])
