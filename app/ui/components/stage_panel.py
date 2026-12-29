"""Keep the stage's actual colors visible under side panels and mirror the latest frame in small windows."""
from __future__ import annotations

import asyncio

import flet as ft

from ...core.animation_render import ScrubSession
from ...i18n import tr
from ..icons import AppIcon
from ..services import pictures
from ..stores.app_state import use_shell
from ..theme import palette_for
from ..tokens import Radius
from .form import scroll_form
from .stage import backdrop


def use_scrubber(*identity):
    """Bind one offscreen renderer to this preview, never to the main stage or an export."""
    shell = use_shell()
    scrub = ft.use_memo(ScrubSession, identity)
    ft.use_effect(lambda: shell.watch_preview(scrub.close), [scrub])
    return scrub


async def zoom_preview(viewer, factor, point=None):
    """Move an optional content-space point to the center. Preserve the view center by default."""
    if factor is None:
        return await viewer.reset()
    before = await viewer.get_transform()
    target = min(viewer.max_scale, before.scale * factor)
    if target <= 1 + 1e-6:
        return await viewer.reset()
    await viewer.zoom(target / before.scale)
    after = await viewer.get_transform()

    def shift(size, previous, current, coordinate):
        # Transform offsets are in screen pixels. Pan uses content coordinates.
        anchor = coordinate if coordinate is not None else (size / 2 - previous) / before.scale
        return (size / 2 - current) / after.scale - anchor

    await viewer.pan(shift(viewer.width, before.translation_x, after.translation_x, point.x if point else None),
                     shift(viewer.height, before.translation_y, after.translation_y, point.y if point else None))


def stage_dialog(shell, **kwargs):
    """A modal still shields the stage from stray input. Its scrim must not darken the preview."""
    compact = shell.state.layout.width < 860
    border = ft.BorderSide(1, palette_for(shell.page).outline_variant)
    return ft.AlertDialog(shape=ft.RoundedRectangleBorder(radius=Radius.DIALOG, side=border), alignment=ft.Alignment.CENTER if compact else ft.Alignment.CENTER_RIGHT,
                          barrier_color=None if compact else ft.Colors.TRANSPARENT, **kwargs)


def _encode(frame):
    box = frame.getbbox()
    return pictures.export_preview(frame.crop(box) if box else frame, 768)


@ft.component
def Monitor(player, width, height, identity):
    """Bounded-rate copy of the acknowledged image, without extra draws, RPCs or replaying the motion."""
    shell = use_shell()
    data, show = ft.use_state(None)
    large, enlarge = ft.use_state(False)

    async def refresh():
        last = None
        while player is not None:
            frame = player.frames_rendered
            if frame and frame != last:
                try:
                    image = player.snapshot()
                    show(await asyncio.to_thread(_encode, image))
                    last = frame
                except (OSError, RuntimeError, ValueError):
                    pass  # Reloading the actor can briefly leave it without a frame.
            await asyncio.sleep(.1)

    ft.use_effect(refresh, [player])
    size = height * .56 if large else min(152., height * .27)
    content = ft.InteractiveViewer(
        min_scale=1., max_scale=16., key="frame-big" if large else "frame-fit", width=width, height=size,
        content=ft.Image(data, key=identity, width=width, height=size, fit=ft.BoxFit.CONTAIN,
                         gapless_playback=True)) if data else ft.ProgressRing(width=18, height=18)
    return ft.Stack(width=width, height=size, controls=[
        ft.Container(width=width, height=size, alignment=ft.Alignment.CENTER, **backdrop(shell, "checker"),
                     border_radius=Radius.CONTROL, clip_behavior=ft.ClipBehavior.HARD_EDGE, content=content),
        ft.IconButton(icon=AppIcon.IMMERSIVE_END if large else AppIcon.IMMERSIVE, key="monitor-size", top=0, right=0,
                      tooltip=tr("Fit preview", "缩小预览", "プレビューを戻す") if large else
                              tr("Larger preview", "放大预览", "プレビューを拡大"),
                      on_click=lambda _e: enlarge(not large))])


def stage_form(shell, player, width, controls, *, identity="stage-preview", **kwargs):
    """Pin the preview and action row above and below the scrollable fields."""
    form = scroll_form(shell, width, controls, **kwargs)
    if shell.state.layout.width < max(860, 2 * width + 136) and form.height >= 270 and player is not None:
        form.controls.insert(0, Monitor(player, width, form.height, identity))
    return form
