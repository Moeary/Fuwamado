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
    settings_section: str = "general"
    language: str = "zh"
    theme_mode: str = "auto"
    brightness: str = "light"  # what shows now; "auto" follows the system
    runtimes: RuntimeStatus | None = None  # None until checked
    settings_revision: int = 0  # raised when a rendering preference changes


ShellContext = ft.create_context(None)
_mounted: list = []  # the one window's shell, see use_shell


def register_shell(shell) -> None:
    _mounted[:] = [shell]


def use_shell():
    """The window's ``Shell``; the component re-renders when the app state changes.

    Flet 1.1 loses the context of a component that re-renders on its own inside
    a skipped parent, so the registered shell stands in.
    """
    shell = ft.use_context(ShellContext) or _mounted[0]
    ft.use_state(shell.state)
    return shell
