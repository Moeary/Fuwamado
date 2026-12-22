"""The dialogs of the tools: texture mapping, a click-to-change package of the open model, the assistant's guide."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import flet as ft
from PIL import Image

from ...i18n import tr
from ..icons import AppIcon
from ..services import pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note
from .psd_dialogs import form_buttons, show_form

KEEP = "-"
THUMB = 96
SHOWN = 60  # matches listed at once


def size_of(path: Path) -> tuple[int, int]:
    try:
        with Image.open(path) as image:
            return image.size
    except OSError:
        return (0, 0)


def thumbnail(shell, path: Path, side: float = THUMB) -> ft.Control:
    return ft.Container(width=side, height=side, bgcolor=palette_for(shell.page).lowest, border_radius=Radius.CONTROL, clip_behavior=ft.ClipBehavior.HARD_EDGE,
                        tooltip=str(path), content=ft.Image(src=pictures.source(path), fit=ft.BoxFit.CONTAIN, cache_width=int(side * 2),
                                                            error_content=ft.Icon(AppIcon.NO_PICTURE)))


# ── which picture replaces which texture ─────────────────────────────────────


@ft.component
def _MappingForm(targets: list[Path], sources: list[Path], current: dict[int, Path], on_save):
    shell = use_shell()
    places = {str(p.resolve()): p for p in sources}
    chosen, set_chosen = ft.use_state(lambda: {i: str(p.resolve()) for i, p in current.items()})
    sizes, _ = ft.use_state(lambda: {str(p.resolve()): size_of(p) for p in (*targets, *sources)})

    def line(index: int, target: Path) -> ft.Control:
        size = sizes[str(target.resolve())]
        source = places.get(chosen.get(index, ""))
        texts: list[ft.Control] = [
            ft.Text(f"#{index}  {target.name}", max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label)),
            ft.Dropdown(value=str(source.resolve()) if source else KEEP, dense=True, expand=True,
                        on_select=lambda e, i=index: set_chosen({**chosen, i: e.control.value or KEEP}),
                        options=[ft.DropdownOption(key=KEEP, text=tr("Keep the main model's", "沿用主模型贴图", "メインモデルのまま")),
                                 *(ft.DropdownOption(key=k, text=f"{p.name}  {sizes[k][0]} × {sizes[k][1]}") for k, p in places.items())])]
        if source and sizes[str(source.resolve())] != size:
            texts.append(ft.Text(tr(f"The size differs from {size[0]} × {size[1]}", f"尺寸与原贴图 {size[0]} × {size[1]} 不同",
                                    f"元のサイズ {size[0]} × {size[1]} と異なります"), style=text_style(TYPE.meta, color=palette_for(shell.page).warning.fg)))
        return ft.Row(spacing=Space.MD, controls=[
            thumbnail(shell, target), ft.Icon(AppIcon.NEXT), thumbnail(shell, source or target),
            ft.Column(texts, expand=True, tight=True, spacing=Space.XS)])

    return ft.Column(expand=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        note(shell, tr("The left is the main model's texture, the right is what this skin shows.", "左侧为主模型贴图，右侧为此皮肤实际显示的贴图。",
                       "左はメインモデル、右はこのスキンで表示されるテクスチャです。")),
        ft.ListView(expand=True, spacing=Space.MD, controls=[line(i, t) for i, t in enumerate(targets)]),
        form_buttons(shell, tr("Save", "保存", "保存"), lambda: on_save({i: places[v] for i, v in chosen.items() if v in places}))])


def show_mapping(shell, name: str, targets: list[Path], sources: list[Path], current: dict[int, Path], on_save) -> None:
    """``on_save({texture of the main model: picture of the skin})``"""
    show_form(shell, tr(f"Textures of {name}", f"{name} · 贴图映射", f"{name} のテクスチャ"),
          component_content(_MappingForm, targets, sources, current, on_save), width=680, height=min(520, 120 + 120 * len(targets)))


# ── the part that is clicked ─────────────────────────────────────────────────


@ft.component
def TriggerPicker(areas: list[dict], value: str, on_pick: Callable[[str], None], suggested: str = "", height: float = 200):
    """A list to search; a model has hundreds of ArtMeshes."""
    shell = use_shell()
    palette = palette_for(shell.page)
    query, set_query = ft.use_state("")
    wanted = query.casefold()
    matching = [a for a in areas if wanted in str(a["id"]).casefold() or wanted in str(a.get("name", "")).casefold()]
    matching.sort(key=lambda a: a["id"] != value)

    def line(area: dict) -> ft.Control:
        on, name = area["id"] == value, str(area.get("name") or "")
        return ft.Container(key=area["id"], height=32, border_radius=Radius.CONTROL, padding=ft.Padding.symmetric(horizontal=Space.MD), ink=True,
                            bgcolor=palette.primary_container if on else None, alignment=ft.Alignment.CENTER_LEFT, on_click=lambda _e: on_pick(area["id"]),
                            content=ft.Text(area["id"] if name in ("", area["id"]) else f"{area['id']}  ·  {name}", max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                                            style=text_style(TYPE.body, color=palette.on_primary_container if on else palette.on_surface)))

    head: list[ft.Control] = [ft.TextField(expand=True, dense=True, prefix_icon=AppIcon.SEARCH, value=query, on_change=lambda e: set_query(e.control.value or ""),
                                           hint_text=tr(f"Search {len(areas)} parts", f"搜索 {len(areas)} 个部件", f"{len(areas)} 個のパーツを検索"))]
    if suggested and suggested != value and any(a["id"] == suggested for a in areas):
        head.append(ft.TextButton(tr(f"Use {suggested}", f"使用选中的 {suggested}", f"{suggested} を使う"), icon=AppIcon.PICK, on_click=lambda _e: on_pick(suggested)))
    rows = [line(a) for a in matching[:SHOWN]]
    if len(matching) > SHOWN:
        rows.append(note(shell, tr(f"{len(matching) - SHOWN} more; search to narrow down", f"另有 {len(matching) - SHOWN} 个，请搜索缩小范围", f"他 {len(matching) - SHOWN} 個")))
    return ft.Column(tight=True, spacing=Space.SM, controls=[
        ft.Row(controls=head), ft.Container(height=height, content=ft.ListView(controls=rows, spacing=1))])


@ft.component
def _PackageForm(skins: list[dict], modified: bool, areas: list[dict], suggested: str, on_export):
    shell = use_shell()
    entries = [("current", tr("Present textures (not a skin yet)", "当前贴图（尚未存为皮肤）", "現在のテクスチャ（未保存）"))] if modified else []
    entries += [(s["id"], s["name"]) for s in skins]
    chosen, set_chosen = ft.use_state(tuple(e[0] for e in entries))
    trigger, set_trigger = ft.use_state(suggested if any(a["id"] == suggested for a in areas) else "")

    def toggle(skin: str) -> None:
        set_chosen(tuple(e[0] for e in entries if (e[0] in chosen) != (e[0] == skin)))

    several = len(chosen) > 1
    parts: list[ft.Control] = [
        note(shell, tr("Skins, shown one after the other; the first is the model's start.", "点击时依次切换的皮肤，首个为初始外观。", "クリックで順に切り替わります。先頭が初期状態です。")),
        *(ft.Checkbox(label=name, value=skin in chosen, on_change=lambda _e, s=skin: toggle(s)) for skin, name in entries)]
    if several:
        parts += [ft.Text(tr("Part to click", "点击触发部件", "クリックするパーツ"), style=text_style(TYPE.label)),
                  TriggerPicker(areas, trigger, set_trigger, suggested)]
    parts.append(form_buttons(shell, tr("Export", "导出", "書き出す"), lambda: on_export(chosen, trigger if several else None),
                          disabled=not chosen or (several and not trigger)))
    return ft.Column(tight=True, spacing=Space.SM, scroll=ft.ScrollMode.AUTO if len(entries) > 6 else None, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=parts)


def show_package(shell, skins: list[dict], modified: bool, areas: list[dict], suggested: str, on_export) -> None:
    """``on_export(skin ids, trigger)``"""
    show_form(shell, tr("ViewerEX click-to-change package", "导出 ViewerEX 点击换装包", "ViewerEX 着せ替えパッケージ"),
          component_content(_PackageForm, skins, modified, areas, suggested, on_export))


# ── the assistant's guide ────────────────────────────────────────────────────


def show_guide(shell, text: str, on_copy, on_save) -> None:
    layout = shell.state.layout
    shell.page.show_dialog(ft.AlertDialog(
        title=ft.Text(tr("Guide for AI assistants", "AI 使用指南", "AI 向けガイド")),
        content=ft.Container(width=min(900, layout.width - 120), height=layout.height - 240, content=ft.ListView(controls=[
            ft.Markdown(text, selectable=True, extension_set=ft.MarkdownExtensionSet.GITHUB_WEB)])),
        actions=[ft.TextButton(tr("Copy", "复制", "コピー"), icon=AppIcon.COPY, on_click=lambda _e: on_copy()),
                 ft.TextButton(tr("Save…", "保存…", "保存…"), icon=AppIcon.SAVE, on_click=lambda _e: on_save()),
                 ft.FilledButton(tr("Close", "关闭", "閉じる"), on_click=lambda _e: shell.page.pop_dialog())]))


__all__ = ["TriggerPicker", "show_guide", "show_mapping", "show_package", "thumbnail"]
