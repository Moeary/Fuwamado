"""Settings: appearance, library folders, rendering, runtimes and about."""
from __future__ import annotations

import flet as ft

from ...config import RENDER_FPS, RENDER_SCALES, app_config
from ...core.runtimes import SPINE_VERSIONS
from ...i18n import tr
from ...paths import app_data_dir
from ...version import __version__
from ..components.form import badge, choice, group, row
from ..components.page_frame import page_frame
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..tokens import Size, Space

LANGUAGE_NAMES = {"zh": "简体中文", "en": "English", "ja": "日本語"}


def _folders(shell) -> list[ft.Control]:
    store = shell.library
    run = shell.page.run_task
    rows = [row(shell, folder, ft.IconButton(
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
    ready = tr("Ready", "可用", "利用可能")
    live2d = badge(shell, ready, "success") if status.live2d else ft.FilledButton(
        tr("Set up", "启用", "有効化"), on_click=lambda _e: shell.page.run_task(shell.set_up_live2d))
    return [
        row(shell, "Spine", ft.Row(tight=True, spacing=Space.XS,
                                    controls=[badge(shell, v, "success" if v in status.spine else "warning") for v in SPINE_VERSIONS])),
        row(shell, "Live2D Cubism 3–5", live2d, "" if status.live2d else tr(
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
        group(shell, tr("Appearance", "外观", "外観"), [
            row(shell, tr("Theme", "主题", "テーマ"), choice(state.theme_mode, {
                "auto": tr("System", "跟随系统", "システム"), "light": tr("Light", "浅色", "ライト"),
                "dark": tr("Dark", "深色", "ダーク")}, shell.set_theme_mode)),
            row(shell, tr("Language", "语言", "言語"), choice(state.language, LANGUAGE_NAMES, shell.set_language)),
        ]),
        group(shell, tr("Library folders", "资源库文件夹", "ライブラリのフォルダー"), _folders(shell)),
        group(shell, tr("Rendering", "渲染", "レンダリング"), [
            row(shell, tr("Frame rate", "帧率", "フレームレート"), choice(
                app_config.get("render_fps"), {v: f"{v}" for v in RENDER_FPS},
                lambda v: shell.set_rendering("render_fps", v))),
            row(shell, tr("Resolution", "分辨率倍率", "解像度"), choice(
                app_config.get("render_scale"), {v: f"{v:g}×" for v in RENDER_SCALES},
                lambda v: shell.set_rendering("render_scale", v)),
                tr("2× is sharp on high-density screens and costs more.", "2× 在高分屏上更清晰，开销也更大。",
                   "2× は高精細画面で鮮明ですが、負荷も増えます。")),
        ]),
        group(shell, tr("Runtimes", "运行时", "ランタイム"), _runtimes(shell)),
        group(shell, tr("About", "关于", "情報"), [
            row(shell, f"Fuwamado {__version__}"),
            row(shell, tr("Data folder", "数据文件夹", "データフォルダー"), hint=str(app_data_dir())),
        ]),
    ]
    return page_frame(shell, tr("Settings", "设置", "設定"), ft.ListView(
        expand=True, spacing=Space.XL, padding=ft.Padding.only(bottom=Space.XXL), controls=groups),
        max_width=Size.FORM_MAX_WIDTH + 2 * state.layout.page_padding)
