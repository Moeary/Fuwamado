"""Settings: appearance, library folders, rendering, runtimes and about."""
from __future__ import annotations

import flet as ft

from ...config import RENDER_FPS, RENDER_SCALES, app_config
from ...core.runtimes import SPINE_VERSIONS
from ...i18n import tr
from ...paths import app_data_dir
from ...version import __version__
from ..components.page_frame import page_frame
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

LANGUAGE_NAMES = {"zh": "简体中文", "en": "English", "ja": "日本語"}


def _group(shell, title: str, rows: list[ft.Control]) -> ft.Control:
    palette = palette_for(shell.page)
    return ft.Column(tight=True, spacing=Space.SM, controls=[
        ft.Text(title, style=text_style(TYPE.label, color=palette.on_surface_variant)),
        ft.Container(bgcolor=palette.card, border=ft.Border.all(1, palette.outline_variant), border_radius=Radius.CARD,
                     padding=ft.Padding.symmetric(horizontal=Space.LG, vertical=Space.SM),
                     content=ft.Column(tight=True, spacing=0, controls=rows)),
    ])


def _row(shell, title: str, control: ft.Control | None = None, hint: str = "") -> ft.Control:
    palette = palette_for(shell.page)
    texts = [ft.Text(title, style=text_style(TYPE.body))]
    if hint:
        texts.append(ft.Text(hint, style=text_style(TYPE.meta, color=palette.on_surface_variant), selectable=True))
    return ft.Container(padding=ft.Padding.symmetric(vertical=Space.SM), content=ft.Row(spacing=Space.LG, controls=[
        ft.Column(expand=True, tight=True, spacing=Space.XXS, controls=texts), *([control] if control else [])]))


def _choice(value, options: dict, on_change) -> ft.Control:
    """Exactly one of a few values; ``options`` maps each value to its label."""
    keys = {str(v): v for v in options}
    return ft.SegmentedButton(
        selected=[str(value)], show_selected_icon=False,
        segments=[ft.Segment(value=str(v), label=label) for v, label in options.items()],
        on_change=lambda e: on_change(keys[next(iter(e.control.selected))]))


def _folders(shell) -> list[ft.Control]:
    store = shell.library
    run = shell.page.run_task
    rows = [_row(shell, folder, ft.IconButton(
        icon=AppIcon.REMOVE, tooltip=tr("Remove from the library (files stay)", "移出资源库（不删除文件）",
                                        "ライブラリから外す（ファイルは残ります）"),
        on_click=lambda _e, f=folder: run(store.remove_folder, f))) for folder in store.state.folders]
    rows.append(ft.Row(controls=[ft.TextButton(tr("Add folder", "添加文件夹", "フォルダーを追加"), icon=AppIcon.ADD_FOLDER,
                                               on_click=lambda _e: run(shell.pick_folder))]))
    return rows


def _runtimes(shell) -> list[ft.Control]:
    status = shell.state.runtimes
    if status is None:
        return [ft.ProgressBar()]
    palette = palette_for(shell.page)

    def badge(text: str, on: bool) -> ft.Control:
        role = palette.success if on else palette.warning
        return ft.Container(bgcolor=role.bg, border_radius=Radius.BADGE,
                            padding=ft.Padding.symmetric(horizontal=Space.SM, vertical=Space.XXS),
                            content=ft.Text(text, style=text_style(TYPE.badge, color=role.fg)))

    ready = tr("Ready", "可用", "利用可能")
    live2d = badge(ready, True) if status.live2d else ft.FilledButton(
        tr("Set up", "启用", "有効化"), on_click=lambda _e: shell.page.run_task(shell.set_up_live2d))
    return [
        _row(shell, "Spine", ft.Row(tight=True, spacing=Space.XS,
                                    controls=[badge(v, v in status.spine) for v in SPINE_VERSIONS])),
        _row(shell, "Live2D Cubism 3–5", live2d, "" if status.live2d else tr(
            "You accept Live2D's agreements yourself; it needs the official SDK and a C++ compiler for now.",
            "需本人接受 Live2D 协议。目前还需要官方 SDK 和 C++ 编译器。",
            "ご自身で Live2D の契約に同意する必要があります。現在は公式 SDK と C++ コンパイラも必要です。")),
    ]


@ft.component
def SettingsPage():
    shell = use_shell()
    ft.use_state(shell.library.state)
    state = shell.state
    groups = [
        _group(shell, tr("Appearance", "外观", "外観"), [
            _row(shell, tr("Theme", "主题", "テーマ"), _choice(state.theme_mode, {
                "auto": tr("System", "跟随系统", "システム"), "light": tr("Light", "浅色", "ライト"),
                "dark": tr("Dark", "深色", "ダーク")}, shell.set_theme_mode)),
            _row(shell, tr("Language", "语言", "言語"), _choice(state.language, LANGUAGE_NAMES, shell.set_language)),
        ]),
        _group(shell, tr("Library folders", "资源库文件夹", "ライブラリのフォルダー"), _folders(shell)),
        _group(shell, tr("Rendering", "渲染", "レンダリング"), [
            _row(shell, tr("Frame rate", "帧率", "フレームレート"), _choice(
                app_config.get("render_fps"), {v: f"{v}" for v in RENDER_FPS},
                lambda v: shell.set_rendering("render_fps", v))),
            _row(shell, tr("Resolution", "分辨率倍率", "解像度"), _choice(
                app_config.get("render_scale"), {v: f"{v:g}×" for v in RENDER_SCALES},
                lambda v: shell.set_rendering("render_scale", v)),
                tr("2× is sharp on high-density screens and costs more.", "2× 在高分屏上更清晰，开销也更大。",
                   "2× は高精細画面で鮮明ですが、負荷も増えます。")),
        ]),
        _group(shell, tr("Runtimes", "运行时", "ランタイム"), _runtimes(shell)),
        _group(shell, tr("About", "关于", "情報"), [
            _row(shell, f"Fuwamado {__version__}"),
            _row(shell, tr("Data folder", "数据文件夹", "データフォルダー"), hint=str(app_data_dir())),
        ]),
    ]
    return page_frame(shell, tr("Settings", "设置", "設定"), ft.ListView(
        expand=True, spacing=Space.XL, padding=ft.Padding.only(bottom=Space.XXL), controls=groups),
        max_width=Size.FORM_MAX_WIDTH + 2 * state.layout.page_padding)
