"""Shared live scrubbing for the viewer and editor."""
from __future__ import annotations

import flet_anim as anim


def timeline(player) -> anim.AnimationTimeline:
    return anim.AnimationTimeline(player, expand=True)
