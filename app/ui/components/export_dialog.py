"""The dialog of the animation export: format, size, rate, range and background."""
from __future__ import annotations

from dataclasses import replace

import flet as ft

from ... import edition
from ...core.animation_render import ExportOptions
from ...i18n import tr
from ...studio.animation_export import FORMATS, VIDEO_FORMATS, estimated_memory
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import PICTURE_GROUNDS, TYPE, Size, Space
from .form import choice, note, row

WHITE, BLACK, GREEN = (PICTURE_GROUNDS[name] for name in ("white", "black", "green"))


def _problem(name: str) -> str:
    return {
        "range": tr("The end must be after the start.", "结束时间须晚于开始时间。", "終了は開始より後にしてください。"),
        "size": tr("Sides must be 16 to 4096 pixels.", "边长须在 16 至 4096 像素之间。", "一辺は 16～4096 ピクセルにしてください。"),
        "frames": tr("Too many frames.", "帧数过多。", "フレーム数が多すぎます。"),
        "memory": tr("Needs too much memory: choose a smaller size, rate or range.", "所需内存过大：请减小尺寸、帧率或时长。",
                     "メモリが不足します。サイズ・レート・範囲を小さくしてください。"),
        "encoder": tr("Video needs ffmpeg. Install it or choose its file in the settings.",
                      "导出视频需要 ffmpeg，请安装或在设置中指定。", "動画には ffmpeg が必要です。設定で指定してください。"),
    }[name]


@ft.component
def ExportForm(player, start: float, end: float, speed: float, on_export):
    shell = use_shell()
    options, set_options = ft.use_state(lambda: ExportOptions(
        width=512, height=_height(player, 512), start=round(start, 3), end=round(end, 3), speed=speed))
    keep_view, set_keep_view = ft.use_state(False)
    palette = palette_for(shell.page)

    def number(name: str, label: str, kind=float, *, width: float = 110) -> ft.Control:
        value = getattr(options, name)

        def change(event: ft.Event) -> None:
            try:
                changed = kind(float(event.control.value))
            except ValueError:
                return
            changes = {name: changed}
            if name == "width":
                changes["height"] = _height(player, changed)
            set_options(replace(options, **changes))

        return ft.TextField(key=f"{name}:{options.width if name == 'height' else ''}", label=label, value=f"{value:g}",
                            width=width, dense=True, on_blur=change, on_submit=change)

    video = options.format in VIDEO_FORMATS
    problem = options.problem()
    background = options.background or (WHITE if options.format == "mp4" else "")
    labels = {"": tr("Transparent", "透明", "透明"), WHITE: tr("White", "白色", "白"),
              BLACK: tr("Black", "黑色", "黒"), GREEN: tr("Green", "绿幕", "緑")}
    if options.format == "mp4":
        labels.pop("")
    summary = tr(f"{options.frames} frames, about {estimated_memory(options.frames, options.width, options.height) >> 20} MB of memory",
                 f"{options.frames} 帧，约占用 {estimated_memory(options.frames, options.width, options.height) >> 20} MB 内存",
                 f"{options.frames} フレーム、メモリ約 {estimated_memory(options.frames, options.width, options.height) >> 20} MB")

    def begin(_event) -> None:
        shell.page.pop_dialog()
        shell.page.run_task(on_export, replace(options, background=background), keep_view)

    return ft.Column(tight=True, width=Size.DIALOG_MAX_WIDTH, spacing=Space.SM, controls=[
        row(shell, tr("Format", "格式", "形式"), choice(
            options.format, {f: "PNG" + tr(" sequence", " 序列", " 連番") if f == "png" else f.upper() if video or f != "webp" else "WebP"
                             for f in FORMATS if f not in VIDEO_FORMATS or not edition.in_browser()}, lambda f: set_options(replace(options, format=f)))),
        row(shell, tr("Size (pixels)", "尺寸（像素）", "サイズ（ピクセル）"), ft.Row(tight=True, controls=[
            number("width", tr("Width", "宽", "幅"), int), number("height", tr("Height", "高", "高さ"), int)])),
        row(shell, tr("Range (seconds)", "范围（秒）", "範囲（秒）"), ft.Row(tight=True, controls=[
            number("start", tr("From", "从", "開始")), number("end", tr("To", "到", "終了"))])),
        row(shell, tr("Rate and speed", "帧率与速度", "レートと速度"), ft.Row(tight=True, controls=[
            number("fps", "FPS"), number("speed", tr("Speed", "倍速", "速度"))])),
        row(shell, tr("Background", "背景", "背景"), choice(
            background, labels, lambda b: set_options(replace(options, background=b)))),
        ft.Checkbox(label=tr("Use the current zoom and position", "使用当前缩放与位置", "現在の拡大率と位置を使う"), value=keep_view,
                    on_change=lambda e: set_keep_view(bool(e.control.value))),
        note(shell, summary) if not problem else
        ft.Text(_problem(problem), style=text_style(TYPE.meta, color=palette.danger.fg)),
        ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.page.pop_dialog()),
            ft.FilledButton(tr("Export…", "导出…", "書き出す…"), disabled=bool(problem), on_click=begin)])])


def _height(player, width: int) -> int:
    """In the proportions of the picture on screen."""
    return max(16, round(width * player.height / player.width))


def show_export(shell, player, on_export, *, start: float = 0.0, end: float = 0.0, speed: float = 1.0) -> None:
    """``on_export(options, keep_view)`` runs after the user confirmed."""
    shell.page.show_dialog(ft.AlertDialog(
        modal=True, title=ft.Text(tr("Export animation", "导出动画", "アニメーションを書き出す")),
        content=component_content(ExportForm, player, start, end or 3.0, speed, on_export)))
