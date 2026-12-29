"""Rows and groups for pages made of options: settings, extraction, exports."""
from __future__ import annotations

import math

import flet as ft

from ... import edition
from ...config import app_config
from ...i18n import tr
from ...presentation import shortcuts
from ..icons import AppIcon
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space

SMALL = (ft.Switch, ft.IconButton, ft.Checkbox, ft.Text, ft.ProgressRing)  # stay beside the text on a phone


def scroll_form(shell, width: float, controls: list[ft.Control], *, height=620, spacing=Space.SM, footer=1, gutter=0) -> ft.Column:
    """Keep the last row of actions in reach while the fields scroll."""
    fields = controls[:-footer]
    body = ft.Column(expand=True, scroll=ft.ScrollMode.ADAPTIVE, spacing=spacing, controls=[
        ft.Container(content=field, padding=ft.Padding.only(top=0 if i else Space.SM, right=gutter))
        if not i or gutter else field for i, field in enumerate(fields)])
    return ft.Column(width=width, height=shell.state.layout.form_height(height), spacing=spacing,
                     controls=[body, ft.Divider(height=1), *controls[-footer:]])


def card(shell, controls: list[ft.Control], *, expand: bool = False, spacing: float = Space.MD) -> ft.Container:
    palette = palette_for(shell.page)
    return ft.Container(bgcolor=palette.card, border=ft.Border.all(1, palette.outline_variant),
                        border_radius=Radius.CARD, padding=Space.LG, expand=expand,
                        content=ft.Column(tight=not expand, expand=expand, spacing=spacing, controls=controls))


def group(shell, title: str, rows: list[ft.Control]) -> ft.Control:
    palette = palette_for(shell.page)
    return ft.Column(tight=True, spacing=Space.SM, controls=[
        ft.Text(title, style=text_style(TYPE.label, color=palette.on_surface_variant)),
        ft.Container(bgcolor=palette.card, border=ft.Border.all(1, palette.outline_variant), border_radius=Radius.CARD,
                     padding=ft.Padding.symmetric(horizontal=Space.LG, vertical=Space.SM),
                     content=ft.Column(tight=True, spacing=0, controls=rows)),
    ])


def row(shell, title: str, control: ft.Control | None = None, hint: str = "") -> ft.Control:
    palette = palette_for(shell.page)
    texts = [ft.Text(title, style=text_style(TYPE.body))]
    if hint:
        texts.append(ft.Text(hint, style=text_style(TYPE.meta, color=palette.on_surface_variant), selectable=True))
    if shell.state.layout.compact and control is not None and not isinstance(control, SMALL):
        return ft.Container(padding=ft.Padding.symmetric(vertical=Space.SM), content=ft.Column(tight=True, spacing=Space.SM, controls=[
            *texts, ft.Row(scroll=ft.ScrollMode.AUTO, controls=[control])]))
    return ft.Container(padding=ft.Padding.symmetric(vertical=Space.SM), content=ft.Row(spacing=Space.LG, controls=[
        ft.Column(expand=True, tight=True, spacing=Space.XXS, controls=texts), *([control] if control else [])]))


def hint(text: str, action: str) -> str:
    """A tooltip with the action's shortcut."""
    keys = shortcuts.table(app_config.get("shortcuts")).get(action, "")
    return f"{text}  {shortcuts.pretty(keys)}" if keys else text


def choice(value, options: dict, on_change, *, disabled: bool = False) -> ft.Control:
    """Exactly one of a few values; ``options`` maps each value to its label."""
    keys = {str(v): v for v in options}
    return ft.SegmentedButton(
        selected=[str(value)], show_selected_icon=False, disabled=disabled,
        segments=[ft.Segment(value=str(v), label=label) for v, label in options.items()],
        on_change=lambda e: on_change(keys[next(iter(e.control.selected))]))


def badge(shell, text: str, kind: str = "info", tooltip: str = "") -> ft.Control:
    palette = palette_for(shell.page)
    role = {"success": palette.success, "warning": palette.warning, "error": palette.danger}.get(kind, palette.info)
    return ft.Container(bgcolor=role.bg, border_radius=Radius.BADGE, tooltip=tooltip or None,
                        padding=ft.Padding.symmetric(horizontal=Space.SM, vertical=Space.XXS),
                        content=ft.Text(text, style=text_style(TYPE.badge, color=role.fg)))


def note(shell, text: str, *, lines: int | None = None, selectable: bool = False) -> ft.Text:
    """Small secondary text."""
    return ft.Text(text, style=text_style(TYPE.meta, color=palette_for(shell.page).on_surface_variant),
                   max_lines=lines, overflow=ft.TextOverflow.ELLIPSIS if lines else None, selectable=selectable)


def text_input(shell, label: str, value: str = "", on_commit=None, *, on_change=None, width: float | None = None,
               expand: bool | None = None, key: str | None = None, prefix_icon=None, disabled: bool = False,
               tooltip: str = "") -> ft.TextField:
    """A dense field. The editor's single-key shortcuts rest while it has the focus."""
    shown = {"text": value}

    def commit(event: ft.Event) -> None:
        text = event.control.value or ""
        if on_commit is not None and text != shown["text"]:
            shown["text"] = text
            on_commit(text)

    def leave(event: ft.Event) -> None:
        shell.typing = False
        commit(event)

    return ft.TextField(
        key=key, label=label or None, value=value, width=width, expand=expand, dense=True, prefix_icon=prefix_icon, disabled=disabled,
        tooltip=tooltip or None, text_style=text_style(TYPE.body), content_padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM),
        on_focus=lambda _e: setattr(shell, "typing", True), on_blur=leave, on_submit=commit,
        on_change=(lambda e: on_change(e.control.value or "")) if on_change else None)


@ft.component
def number_input(shell, label: str, value: float | None, on_commit, *, width: float = 90, digits: int = 3,
                 disabled: bool = False, tooltip: str = "") -> ft.TextField:
    """``on_commit(number)``; text that is no number puts the old value back."""
    text = "" if value is None else f"{round(value, digits):g}"
    revision, refresh = ft.use_state(0)

    def commit(entered: str) -> None:
        # A component's field is frozen. Remount it with the committed value
        # even when validation rejected the input or rounded it back to the old one.
        shell.typing = False
        refresh(revision + 1)
        try:
            number = float(entered)
            if not math.isfinite(number):
                raise ValueError
            on_commit(number)
        except ValueError:
            return

    return text_input(shell, label, text, commit, width=width, key=f"{label}:{text}:{revision}", disabled=disabled, tooltip=tooltip)


def reveal_look(tip: str = "") -> dict:
    """Icon and tooltip of a button for ``shell.reveal``, which downloads where the disk is not the user's."""
    if edition.remote():
        return {"icon": AppIcon.DOWNLOAD, "tooltip": tr("Download", "下载", "ダウンロード")}
    return {"icon": AppIcon.REVEAL, "tooltip": tip or tr("Open the folder", "打开文件夹", "フォルダーを開く")}


def path_input(shell, value: str, on_commit, on_pick, *, hint: str = "", disabled: bool = False, on_reveal=None, icon=None, tooltip: str = "") -> ft.Control:
    """A path to type or choose; where results are downloaded there is nothing to choose."""
    if edition.remote():
        return note(shell, tr("Results are offered as downloads.", "结果以下载方式提供。", "結果はダウンロードで受け取れます。"))
    field = text_input(shell, "", value, on_commit, expand=True, key=f"path:{value}", disabled=disabled)
    field.hint_text = hint or None
    parts: list[ft.Control] = [field, ft.IconButton(icon=icon or AppIcon.FOLDER, disabled=disabled, tooltip=tooltip or tr("Choose", "选择", "選択"),
                                                    on_click=lambda _e: on_pick())]
    if on_reveal is not None:
        parts.append(ft.IconButton(**reveal_look(), on_click=lambda _e: on_reveal()))
    return ft.Row(spacing=Space.XS, controls=parts)


def job_bar(shell, store, *, cancellable: bool = True) -> list[ft.Control]:
    """The running job of a ``Jobs`` store, or nothing."""
    state = store.state
    if not state.busy:
        return []
    row_parts: list[ft.Control] = [ft.Text(state.busy, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.body))]
    if cancellable:
        row_parts.append(ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: store.cancel()))
    return [ft.Column(tight=True, spacing=Space.XS, controls=[ft.Row(controls=row_parts), ft.ProgressBar(value=state.progress)])]
