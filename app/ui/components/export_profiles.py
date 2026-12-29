"""Manage local delivery profiles without closing the export form."""
from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from ... import edition
from ...core.export_profiles import Profile, Profiles
from ...i18n import tr
from ...paths import app_data_dir
from ...studio.animation_export import VIDEO_FORMATS
from ..icons import AppIcon
from ..services import pickers
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import PICTURE_GROUNDS, Size, Space
from .form import note, scroll_form, text_input


def _load(shell):
    return Profiles.local(shell.library.library, app_data_dir() / "export_profiles.json")


def _summary(item, aspect):
    options = item.apply(item.options, aspect)
    dimensions = f"{options.width} × {options.height}"
    speed = "" if item.still else f" · {options.fps:g} FPS"
    fmt = "PNG" if item.still else options.format.upper()
    background = options.background or (PICTURE_GROUNDS["white"] if options.format == "mp4" else tr("Alpha", "透明", "透過"))
    return f"{fmt} · {dimensions}{speed} · {background}"


@ft.component
def ProfilesPage(initial, options, keep_view, linked, aspect, can_save, apply, back):
    shell = use_shell()
    still = options.format == "pose"
    book, change = ft.use_state(initial)
    chosen, select = ft.use_state(None)
    label, name = ft.use_state("")
    issue, report = ft.use_state("")
    items = [p for p in book.entries if p.still == still]
    picked = chosen if chosen in items else next(iter(items), None)
    unsupported = picked and edition.in_browser() and picked.options.format in VIDEO_FORMATS

    def add(_e):
        try:
            result = book.add(Profile.capture(label, options, keep_view, linked))
            change(result)
            select(result.entries[-1])
            name("")
            report("")
        except REFUSED as exc:
            report(str(exc))

    def remove(_e):
        change(Profiles(tuple(p for p in book.entries if p != picked)))
        select(None)
        report("")

    async def load(_e):
        try:
            paths = await pickers.pick_files(tr("Import presets", "合并预设", "プリセットを読み込む"), ["json"], multiple=False)
            if paths:
                incoming = await asyncio.to_thread(Profiles.load, Path(paths[0]))
                result = book.merge(incoming)
                change(result)
                select(next((p for p in result.entries[len(book.entries):] if p.still == still), picked))
                report("")
        except REFUSED as exc:
            report(str(exc))

    async def save(_e):
        try:
            path = await shell._export_file(tr("Export presets", "导出预设", "プリセットを書き出す"), "Fuwamado.profiles", ".json")
            if path:
                await asyncio.to_thread(book.save, path)
                await shell.saved(tr("Presets exported", "预设已导出", "書き出しました"), path)
        except REFUSED as exc:
            report(str(exc))

    def finish(use):
        try:
            if book != initial:
                if not shell.library.available():
                    return
                if not shell.library.library.put_collection("export_profiles", book.data(), expected=initial.data()):
                    raise ValueError(tr("Presets changed. Reopen to merge.", "预设已被更改，请重新打开后合并。", "プリセットが変更されました。開き直してください。"))
                if shell.library.on_change:
                    shell.library.on_change()
            if use:
                apply(picked)
            back()
        except REFUSED as exc:
            report(str(exc))

    palette = palette_for(shell.page)
    title = tr("Pose presets", "姿态导出预设", "ポーズのプリセット") if still else tr("Animation presets", "动画导出预设", "アニメのプリセット")
    controls = [
        ft.Text(title, weight=ft.FontWeight.BOLD),
        note(shell, tr("Locked sizes adapt the long edge. Range, speed, layers and audio stay with this job.",
                       "锁定宽高比时按长边适配。保留当前选区、倍速、图层素材和音轨。",
                       "比率を固定すると長辺を維持。範囲・速度・レイヤー素材・音声は引き継ぎます。")),
        ft.Row(spacing=Space.XS, controls=[
            text_input(shell, tr("Name this preset", "当前设置命名为", "現在の設定名"), label, key="profile-name",
                       expand=True, on_change=name, disabled=not can_save),
            ft.TextButton(tr("Add", "添加", "追加"), key="profile-add", icon=AppIcon.ADD, on_click=add,
                          disabled=not can_save or not label.strip())])]
    if items:
        controls += [
            ft.Row(spacing=Space.XS, controls=[
                ft.Dropdown(key="profile-list", label=title, dense=True, menu_height=240, expand=True,
                            value=str(items.index(picked)), options=[ft.DropdownOption(key=str(i), text=p.name) for i, p in enumerate(items)],
                            on_select=lambda e: select(items[int(e.control.value)])),
                ft.IconButton(icon=AppIcon.DELETE, on_click=remove, key="profile-remove", tooltip=tr("Remove preset", "删除预设", "プリセットを削除"))]),
            note(shell, _summary(picked, aspect))]
        if unsupported:
            controls.append(note(shell, tr("Video needs the desktop or server edition.", "视频预设仅可在桌面版或服务端使用。", "動画はデスクトップ・サーバー版のみです。")))
    controls += [
        ft.Row(spacing=Space.XS, wrap=True, controls=[
            ft.TextButton(tr("Merge…", "合并…", "取り込み…"), icon=AppIcon.UPLOAD, key="profiles-import", on_click=load),
            ft.TextButton(tr("Export all…", "导出全部…", "すべて書き出す…"), icon=AppIcon.DOWNLOAD, key="profiles-export",
                          on_click=save, disabled=not book.entries),
            note(shell, f"{len(book.entries)} / 128")])]
    if issue:
        controls.append(ft.Text(issue, color=palette.danger.fg))
    controls.append(ft.Row(spacing=Space.XS, alignment=ft.MainAxisAlignment.END, wrap=True, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), key="profiles-cancel", on_click=lambda _e: back()),
        ft.TextButton(tr("Save", "保存", "保存"), key="profiles-save", on_click=lambda _e: finish(False), disabled=book == initial),
        ft.FilledButton(tr("Save and use", "保存并套用", "保存して適用") if book != initial else tr("Apply", "套用", "適用"),
                        key="profile-apply", disabled=not picked or bool(unsupported), on_click=lambda _e: finish(True))]))
    return scroll_form(shell, Size.DIALOG_MAX_WIDTH, controls, height=415)


def open_profiles(shell, show):
    try:
        show(_load(shell))
    except REFUSED as exc:
        shell.notify("error", tr("Cannot open presets", "预设读取失败", "プリセットを開けません"), str(exc))
