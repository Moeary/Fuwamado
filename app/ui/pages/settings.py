"""Settings: general with results, the editor, programs and runtimes, the AI assistant, about."""
from __future__ import annotations

import asyncio

import flet as ft

from ... import edition
from ...config import RENDER_FPS, RENDER_SCALES, TEXT_SCALES, app_config
from ...core.models import LIVE2D
from ...core.runtimes import SPINE_VERSIONS
from ...i18n import tr
from ...paths import app_data_dir
from ...studio import tool_install, toolchain
from ...studio.settings_manager import SettingsManager
from ...version import __version__
from .. import routes
from ..components import resident
from ..components.form import badge, choice, group, number_input, path_input, row
from ..components.model_card import LINKED, MANAGED, RECEIVED, source_label
from ..components.page_frame import page_frame
from ..components.phone import phone_row
from ..components.shortcut_list import ShortcutList
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..stores.convert import TARGETS
from ..stores.stage import runtime_message
from ..tokens import Size, Space
from .settings_mcp import McpPanel

LANGUAGE_NAMES = {"zh": "简体中文", "en": "English", "ja": "日本語"}
GENERAL, EDITOR, PROGRAMS, ASSISTANT, ABOUT = "general", "editor", "programs", "assistant", "about"


def _switch(shell, key: str, *, disabled: bool = False) -> ft.Switch:
    return ft.Switch(value=app_config.get(key), disabled=disabled, on_change=lambda e: shell.set_setting(key, bool(e.control.value)))


def _whole(shell, key: str, low: int, high: int) -> ft.Control:
    return number_input(shell, "", app_config.get(key), lambda v: shell.set_setting(key, max(low, min(high, int(v)))), digits=0)


# ── general ──────────────────────────────────────────────────────────────────


def _folders(shell) -> list[ft.Control]:
    store = shell.library
    run = shell.page.run_task
    if store.state.problem:
        return [row(shell, tr("Library unavailable", "资源库暂时不可用", "ライブラリを開けません"),
                    ft.TextButton(tr("Retry", "重新尝试", "再試行"), on_click=lambda _e: run(store.retry)), store.state.problem)]
    rows = []
    rows.append(row(shell, tr("Remember model playback", "记住各模型的播放设置", "モデルごとに再生設定を記憶"),
                    _switch(shell, "remember_playback"),
                    tr("Reopen library models with their motion, look, speed and flip.",
                       "下次打开库中模型时恢复动作、外观、速度和翻转。",
                       "次に開くとき、モーション・外観・速度・反転を復元します。")))
    for root in store.state.roots:
        label = root.label or root.path
        source = source_label(root.storage)
        detail = [source, root.path] if root.storage == LINKED else [source]
        if root.offline:
            detail.append(tr("Folder unavailable", "文件夹不可用", "接続できません"))
        elif root.missing:
            detail.append(tr(f"{root.missing} missing", f"{root.missing} 个缺失", f"{root.missing} 件がありません"))
        if root.archived:
            detail.append(tr("Archived · files and settings kept", "已归档，保留文件和设置", "アーカイブ済み・設定を保持"))
            control = ft.TextButton(tr("Restore", "恢复", "復元"), icon=AppIcon.UNDO,
                                    on_click=lambda _e, i=root.id: run(store.unarchive, i))
        else:
            detail.append(tr(f"{root.count} models", f"{root.count} 个模型", f"{root.count} 件"))
            remove = {LINKED: tr("Remove from library", "移出资源库", "ライブラリから外す"),
                      MANAGED: tr("Archive copy", "归档副本", "コピーをアーカイブ"),
                      RECEIVED: tr("Delete upload", "删除已上传文件", "アップロードを削除")}[root.storage]
            choices = []
            if root.storage == LINKED and not edition.remote():
                choices.append(ft.IconButton(icon=AppIcon.LINKED, tooltip=tr("Relink folder…", "重新定位文件夹…", "フォルダーを再指定…"),
                                             on_click=lambda _e, i=root.id: run(shell.relink_folder, i)))
            if not edition.remote() and not root.offline:
                choices.append(ft.IconButton(icon=AppIcon.FOLDER, tooltip=tr("Open folder", "打开所在文件夹", "フォルダーを開く"),
                                             on_click=lambda _e, p=root.path: run(shell.reveal, p)))
            choices.append(ft.IconButton(icon=AppIcon.REMOVE, tooltip=remove, on_click=lambda _e, p=root.path: run(shell.remove_folder, p)))
            control = ft.Row(tight=True, spacing=Space.XS, controls=choices)
        rows.append(row(shell, label, control, " · ".join(detail)))
    add = tr("Add ZIP", "添加 ZIP", "ZIP を追加") if edition.android() else tr("Add folder", "添加文件夹", "フォルダーを追加")
    choices = [ft.TextButton(add, icon=AppIcon.ADD_FOLDER, on_click=lambda _e: run(shell.pick_folder))]
    if not edition.remote():
        choices.append(ft.TextButton(tr("Copy to library", "复制入库", "ライブラリにコピー"), icon=AppIcon.COPY_FILES,
                                     on_click=lambda _e: run(shell.copy_models)))
    rows.append(ft.Row(wrap=True, controls=choices))
    if not edition.remote():
        busy = store.state.backing_up
        actions = [
            ft.OutlinedButton(tr("Backup…", "新建备份…", "バックアップ…"), key="library-backup", icon=AppIcon.SAVE,
                              disabled=busy or bool(store.state.scanning), on_click=lambda _: run(store.backup)),
            ft.TextButton(tr("Open data folder", "打开数据目录", "データフォルダーを開く"), icon=AppIcon.FOLDER,
                          on_click=lambda _: run(shell.reveal, app_data_dir()))]
        rows += [
            ft.Divider(height=Space.LG),
            row(shell, tr("Local backup", "本机备份", "ローカルバックアップ"), None,
                tr("Includes library.db, preferences, private copies and archives. External model folders stay linked.",
                   "包含数据库、设置、库内副本及归档。外部文件夹仅保留链接，原文件需另行备份。",
                   "データベース・設定・コピー・アーカイブを保存します。リンク元のファイルは別途保管してください。")),
            ft.Row(wrap=True, spacing=Space.MD, controls=actions)]
        if busy:
            rows.append(ft.ProgressBar())
    return rows


def _general(shell) -> list[ft.Control]:
    state = shell.state
    return [
        group(shell, tr("Appearance", "外观", "外観"), [
            row(shell, tr("Theme", "主题", "テーマ"), choice(state.theme_mode, {
                "auto": tr("System", "跟随系统", "システム"), "light": tr("Light", "浅色", "ライト"),
                "dark": tr("Dark", "深色", "ダーク")}, shell.set_theme_mode)),
            row(shell, tr("Language", "语言", "言語"), choice(state.language, LANGUAGE_NAMES, shell.set_language)),
            row(shell, tr("Text size", "文字大小", "文字サイズ"), choice(
                app_config.get("text_scale"), {v: f"{v:.0%}" for v in TEXT_SCALES}, shell.set_text_scale)),
        ]),
        group(shell, tr("Library folders", "资源库文件夹", "ライブラリのフォルダー"), _folders(shell)),
        *([] if edition.remote() else [group(shell, tr("Desktop playback", "桌面播放", "デスクトップ再生"), [
            row(shell, tr("Desktop models", "桌面上的模型", "デスクトップのモデル"),
                ft.OutlinedButton(tr("Manage", "管理", "管理"), icon=AppIcon.DESKTOP, on_click=lambda _e: shell.enter(routes.DESKTOP)),
                tr("Manage floating windows and wallpaper playback on Desktop.", "在「桌面」中管理浮窗和壁纸层播放。",
                   "「デスクトップ」でウィンドウと壁紙再生を管理します。")),
            *([phone_row(shell)] if shell.phone.available() else [])]),
            group(shell, resident.title(), resident.controls(shell))]),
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
        *_results(shell),
    ]


# ── results ──────────────────────────────────────────────────────────────────


def _results(shell) -> list[ft.Control]:
    run = shell.page.run_task
    json_format = app_config.get("convert_format") == "json"
    return [
        *([] if edition.remote() else [group(shell, tr("Folder for results", "输出目录", "出力フォルダー"), [
            path_input(shell, app_config.get("output_root"), shell.set_output_root, lambda: run(shell.pick_output_root),
                       hint=SettingsManager().get_output_root(), on_reveal=lambda: run(shell.reveal, SettingsManager().get_output_root())),
            row(shell, tr("Extracted packages, PSDs, ViewerEX projects and animations each get a folder in it.",
                          "解包结果、PSD、换装工程与动画各占其中一个子文件夹。", "展開結果・PSD・着せ替え・アニメーションはそれぞれのサブフォルダーに入ります。")),
        ])]),
        group(shell, tr("Spine conversion", "Spine 转换", "Spine 変換"), [
            row(shell, tr("Convert after extracting", "解包后自动转换", "展開後に変換"), ft.Switch(
                value=app_config.get("convert_after_extract"), on_change=lambda e: _convert_after(shell, bool(e.control.value))),
                tr("Makes a separate copy; the extracted files stay.", "另存一份副本，不改动解包出的文件。", "別のコピーを作成します。展開したファイルはそのままです。")),
            row(shell, tr("Target version", "目标版本", "変換先"), ft.Dropdown(
                value=app_config.get("convert_target"), dense=True, width=180, on_select=lambda e: _convert(shell, "target", e.control.value),
                options=[ft.DropdownOption(key=v, text=v) for v in dict.fromkeys((*TARGETS, app_config.get("convert_target")))])),
            row(shell, tr("Format", "格式", "形式"), choice(app_config.get("convert_format"), {"json": "JSON", "skel": ".skel"}, lambda v: _convert(shell, "format", v))),
            *([] if edition.remote() else [row(shell, tr("Also make a .spine project", "同时生成 .spine 工程", ".spine プロジェクトも作成"), ft.Switch(
                value=app_config.get("convert_project"), disabled=not json_format, on_change=lambda e: _convert(shell, "project", bool(e.control.value))),
                tr("Needs the official Spine editor and JSON.", "需要官方 Spine 编辑器与 JSON 格式。", "公式の Spine エディターと JSON が必要です。"))]),
        ]),
    ]


def _convert_after(shell, value: bool) -> None:
    shell.extract.set_convert(value)
    shell.state.settings_revision += 1


def _convert(shell, name: str, value) -> None:
    getattr(shell.tools.convert, f"set_{name}")(value)
    shell.state.settings_revision += 1


# ── the editor ───────────────────────────────────────────────────────────────


def _editor(shell) -> list[ft.Control]:
    on = app_config.get("recovery")
    parts = [row(shell, tr("Write recovery points", "定时写入恢复点", "復元ポイントを作成"), _switch(shell, "recovery"),
                 tr("A copy of the edited model while it has unsaved changes, in case the app ends unexpectedly.",
                    "模型有未保存修改时定期保存副本，以防意外退出。", "未保存の変更がある間、異常終了に備えてコピーを保存します。"))]
    if on:
        parts += [row(shell, tr("Every (seconds)", "间隔（秒）", "間隔（秒）"), _whole(shell, "recovery_interval", 10, 3600)),
                  row(shell, tr("Points kept per model", "每个模型保留份数", "モデルごとの保存数"), _whole(shell, "recovery_keep", 1, 20))]
    return [group(shell, tr("Recovery", "工程恢复", "復元"), parts),
            group(shell, tr("Shortcuts", "快捷键", "ショートカット"), [ft.Container(padding=ft.Padding.symmetric(vertical=Space.SM), content=ShortcutList())])]


# ── programs and runtimes ────────────────────────────────────────────────────


def _runtimes(shell) -> list[ft.Control]:
    status = shell.state.runtimes
    if status is None:
        return [ft.ProgressBar()]
    ready = tr("Ready", "可用", "利用可能")
    run = shell.page.run_task
    live2d = badge(shell, ready, "success") if status.live2d else ft.FilledButton(
        tr("Set up", "启用", "有効化"), on_click=lambda _e: run(shell.set_up_live2d)) if status.live2d_offered else badge(
        shell, tr("Not available", "不可用", "利用不可"), "warning")
    if status.live2d and edition.in_browser():
        live2d = ft.Row(tight=True, spacing=Space.XS, controls=[live2d, ft.IconButton(
            icon=AppIcon.DELETE, tooltip=tr("Remove Cubism Core from this browser", "从本浏览器移除 Cubism Core", "このブラウザーから Cubism Core を削除"),
            on_click=lambda _e: run(shell.remove_live2d))])
    converter = toolchain.spine_converter_library() is not None
    hint = ""
    if not status.live2d:
        hint = runtime_message(LIVE2D, None, status.live2d_code) if edition.remote() or not status.live2d_offered else tr(
            "The standard desktop build includes Cubism. Manual setup requires the official SDK and a C++ compiler.",
            "标准桌面版已内置 Cubism。手动配置需使用官方 SDK 和 C++ 编译器。",
            "通常のデスクトップ版は Cubism を同梱しています。手動設定には公式 SDK と C++ コンパイラが必要です。")
    return [
        row(shell, "Spine", ft.Row(tight=True, spacing=Space.XS,
                                    controls=[badge(shell, v, "success" if v in status.spine else "warning") for v in SPINE_VERSIONS])),
        row(shell, "Live2D Cubism 3–5", live2d, hint),
        row(shell, tr("Spine converter", "Spine 转换器", "Spine 変換器"), badge(
            shell, ready if converter else tr("Missing", "缺失", "なし"), "success" if converter else "error"))]


def _programs() -> tuple[tuple[str, str, str, object], ...]:
    """Setting, name, what it is for, how it is found."""
    return (
        ("tool_photoshop", "Photoshop", tr("Opens PSDs", "打开 PSD", "PSD を開く"), toolchain.find_photoshop),
        ("tool_image_viewer", tr("Picture editor", "图片编辑器", "画像エディター"), tr("Opens textures; otherwise the system chooses", "打开贴图，未设置时使用系统默认程序",
                                                                       "テクスチャを開く（未設定ならシステムの既定）"), toolchain.find_image_editor),
        ("tool_archive", "7-Zip", tr("7Z and RAR archives", "7Z 与 RAR 压缩包", "7Z・RAR アーカイブ"), toolchain.find_archive_extractor),
        ("tool_ffmpeg", "FFmpeg", tr("MP4 and WebM exports", "导出 MP4 与 WebM", "MP4・WebM の書き出し"), toolchain.find_ffmpeg),
        ("tool_assetstudio", "AssetStudioModCLI", tr("Live2D in Unity files", "Unity 资源中的 Live2D", "Unity ファイル内の Live2D"), toolchain.find_assetstudio_cli),
        ("tool_spine_editor", tr("Spine editor", "Spine 编辑器", "Spine エディター"), tr("Makes .spine projects", "生成 .spine 工程", ".spine プロジェクトの作成"), toolchain.find_spine_editor),
        ("tool_cubism_core", "Cubism Core", tr("Reads Live2D models for editing; normally the runtime's own", "编辑时读取 Live2D 模型，默认使用运行时自带的",
                                               "編集時に Live2D モデルを読む（通常はランタイム付属）"), toolchain.find_cubism_core),
    )


@ft.component
def Programs():
    shell = use_shell()
    extract, _ = ft.use_state(shell.extract.state)
    found, set_found = ft.use_state(None)
    run = shell.page.run_task
    programs = _programs()

    async def look() -> None:
        set_found(await asyncio.to_thread(lambda: {key: find() for key, _name, _use, find in programs}))

    ft.use_effect(look, [shell.state.settings_revision, extract.installing is None])
    rows: list[ft.Control] = []
    for key, name, use, _find in programs:
        chosen, path = app_config.get(key), (found or {}).get(key)
        if found is None:
            mark = ft.ProgressRing(width=Size.ICON_SM, height=Size.ICON_SM)
        elif path is not None:
            mark = badge(shell, tr("Chosen", "已指定", "指定済み") if chosen else tr("Found", "已找到", "検出済み"), "success", str(path))
        elif chosen:
            mark = badge(shell, tr("Not there", "路径无效", "見つかりません"), "error", chosen)
        else:
            mark = badge(shell, tr("System's choice", "系统默认", "システム既定") if key == "tool_image_viewer" else tr("Not found", "未找到", "未検出"), "info")
        parts: list[ft.Control] = [mark]
        if key == "tool_assetstudio" and found is not None and (path is None or extract.installing is not None) and not chosen:
            parts.append(ft.ProgressRing(value=extract.installing, width=Size.ICON_LG, height=Size.ICON_LG) if extract.installing is not None else ft.TextButton(
                tr("Download", "下载", "ダウンロード") + f" {sum(i.size for _n, i in tool_install.missing()) // 1_000_000} MB", icon=AppIcon.DOWNLOAD,
                on_click=lambda _e: run(shell.extract.install_tools)))
        parts.append(ft.IconButton(icon=AppIcon.FOLDER, tooltip=tr("Choose", "选择", "選択"), on_click=lambda _e, k=key, n=name: run(shell.pick_program, k, n)))
        parts.append(ft.IconButton(icon=AppIcon.UNDO, tooltip=tr("Find it automatically", "恢复自动查找", "自動検出に戻す"), disabled=not chosen,
                                   on_click=lambda _e, k=key: shell.set_setting(k, "")))
        rows.append(row(shell, name, ft.Row(tight=True, spacing=Space.XS, controls=parts), use + (f"\n{path}" if path else "")))
    steam = app_config.get("steam_path")
    rows.append(row(shell, "Steam", ft.Row(tight=True, spacing=Space.XS, controls=[
        ft.IconButton(icon=AppIcon.FOLDER, tooltip=tr("Choose", "选择", "選択"), on_click=lambda _e: run(shell.pick_steam)),
        ft.IconButton(icon=AppIcon.UNDO, tooltip=tr("Find it automatically", "恢复自动查找", "自動検出に戻す"), disabled=not steam,
                      on_click=lambda _e: shell.set_setting("steam_path", ""))]),
        tr("Workshop packages", "创意工坊资源包", "ワークショップのパッケージ") + (f"\n{steam}" if steam else "")))
    return group(shell, tr("Optional programs", "可选程序", "任意のプログラム"), rows)


def _program_page(shell) -> list[ft.Control]:
    return [group(shell, tr("Runtimes", "运行时", "ランタイム"), _runtimes(shell)), *([] if edition.remote() else [Programs()])]


def _about(shell) -> list[ft.Control]:
    run = shell.page.run_task
    reveal = ft.IconButton(icon=AppIcon.REVEAL, tooltip=tr("Open the folder", "打开文件夹", "フォルダーを開く"), on_click=lambda _e: run(shell.reveal, app_data_dir()))
    return [
        group(shell, tr("About", "关于", "情報"), [
            row(shell, f"Fuwamado {__version__}"),
            row(shell, tr("Browser edition", "浏览器版", "ブラウザー版"), hint=tr(
                "Everything stays in this browser on this computer; nothing is sent to a server. Clearing the site's data deletes it.",
                "所有内容只保存在本机的这个浏览器中，不会上传。清除网站数据会一并删除。",
                "すべてこのコンピューターのこのブラウザーに保存され、送信されません。サイトデータを消去すると削除されます。")) if edition.in_browser() else
            row(shell, tr("Data folder", "数据文件夹", "データフォルダー"), None if edition.remote() else reveal, hint=str(app_data_dir())),
        ]),
        group(shell, tr("Made with", "所用组件", "使用しているもの"), [
            row(shell, "Spine Runtimes", hint=tr("© Esoteric Software. Using them needs a Spine license of your own.", "© Esoteric Software，使用须持有自己的 Spine 许可。",
                                                 "© Esoteric Software。利用にはご自身の Spine ライセンスが必要です。")),
            row(shell, "Live2D Cubism SDK", hint=tr("© Live2D Inc. The standard desktop build includes the runtime under Live2D’s terms.",
                                                    "© Live2D Inc. 标准桌面版内置运行时，使用须遵循 Live2D 协议。",
                                                    "© Live2D Inc. 通常のデスクトップ版にランタイムを同梱。Live2D の規約が適用されます。")),
            row(shell, "SpineSkeletonDataConverter", hint=tr("© wang606, PolyForm Noncommercial 1.0.0: not for commercial use.", "© wang606，PolyForm Noncommercial 1.0.0，不可用于商业用途。",
                                                             "© wang606、PolyForm Noncommercial 1.0.0（商用不可）。")),
            row(shell, "AssetStudioModCLI", hint=tr("MIT. Downloaded from its publisher when you ask for it.", "MIT 许可，按需从发布者处下载。", "MIT。必要なときに配布元からダウンロードします。")),
        ]),
    ]


@ft.component
def SettingsPage():
    shell = use_shell()
    ft.use_state(shell.library.state)
    ft.use_state(shell.phone.state)
    ft.use_state(shell.resident.state)
    section = shell.state.settings_section
    tabs = choice(section, {GENERAL: tr("General", "通用", "一般"), EDITOR: tr("Editor", "编辑器", "エディター"),
                            PROGRAMS: tr("Programs", "运行时与程序", "プログラム"), **({} if edition.remote() else {ASSISTANT: tr("AI assistant", "AI 助手", "AI")}),
                            ABOUT: tr("About", "关于", "情報")}, lambda v: setattr(shell.state, "settings_section", v))
    groups = {GENERAL: _general, EDITOR: _editor, PROGRAMS: _program_page, ASSISTANT: lambda _shell: [McpPanel()], ABOUT: _about}[section](shell)
    return page_frame(shell, tr("Settings", "设置", "設定"), ft.ListView(
        key=section, expand=True, spacing=Space.XL, padding=ft.Padding.only(bottom=Space.XXL), controls=groups),
        below=ft.Row(controls=[tabs], scroll=ft.ScrollMode.AUTO), max_width=Size.FORM_MAX_WIDTH + 2 * shell.state.layout.page_padding)
