"""Toolbox page: one row per tool, each showing its live session state."""

from __future__ import annotations

from dataclasses import dataclass

import flet as ft

from ... import edition
from ...i18n import tr
from ..components.form import note, reveal_look
from ..components.page_frame import page_frame
from ..icons import AppIcon
from ..stores import convert, extract
from ..stores.app_state import use_shell
from ..stores.extract import FILES, WORKSHOP
from ..stores.tools import CONVERT, MOD, PSD
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space


@dataclass(frozen=True)
class _Status:
    """What a tool is doing, or what it is holding, in this session."""

    text: str
    icon: ft.IconData = None
    tone: str = "muted"
    detail: str = ""
    progress: float | None = None


def _busy(text: str, progress: float | None = None) -> _Status:
    """Status of a running job; a bar appears only when progress is known."""
    if progress is not None:
        progress = min(1.0, max(0.0, progress))
    return _Status(text, AppIcon.START, "active", progress=progress)


def _queue(items, done, failed) -> _Status | None:
    if not items:
        return None
    good = sum(item.status == done for item in items)
    bad = sum(item.status == failed for item in items)
    total = len(items)
    label = tr(f"{good}/{total} completed", f"已完成 {good}/{total}", f"{good}/{total} 件完了")
    if bad:
        label += tr(f" · {bad} failed", f" · 失败 {bad}", f" · 失敗 {bad}")
    icon, tone = (AppIcon.WARNING, "warning") if bad else (AppIcon.DONE, "success") if good == total else (AppIcon.TIME, "pending")
    return _Status(label, icon, tone)


def _extract_status(x) -> _Status | None:
    if x.stopping:
        return _busy(tr("Stopping", "正在停止", "停止中"))
    if x.running:
        return _busy(tr("Extracting", "正在解包", "展開中"), x.progress)
    if x.installing is not None:
        return _busy(tr("Installing tools", "正在安装工具", "ツールをインストール中"), x.installing)
    if x.analyzing or x.checking:
        return _busy(tr("Checking files", "正在检查文件", "ファイルを確認中"))
    return _queue(x.tasks, extract.DONE, extract.FAILED)


def _convert_status(c) -> _Status | None:
    if c.busy:
        return _busy(c.busy, c.progress)
    return _queue(c.items, convert.DONE, convert.FAILED)


def _psd_status(p) -> _Status | None:
    if p.busy:
        return _busy(p.busy, p.progress)
    if p.outcome is not None:
        return _Status(tr("Result ready", "结果已生成", "結果があります"), AppIcon.DONE, "success")
    if p.psds:
        n = len(p.psds)
        return _Status(tr(f"{n} PSD files added", f"已添加 {n} 个 PSD", f"PSD {n} 件を追加済み"), AppIcon.TIME, "pending", p.psds[-1].name)
    return None


def _mod_status(m, project) -> _Status | None:
    if m.busy:
        return _busy(m.busy, m.progress)
    if project is not None:
        return _Status(tr("Open project", "当前工程", "編集中"), AppIcon.WARDROBE, "active", project.project_name)
    return None


def _status_view(status: _Status, palette) -> ft.Column:
    """Draw a status as text with an icon, a name and a real progress bar."""
    color = {
        "active": palette.primary,
        "pending": palette.on_surface,
        "success": palette.success.fg,
        "warning": palette.warning.fg,
    }.get(status.tone, palette.on_surface_variant)
    text = status.text
    if status.progress is not None:
        text = f"{text} · {status.progress:.0%}"
    line: list[ft.Control] = [ft.Text(text, style=text_style(TYPE.label, color=color), expand=True)]
    if status.icon is not None:
        line.insert(0, ft.Icon(status.icon, size=Size.ICON, color=color))
    controls: list[ft.Control] = [ft.Row(line, spacing=Space.XS)]
    if status.detail:
        controls.append(
            ft.Text(
                status.detail,
                style=text_style(TYPE.meta, color=palette.on_surface_variant),
                max_lines=2,
                overflow=ft.TextOverflow.ELLIPSIS,
            )
        )
    if status.progress is not None:
        controls.append(
            ft.ProgressBar(
                value=status.progress,
                color=palette.primary,
                bgcolor=palette.outline_variant,
                bar_height=Space.XXS,
                border_radius=Radius.CHIP,
            )
        )
    return ft.Column(
        controls,
        spacing=Space.XXS,
        tight=True,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )


def _tool_row(
    shell,
    palette,
    key,
    icon,
    title: str,
    description: str,
    status: _Status | None,
    on_open,
) -> ft.Container:
    """Draw one tool; the whole row opens it."""
    layout = shell.state.layout
    words: list[ft.Control] = [
        ft.Text(title, style=text_style(TYPE.subtitle, color=palette.on_surface)),
        ft.Text(description, style=text_style(TYPE.meta, color=palette.on_surface_variant)),
    ]
    if status is not None and layout.compact:
        words.append(ft.Container(_status_view(status, palette), padding=ft.Padding.only(top=Space.XS)))
    cells: list[ft.Control] = [
        ft.Container(
            ft.Icon(icon, size=Size.ICON_LG, color=palette.on_primary_container),
            bgcolor=palette.primary_container,
            border_radius=Radius.CONTROL,
            padding=Space.SM,
        ),
        ft.Column(
            words,
            spacing=Space.XXS,
            tight=True,
            expand=3,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
    ]
    if status is not None and not layout.compact:
        cells.append(ft.Container(_status_view(status, palette), expand=2))
    cells.append(ft.Icon(AppIcon.NEXT, size=Size.ICON, color=palette.on_surface_variant))
    return ft.Container(
        ft.Row(cells, spacing=Space.MD, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        bgcolor=palette.card,
        border_radius=Radius.CARD,
        padding=Space.SM if layout.short else Space.MD,
        key=f"tool-{key}", ink=True,
        on_click=lambda _e: on_open(),
    )


def _results(shell, files, skeletons, psds):
    """Use only outputs still owned by the tool. Clearing a queue removes its shortcut."""
    rows = []
    run = shell.page.run_task

    def result(key, label, path, *, preview=None, folder=None):
        actions = []
        if preview:
            text = tr("Preview", "预览", "プレビュー")
            actions.append(ft.TextButton(text, icon=AppIcon.START, key="result-preview",
                                         on_click=lambda _e: run(shell.open_model, preview)))
        target = folder or path
        reveal = reveal_look()
        actions.append(ft.IconButton(icon=ft.Icon(reveal["icon"], semantics_label=reveal["tooltip"]),
                                     tooltip=reveal["tooltip"], on_click=lambda _e: run(shell.reveal, target)))
        rows.append(ft.Container(key=f"result-{key}", padding=Space.SM, border_radius=Radius.CONTROL,
                                 bgcolor=palette_for(shell.page).card, content=ft.Row(spacing=Space.XS, controls=[
                                     ft.Column(expand=True, spacing=0, tight=True, controls=[
                                         ft.Text(path.name, style=text_style(TYPE.label), max_lines=1,
                                                 overflow=ft.TextOverflow.ELLIPSIS, tooltip=str(path)),
                                         note(shell, label, lines=1)]),
                                     *actions])))

    if folder := next((t.output for t in reversed(files.tasks) if t.status == extract.DONE and t.output), None):
        result(FILES, tr("Extracted", "解包结果", "展開結果"), folder)
    if item := next((i.result for i in reversed(skeletons.items) if i.status == convert.DONE and i.result), None):
        result(CONVERT, tr("Converted Spine", "Spine 转换结果", "Spine 変換結果"), item.skeleton_path,
               preview=item.skeleton_path, folder=item.output_dir)
    if psds.outcome:
        result(PSD, tr("Updated textures", "PSD 回写结果", "PSD の書き戻し結果"), psds.outcome.path)
    if not rows:
        return []
    return [ft.Divider(height=Space.MD),
            ft.Text(tr("Latest results this session", "本次会话的最新结果", "このセッションの最新結果"),
                    style=text_style(TYPE.subtitle)), *rows]


@ft.component
def ToolboxPage():
    """List the tools with what each one is doing or holding."""
    shell = use_shell()
    x, _ = ft.use_state(shell.extract.state)
    c, _ = ft.use_state(shell.tools.convert.state)
    p, _ = ft.use_state(shell.tools.psd.state)
    m, _ = ft.use_state(shell.tools.mod.state)
    palette = palette_for(shell.page)
    short = shell.state.layout.short

    def tool(key, icon, title, description, status):
        open_page = shell.show_extract if key in (FILES, WORKSHOP) else shell.show_tool
        return _tool_row(shell, palette, key, icon, title, description, status, lambda: open_page(key))

    formats = "LPK · WPK" if edition.in_browser() else "LPK · WPK · Unity"
    rows = [
        tool(FILES, AppIcon.PACKAGE, tr("Extract packages", "资源解包", "パッケージを展開"), formats, _extract_status(x)),
        tool(CONVERT, AppIcon.CONVERT, tr("Convert Spine", "Spine 版本转换", "Spine 変換"),
             tr("JSON or .skel · single or batch", "JSON / .skel · 单个或批量转换", "JSON / .skel · 一括変換にも対応"), _convert_status(c)),
        tool(PSD, AppIcon.LAYERS, tr("PSD to textures", "PSD 回写", "PSD 書き戻し"),
             tr("Update textures from edited PSDs", "用修改后的 PSD 生成贴图", "編集した PSD からテクスチャを生成"), _psd_status(p)),
        tool(MOD, AppIcon.WARDROBE, tr("ViewerEX outfits", "ViewerEX 换装工程", "ViewerEX 着せ替え"),
             tr("Build a click-to-change package", "制作点击换装包", "クリックで着せ替えるパッケージを作成"),
             _mod_status(m, shell.tools.mod.project)),
    ]
    if not edition.remote():
        rows.append(tool(WORKSHOP, AppIcon.WORKSHOP, tr("Steam Workshop", "Steam 创意工坊", "Steam ワークショップ"),
                         tr("Find installed Workshop models", "查找本机的创意工坊模型", "この PC のモデルを検索"),
                         _busy(tr("Scanning", "正在扫描", "スキャン中")) if x.scanning else None))
    rows.extend(_results(shell, x, c, p))
    rows.append(note(shell, tr("Reopen a tool to see its tasks and results in this session.",
                              "在本次会话中，重新打开工具即可查看任务和结果。",
                              "ツールを再度開くと、このセッションの作業と結果を確認できます。")))
    body = ft.Column(rows, spacing=Space.SM if short else Space.MD, scroll=ft.ScrollMode.AUTO,
                     expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    return page_frame(shell, tr("Tools", "工具", "ツール"), body, max_width=Size.FORM_MAX_WIDTH)
