"""App-wide state plus the context that hands the ``Shell`` to components.

An observable dataclass: assigning a field re-renders the components
subscribed to it.  Only the event loop writes it.  Collections are tuples.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import flet as ft

from ...core.runtimes import RuntimeStatus
from ..layout import LayoutState
from ..routes import LIBRARY


@ft.observable
@dataclass
class AppState:
    layout: LayoutState = field(default_factory=lambda: LayoutState(1280, 800))
    destination: str = LIBRARY
    placing: bool = False  # choosing a model and motion from the Desktop page
    returning: bool = False  # preview or edit opened from a tool result
    arranging: str = "cast"
    arrangement_id: int = 0  # distinguish sessions even if back and reopen share one render
    settings_section: str = "general"
    panel_open: bool = True  # in a narrow window, where it takes the stage's room
    immersive: bool = False  # only the model shows
    language: str = "zh"
    theme_mode: str = "auto"
    brightness: str = "light"  # what shows now; "auto" follows the system
    runtimes: RuntimeStatus | None = None  # None until checked
    settings_revision: int = 0  # raised when a rendering preference changes


ShellContext = ft.create_context(None)
_shells: dict[str, object] = {}  # by session: a window has one, a server one for each tab; see use_shell


def register_shell(shell) -> None:
    _shells[shell.page.session.id] = shell


def forget_shell(shell) -> None:
    for key in [k for k, known in _shells.items() if known is shell]:
        del _shells[key]


def _registered():
    try:
        return _shells[ft.context.page.session.id]
    except (RuntimeError, KeyError):  # the desktop client renders some updates outside any page's context
        return next(reversed(_shells.values()))


def use_shell():
    """The ``Shell`` of this window or tab; the component re-renders when the app state changes.

    Flet 1.1 loses the context of a component that re-renders on its own inside
    a skipped parent, so the registered shell stands in.
    """
    shell = ft.use_context(ShellContext) or _registered()
    ft.use_state(shell.state)
    return shell
