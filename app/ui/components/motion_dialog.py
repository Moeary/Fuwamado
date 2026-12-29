"""Timeline commands that act on one full motion or a set of imported clips."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

import flet as ft

from ... import edition
from ...core import motion_edit, motion_files, voice
from ...core.animation_render import safe_name
from ...core.models import LIVE2D
from ...i18n import tr
from ...studio import toolchain
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note
from .retarget_dialog import MappingEditor, MappingTrial


def _field(label, value, update, *, width=None):
    return ft.TextField(label=label, value=value, dense=True, width=width, on_change=lambda e: update(e.control.value or ""))


def _footer(shell, problem, label, action, *, disabled=False, busy=False):
    return ft.Column(tight=True, spacing=Space.XS, controls=[
        *([ft.Text(problem, color=palette_for(shell.page).danger.fg, selectable=True)] if problem else []),
        ft.Row(wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog(), disabled=busy),
            ft.FilledButton(label, on_click=action, disabled=disabled or busy)])])


def _current(shell, doc, name):
    return shell.editor.doc is doc and shell.editor.state.animation == name and not shell.editor.state.busy


def _dialog(shell, title, view, *args, empty=False):
    store = shell.editor
    if store.doc is None or store.state.busy or (not empty and not store.state.animation):
        return
    store.pause()
    shell.page.show_dialog(ft.AlertDialog(modal=True, scrollable=True, title=ft.Text(title),
                           content=component_content(view, store.doc, store.state.animation, *args)))


def show_timing(shell):
    _dialog(shell, tr("Motion settings", "动作属性与变速", "モーション設定と伸縮"), TimingEditor)


def show_markers(shell):
    _dialog(shell, tr("Motion events", "动作事件", "モーションイベント"), EventEditor)


def show_import(shell, clips):
    _dialog(shell, tr("Import motions", "导入动作", "モーションの読み込み"), ImportEditor, clips, empty=True)


@ft.component
def TimingEditor(doc, name):
    shell = use_shell()
    if not _current(shell, doc, name):
        return ft.Container()
    old = motion_edit.timing(doc.session, name)
    live = shell.editor.state.kind == LIVE2D
    sound = doc.session.sound(name) if live else ""
    can_stretch = bool(sound and not edition.in_browser() and toolchain.find_ffmpeg())
    transitions = motion_edit.fade_times(doc.session, name) if live else (None, None)
    defaults = tuple("" if v is None else str(v) for v in transitions)
    fade_in, set_in = ft.use_state(defaults[0])
    fade_out, set_out = ft.use_state(defaults[1])
    sync, set_sync = ft.use_state(can_stretch)
    busy, set_busy = ft.use_state(False)
    length, set_length = ft.use_state(str(old.duration))
    rate, set_rate = ft.use_state(str(old.fps))
    repeat, set_repeat = ft.use_state(old.loop)
    stretch, set_stretch = ft.use_state(True)
    problem, set_problem = ft.use_state("")
    target, fades = None, {}
    try:
        candidate = motion_edit.Timing(float(length), float(rate), repeat)
        candidate.validate()
        for key, text, default in zip(motion_edit.FADES, (fade_in, fade_out), defaults, strict=True):
            if text != default:
                value = float(text) if text.strip() else None
                if value is not None and not 0 <= value <= 3600:
                    raise ValueError
                fades[key] = value
        target = candidate
    except REFUSED:
        pass
    retime = bool(sound and stretch and target and old.duration > 0 and target.duration != old.duration)

    async def apply(_event):
        if target and not busy and _current(shell, doc, name):
            set_busy(True)
            try:
                data = await asyncio.to_thread(voice.retime, sound, old.duration, target.duration) if retime and sync else None
                if _current(shell, doc, name):
                    shell.editor.set_timing(target, stretch=stretch, fades=fades, sound=data)
                    shell.dismiss_dialog()
            except REFUSED as exc:
                set_busy(False)
                set_problem(str(exc))

    def factor(speed):
        return ft.TextButton(f"{speed:g}×", disabled=not old.duration, on_click=lambda _e: set_length(str(old.duration / speed)))

    detail = tr("All tracks, handles and events move together.", "所有轨道、曲线手柄与事件按比例移动。", "全トラック、ハンドル、イベントを一緒に伸縮します。") if stretch else tr(
        "Keep key times. A shorter duration must still include every key.", "保留关键帧时间，缩短时需容纳所有关键帧和事件。", "キーの時刻を保ちます。すべてのキーを含む長さが必要です。")
    summary = (tr("Check duration, FPS and fades.", "请检查时长、帧率及淡入淡出时间。", "長さ、FPS、フェードを確認してください。") if not target else
               tr(f"{round(target.duration * target.fps)} frames", f"约 {round(target.duration * target.fps)} 帧", f"約 {round(target.duration * target.fps)} フレーム"))
    return ft.Column(width=shell.state.layout.dialog_width(460), tight=True, spacing=Space.MD, controls=[
        ft.Text(name, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
        ft.Row(wrap=True, controls=[_field(tr("Duration (s)", "时长（秒）", "長さ（秒）"), length, set_length, width=148),
                                    _field("FPS", rate, set_rate, width=110), note(shell, summary)]),
        ft.Checkbox(label=tr("Stretch the entire motion", "整段伸缩", "全体を伸縮"), value=stretch, on_change=lambda e: set_stretch(e.control.value)),
        *([ft.Row(spacing=0, wrap=True, controls=[factor(v) for v in (.25, .5, 1, 1.5, 2)])] if stretch else []),
        note(shell, detail),
        *([ft.Checkbox(key="stretch-audio", label=tr("Stretch audio without changing pitch", "保持音高同步拉伸配音", "音程を変えずに音声も伸縮"),
                       value=sync, disabled=not can_stretch or busy, on_change=lambda e: set_sync(e.control.value)),
           *([] if sync else [note(shell, tr("The original audio speed will be kept. Sync requires FFmpeg.",
               "配音保持原速。同步拉伸需要 FFmpeg。", "音声は元の速度のままです。同期には FFmpeg が必要です。"))])] if retime else []),
        *([ft.Row(wrap=True, controls=[
            _field(tr("Fade in (s)", "淡入（秒）", "フェードイン（秒）"), fade_in, set_in, width=145),
            _field(tr("Fade out (s)", "淡出（秒）", "フェードアウト（秒）"), fade_out, set_out, width=145)]),
           note(shell, tr("Used for Cubism playback. Blank uses the SDK default, 0 disables the transition. Key editing shows the full pose.",
                          "用于 Cubism 播放。留空采用 SDK 默认值，0 关闭过渡。编辑时显示完整关键帧姿势。",
                          "Cubism 再生時に適用されます。空欄は既定、0 は無効です。編集時はキーの値を表示します。"))] if live else []),
        ft.Checkbox(label=tr("Motion loop flag", "动作循环标记", "ループ指定"), value=repeat, on_change=lambda e: set_repeat(e.control.value)),
        *([note(shell, tr("Spine gets a hold key at the end when needed. The project keeps your authored keys.",
                          "导出时按需补上末帧以保留时长。重新打开工程时只显示手动编辑的帧。",
                          "長さを保つため必要に応じて最終キーを補います。プロジェクトでは編集したキーだけを表示します。"))]
          if shell.editor.state.kind != LIVE2D else []),
        *([ft.ProgressBar()] if busy else []),
        _footer(shell, problem, tr("Apply", "应用", "適用"), apply, disabled=target is None, busy=busy)])


@dataclass(frozen=True)
class _Event:
    index: int | None
    seconds: str
    value: str = ""
    integer: str = ""
    number: str = ""
    text: str = ""


@ft.component
def EventEditor(doc, name):
    shell = use_shell()
    if not _current(shell, doc, name):
        return ft.Container()
    store, layout = shell.editor, shell.state.layout
    live = store.state.kind == LIVE2D
    rows = motion_edit.markers(doc.session, name)
    draft, update = ft.use_state(_Event(None, str(store.time)))
    problem, set_problem = ft.use_state("")
    palette = palette_for(shell.page)
    editing = draft.index is not None

    def load(i):
        set_problem("")
        if i is None:
            update(_Event(None, str(store.time)))
            return
        row = rows[i]
        store.locate(row.time)
        update(_Event(i, str(row.time), row.value, "" if row.integer is None else str(row.integer),
                      "" if row.number is None else str(row.number), row.text or ""))

    def apply(*, remove=False):
        if not _current(shell, doc, name):
            return
        try:
            item = None if remove else motion_edit.Marker(float(draft.seconds), draft.value,
                    int(draft.integer) if draft.integer else None, float(draft.number) if draft.number else None, draft.text or None)
            store.set_marker(draft.index, item)
            shell.dismiss_dialog()
        except REFUSED as exc:
            set_problem(str(exc))

    def field(label, prop, width=None):
        return _field(label, getattr(draft, prop), lambda v: update(replace(draft, **{prop: v})), width=width)

    def line(i, row):
        return ft.Container(key=f"marker:{i}", on_click=lambda _e: load(i), border_radius=Radius.CONTROL, padding=Space.SM,
                            bgcolor=palette.lowest if draft.index == i else None, content=ft.Row(controls=[
            ft.Text(f"{row.time:.3f}s", width=88, style=text_style(TYPE.meta)),
            ft.Text(row.value, expand=True, overflow=ft.TextOverflow.ELLIPSIS, max_lines=1, tooltip=row.value)]))

    label = tr("User data", "用户数据", "ユーザーデータ") if live else tr("Event name", "事件名", "イベント名")
    width = layout.dialog_width(490)
    return ft.Column(width=width, tight=True, spacing=Space.MD, controls=[
        note(shell, tr("Select a marker to jump there and edit it.", "点选事件可跳转至对应时刻并编辑。", "イベントを選んで移動・編集できます。") if rows else
             tr("The new event starts at the playhead.", "新事件默认位于播放头。", "再生ヘッドにイベントを追加します。")),
        *([ft.Container(width=width, height=min(196, max(82, layout.height - 530), 44 * len(rows)),
                        content=ft.ListView(controls=[line(i, r) for i, r in enumerate(rows)], spacing=0))] if rows else []),
        ft.Row(wrap=True, controls=[field(tr("Time (s)", "时间（秒）", "時刻（秒）"), "seconds", 140),
            ft.TextButton(tr("At playhead", "取播放头时间", "再生ヘッド"), on_click=lambda _e: update(replace(draft, seconds=str(store.time)))),
            *([ft.IconButton(AppIcon.ADD, tooltip=tr("New event", "新建事件", "新しいイベント"), on_click=lambda _e: load(None)),
               ft.IconButton(AppIcon.DELETE, tooltip=tr("Delete event", "删除事件", "削除"), on_click=lambda _e: apply(remove=True))] if editing else [])]),
        field(label, "value"),
        *([] if live else [
            ft.Row(wrap=True, controls=[field("Int", "integer", 122), field("Float", "number", 122)]),
            field(tr("String (optional)", "字符串（选填）", "文字列（任意）"), "text"),
            note(shell, tr("Leave a field empty to inherit the event default.", "留空时沿用事件的默认值。", "空欄はイベントの既定値を使います。"))]),
        _footer(shell, problem, tr("Update", "更新事件", "変更") if editing else tr("Add", "添加事件", "追加"),
                lambda _e: apply(), disabled=not draft.value.strip())])


def _suggestions(doc, clips) -> tuple[str, ...]:
    taken = set(doc.animations())
    if doc.session.project.kind == "live2d":
        taken.update(doc.session.original_document["FileReferences"].get("Motions", {}))
    suggestions = []
    for clip in clips:
        base = safe_name(clip.name)[:120]
        proposed = base
        suffix = 1
        while proposed in taken:
            suffix += 1
            proposed = f"{base}_{suffix}"
        suggestions.append(proposed)
        taken.add(proposed)
    return tuple(suggestions)


@ft.component
def ImportEditor(doc, name, clips):
    shell = use_shell()
    if not _current(shell, doc, name):
        return ft.Container()
    planned, set_names = ft.use_state(_suggestions(doc, clips))
    choice, set_choice = ft.use_state(0)
    all_clips, set_all = ft.use_state(False)
    matching, set_matching = ft.use_state(False)
    trial, set_trial = ft.use_state(None)
    problem, set_problem = ft.use_state("")
    clip = clips[choice]
    options = clip.settings
    jobs = tuple((c, planned[i].strip()) for i, c in enumerate(clips) if all_clips or i == choice)
    missing = sorted({v for c, _ in jobs for v in motion_files.unmatched(doc.session, c)})

    def apply(_event):
        if _current(shell, doc, name):
            try:
                shell.editor.import_motions(jobs, only_matching=matching)
                shell.dismiss_dialog()
            except REFUSED as exc:
                set_problem(str(exc))

    def update(text):
        set_names((*planned[:choice], text, *planned[choice + 1:]))

    def transfer(_e):
        try:
            set_trial(MappingTrial(shell.editor, clip))
            set_problem("")
        except REFUSED as exc:
            set_problem(str(exc))

    if trial:
        return MappingEditor(trial, planned[choice], update, lambda: set_trial(None))

    width = shell.state.layout.dialog_width(480)
    return ft.Column(width=width, tight=True, spacing=Space.MD, controls=[
        ft.Dropdown(value=str(choice), width=width, dense=True, menu_height=300, label=tr("Source clip", "来源动作", "元のモーション"),
                    on_select=lambda e: set_choice(int(e.control.value)), options=[
            ft.DropdownOption(key=str(i), text=c.name) for i, c in enumerate(clips)]),
        note(shell, f"{clip.family}  ·  {options.duration:g} s  ·  {options.fps:g} fps"),
        _field(tr("New name", "导入后的名称", "新しい名前"), planned[choice], update),
        ft.TextButton(tr("Map numeric tracks…", "映射数值轨道…", "数値トラックを対応付け…"), icon=AppIcon.MIXER,
                      key="remap-open", disabled=all_clips, on_click=transfer),
        *([ft.Checkbox(label=tr("Import all as a single undo step", "一次导入全部，可一步撤销", "全件読み込み、一括で元に戻せます"),
                       value=all_clips, on_change=lambda e: set_all(e.control.value))] if len(clips) > 1 else []),
        *([note(shell, tr("Unknown parameters", "未匹配的参数", "一致しないパラメータ") + " · " + ", ".join(missing[:10])),
           ft.Checkbox(label=tr("Skip unmatched parameters", "跳过未匹配的参数", "一致しないパラメータを除外"),
                       value=matching, on_change=lambda e: set_matching(e.control.value))] if missing else []),
        _footer(shell, problem, tr(f"Import ({len(jobs)})", f"导入（{len(jobs)}）", f"読み込む（{len(jobs)}）"), apply,
                disabled=bool(missing and not matching) or not all(n for _, n in jobs))])
