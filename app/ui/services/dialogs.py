"""Awaitable confirmation and text-input dialogs."""
from __future__ import annotations

import asyncio
from collections.abc import Callable

import flet as ft

from ...i18n import tr
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space


def _active(page: ft.Page):
    """Notifications share Flet's stack but do not own the user's next Cancel or Apply."""
    stack = getattr(getattr(page, "_dialogs", None), "controls", ())
    if isinstance(stack, (list, tuple)):
        return next((d for d in reversed(stack) if d.open and not isinstance(d, ft.SnackBar)), None)
    return None


def dialog_open(page: ft.Page) -> bool:
    return _active(page) is not None


def dismiss_dialog(page: ft.Page, dialog=None) -> None:
    """Close a specific modal, or the uppermost tool, including under an open save notification."""
    target = _active(page) if dialog is None else dialog
    if target is not None and target.open:
        target.open = False
        target.update()


def _cancel_label() -> str:
    return tr("Cancel", "取消", "キャンセル")


async def confirm(page: ft.Page, title: str, message: str, *, confirm_label: str, informative: str = "",
                  danger: bool = False, cancel_label: str = "") -> bool:
    """``True`` when the user confirms; closing the dialog any other way is ``False``."""

    loop = asyncio.get_running_loop()
    answer: asyncio.Future[bool] = loop.create_future()

    def done(value: bool) -> None:
        if not answer.done():
            answer.set_result(value)
        dismiss_dialog(page)

    palette = palette_for(page)
    body: list[ft.Control] = [ft.Text(message, style=text_style(TYPE.body))]
    if informative:
        body.append(ft.Text(informative, style=text_style(TYPE.meta, color=palette.on_surface_variant)))
    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text(title, style=text_style(TYPE.section_title_compact)),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, content=ft.Column(tight=True, spacing=Space.SM, controls=body)),
        actions=[
            ft.TextButton(content=cancel_label or _cancel_label(), on_click=lambda _e: done(False)),
            ft.FilledButton(
                content=confirm_label,
                style=ft.ButtonStyle(bgcolor=palette.danger.fg, color=palette.on_primary) if danger else None,
                on_click=lambda _e: done(True),
            ),
        ],
        on_dismiss=lambda _e: answer.done() or answer.set_result(False),
    )
    page.show_dialog(dialog)
    return await answer


async def prompt_text(page: ft.Page, title: str, label: str, *, confirm_label: str, value: str = "",
                      validate: Callable[[str], str] | None = None) -> str | None:
    """The entered text, or ``None`` when cancelled."""

    loop = asyncio.get_running_loop()
    answer: asyncio.Future[str | None] = loop.create_future()
    field = ft.TextField(label=label, value=value, autofocus=True)

    def done(result: str | None) -> None:
        if answer.done():
            return
        if result is not None and validate and (error := validate(result)):
            field.error = error
            field.update()
            return
        answer.set_result(result)
        dismiss_dialog(page)

    field.on_submit = lambda _e: done(field.value or "")
    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text(title, style=text_style(TYPE.section_title_compact)),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, content=field),
        actions=[
            ft.TextButton(content=_cancel_label(), on_click=lambda _e: done(None)),
            ft.FilledButton(content=confirm_label, on_click=lambda _e: done(field.value or "")),
        ],
        on_dismiss=lambda _e: answer.done() or answer.set_result(None),
    )
    page.show_dialog(dialog)
    return await answer


async def prompt_time(page: ft.Page, seconds: float, duration: float) -> float | None:
    """Keep the dialog open and preserve the draft on an invalid time."""
    def validate(text):
        try:
            if 0 <= float(text) <= duration:
                return ""
        except ValueError:
            pass
        return tr(f"Enter a time between 0 and {duration:g} s.", f"请输入 0 至 {duration:g} 秒之间的时间。",
                  f"0～{duration:g} 秒の時刻を入力してください。")

    answer = await prompt_text(page, tr("Go to time", "定位到指定时间", "指定した時刻に移動"),
                               tr("Seconds", "秒", "秒") + f"  (0 – {duration:g})",
                               confirm_label=tr("Go", "定位", "移動"), value=str(min(round(seconds, 6), duration)),
                               validate=validate)
    return float(answer) if answer is not None else None


def component_content(component, *args, **kwargs) -> ft.Control:
    """A component for a dialog opened from an event, where nothing is being rendered."""
    from flet.components.component import Renderer

    return Renderer().render(component, *args, **kwargs)
