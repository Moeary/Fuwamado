"""Controls a store keeps and changes itself, outside of a component's render.

Flet freezes what a component returns.  flet-anim's own panels have the same
need; ``Kept`` is their base class.
"""
from __future__ import annotations

import flet as ft
from flet_anim.core._standalone import Standalone as Kept


class KeptText(Kept, ft.Text):
    pass


def refresh(*controls: ft.Control) -> None:
    """Send changes of kept controls, or do nothing while they are on no page."""
    if not controls:
        return
    try:
        page = controls[0].page
    except RuntimeError:
        return
    page.update(*controls)


__all__ = ["Kept", "KeptText", "refresh"]
