"""Keyframe overview with per-track navigation and a single edit across checked tracks."""
from __future__ import annotations

import math

import flet as ft
import flet.canvas as cv

from ...i18n import tr
from ...presentation import keyblocks, playback
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .form import note


def _actions():
    return {
        "copy": tr("Copy keys", "复制关键帧", "キーをコピー"),
        "cut": tr("Cut keys", "剪切关键帧", "キーを切り取り"),
        "shift": tr("Shift by frames", "按帧平移", "フレーム移動"),
        "stretch": tr("Stretch from start", "以起点为中心伸缩", "開始点から伸縮"),
        "reverse": tr("Reverse in range", "区间内反转", "範囲を反転"),
        "snap": tr("Snap to frame grid", "对齐到整帧", "フレームに揃える"),
        "offset": tr("Offset values", "数值偏移", "値を加算"),
        "linear": tr("Linear interpolation", "线性插值", "リニア補間"),
        "bezier": tr("Ease in and out", "缓入缓出", "イーズイン・アウト"),
        "stepped": tr("Stepped interpolation", "阶梯插值", "ステップ補間"),
        "delete": tr("Delete keys", "删除关键帧", "キーを削除"),
    }


@ft.component
def DopeSheet(doc, name, revision, rows):
    shell = use_shell()
    store = shell.editor
    if store.doc is not doc or store.state.animation != name or store.state.revision != revision or store.duration <= 0:
        return ft.Container()
    layout = shell.state.layout
    first, last = playback.clip(store.state.play_range, store.duration)
    query, set_query = ft.use_state("")
    chosen, set_chosen = ft.use_state(frozenset(i for i, (track, _) in enumerate(rows) if store.track == track))
    low, set_low = ft.use_state(f"{first:.12g}")
    high, set_high = ft.use_state(f"{last:.12g}")
    mode, set_mode = ft.use_state("copy")
    amount, set_amount = ft.use_state("1")
    palette = palette_for(shell.page)
    width = layout.dialog_width(860)
    bar_width = max(68, int(width * (.43 if layout.compact else .56)))
    fields = {"shift": tr("Frames ±", "帧数 ±", "フレーム ±"), "stretch": tr("Scale", "倍数", "倍率"),
              "offset": tr("Amount ±", "偏移 ±", "加算 ±")}
    options = _actions()
    invalid = False
    try:
        start, end, number = float(low), float(high), float(amount) if mode in fields else 0.0
        if not (0 <= start <= end <= store.duration + 1e-8 and math.isfinite(number) and (mode != "stretch" or number > 0)):
            raise ValueError
    except ValueError:
        invalid = True
        start, end, number = first, last, 0.0
    span = start, min(end, store.duration)
    visible = [i for i, (t, _) in enumerate(rows) if all(
        word in f"{t.label} {t.key}".casefold() for word in query.casefold().split())]
    count = sum(len(keyblocks.indices(rows[i][1], span)) for i in chosen)

    def toggle(i):
        set_chosen(chosen ^ {i})

    def valid():
        if store.doc is doc and store.state.animation == name and store.state.revision == revision and not store.state.busy:
            return True
        shell.dismiss_dialog()
        shell.notify("warning", tr("Reopen the timeline after the changes.", "动作已更改，请重新打开关键帧总览。", "変更後のタイムラインを開き直してください。"))
        return False

    def locate(track, frames, at):
        if not valid():
            return
        shell.dismiss_dialog()
        doc.focus_track(track)
        store.locate(min(frames, key=lambda f: abs(f["time"] - at))["time"])

    def x(t):
        return 4 + t / store.duration * (bar_width - 8)

    def line(i):
        track, frames = rows[i]
        color = palette.primary if i in chosen else palette.on_surface_variant
        marks = [cv.Rect(x(start), 0, x(span[1]) - x(start), 26, paint=ft.Paint(color=ft.Colors.with_opacity(.12, palette.primary))),
                 cv.Line(4, 13, bar_width - 4, 13, paint=ft.Paint(color=palette.outline_variant))]
        # Coalesce dots closer than a screen pixel without collapsing the underlying keys.
        for point in sorted({round(x(f["time"])) for f in frames}):
            marks.append(cv.Circle(point, 13, 3, paint=ft.Paint(color=color)))
        cursor = x(store.time)
        marks.append(cv.Line(cursor, 0, cursor, 26, paint=ft.Paint(color=palette.danger.fg, stroke_width=1.5)))

        def seek(event):
            locate(track, frames, (event.local_position.x - 4) / (bar_width - 8) * store.duration)

        return ft.Row(key=f"track:{i}", spacing=Space.XS, controls=[
            ft.Checkbox(value=i in chosen, on_change=lambda _e: toggle(i)),
            ft.Container(expand=True, tooltip=track.label, on_click=lambda _e: locate(track, frames, store.time),
                         content=ft.Text(track.label, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.meta))),
            ft.GestureDetector(on_tap_up=seek, mouse_cursor=ft.MouseCursor.CLICK, content=ft.Container(
                width=bar_width, height=26, border_radius=Radius.CONTROL, bgcolor=palette.lowest,
                content=cv.Canvas(shapes=marks, width=bar_width, height=26)))])

    def execute(_event):
        if not invalid and count and valid() and store.keys.apply([rows[i][0] for i in sorted(chosen)], span, mode, number):
            shell.dismiss_dialog()

    def full(_event):
        set_low("0")
        set_high(f"{store.duration:.12g}")

    def field(label, value, update):
        return ft.TextField(label=label, value=value, dense=True, width=102, on_change=lambda e: update(e.control.value))

    picked = len(chosen)
    actions = [ft.Dropdown(dense=True, width=190, value=mode, options=[ft.DropdownOption(key=k, text=v) for k, v in options.items()],
                           on_select=lambda e: set_mode(e.control.value))]
    if mode in fields:
        actions.append(field(fields[mode], amount, set_amount))
    detail = tr(f"{picked} tracks · {count} keys", f"{picked} 条轨道 · {count} 个关键帧", f"{picked} トラック · {count} キー")
    if invalid:
        detail = tr("Check the range and amount.", "请检查起止时间和数值。", "範囲と数値を確認してください。")
    return ft.Column(tight=True, width=width, spacing=Space.SM, controls=[
        ft.TextField(label=tr("Search tracks", "搜索轨道", "トラックを検索"), dense=True, value=query, prefix_icon=AppIcon.SEARCH,
                     on_change=lambda e: set_query(e.control.value or "")),
        ft.Row(wrap=True, spacing=Space.XS, controls=[
            ft.TextButton(tr("Select matching", "选中筛选结果", "一致する項目を選択"), on_click=lambda _e: set_chosen(chosen | frozenset(visible))),
            ft.TextButton(tr("Clear", "清空", "クリア"), on_click=lambda _e: set_chosen(frozenset())),
            note(shell, tr("Click a dot to edit its key", "点按圆点跳至关键帧", "点を選ぶとキーに移動します"))]),
        ft.Container(height=min(Size.SMALL_DIALOG, max(120, layout.height - 460)), width=width,
                     content=ft.ListView(controls=[line(i) for i in visible], spacing=0)),
        ft.Row(wrap=True, spacing=Space.SM, controls=[field(tr("From (s)", "从（秒）", "開始（秒）"), low, set_low),
                                                    field(tr("To (s)", "到（秒）", "終了（秒）"), high, set_high),
                                                    ft.IconButton(AppIcon.FIT, tooltip=tr("Entire motion", "全时段", "全区間"), on_click=full)]),
        ft.Row(wrap=True, spacing=Space.SM, controls=actions),
        note(shell, detail),
        ft.Row(alignment=ft.MainAxisAlignment.END, wrap=True, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog()),
            ft.FilledButton(options[mode], on_click=execute, disabled=invalid or not count)])])


def show_dope_sheet(shell) -> None:
    store = shell.editor
    doc, name = store.doc, store.state.animation
    if not name or not doc or store.state.busy or store.duration <= 0:
        return
    store.pause()
    rows = tuple((track, frames) for track in doc.curve_tracks(name) if (frames := doc.frames(name, track)))
    if not rows:
        shell.notify("info", tr("Add keys to the motion first.", "请先为动作添加关键帧。", "先にモーションにキーを追加してください。"))
        return
    title = tr("Keyframe overview", "关键帧总览", "キー一覧")
    shell.page.show_dialog(ft.AlertDialog(modal=True, scrollable=True, title=ft.Text(title),
                                          content=component_content(DopeSheet, doc, name, store.state.revision, rows)))
