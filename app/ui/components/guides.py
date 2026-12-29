"""Transparent stage aids. No part of this overlay enters the recorded image."""
from __future__ import annotations

import asyncio

import flet as ft
import flet.canvas as cv

from ...i18n import tr
from ..icons import AppIcon, StateIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import ONION, Space
from .form import hint, note, number_input
from .stage import backdrop
from .stage_panel import stage_dialog, use_scrubber


def _rules(stage, mode):
    """Frame the displayed image inside any letterboxing."""
    w, h = stage.shown
    left, top = (stage.width - w) / 2, (stage.height - h) / 2
    xs = (0., .5, 1.) if mode == "center" else (0., 1 / 3, 2 / 3, 1.)
    if mode == "grid":
        xs = [n / 10 for n in range(11)]
    if mode == "safe":
        for ratio in (0., .05, .1):
            a, b = left + w * ratio, top + h * ratio
            c, d = left + w * (1 - ratio), top + h * (1 - ratio)
            yield from ((a, b, c, b), (c, b, c, d), (a, d, c, d), (a, b, a, d))
        return
    for v in xs:
        yield left + w * v, top, left + w * v, top + h
        yield left, top + h * v, left + w, top + h * v


@ft.component
def OnionLayer(store):
    """Keep this control mounted to avoid reparenting either model player."""
    g, _ = ft.use_state(store.guides)
    ft.use_state(store.state)
    doc = store.doc
    ft.use_state(doc.state if doc else store.state)
    state, show = ft.use_state(None)
    stamp = ft.use_ref()
    request = store.onion.request(store)
    scrub = use_scrubber(request[0] if request else None)
    stamp.current = request

    def stopped():
        return stamp.current != request or doc is not store.doc or not g.onion

    async def update():
        if not request:
            show(None)
            if not g.onion:
                store.onion.reset()
            return
        await asyncio.sleep(.036)
        if not stopped():
            try:
                picture = await store.onion.render(doc, request, stopped, scrub=scrub)
                if not stopped():
                    show((request, picture))
            except InterruptedError:
                pass
            except REFUSED as exc:
                if not stopped():
                    g.onion = False
                    store.shell.failed(tr("Onion skin unavailable", "无法读取相邻帧", "オニオンスキンを表示できません"), exc)

    ft.use_effect(update, [request])
    if not request or not state or state[0] != request or not g.stage:
        return ft.Container(width=0, height=0, ignore_interactions=True)
    w, h = g.stage.shown
    return ft.Container(expand=True, alignment=ft.Alignment.CENTER, ignore_interactions=True, content=ft.Image(
            key="onion-skin", src=state[1], width=w, height=h, opacity=g.ghost_alpha, fit=ft.BoxFit.FILL))


@ft.component
def GuidesLayer(store, editor):
    shell = use_shell()
    g, _ = ft.use_state(store.guides)
    ft.use_state(store.doc.state if editor and store.doc else store.state)
    stage, ref = g.stage, g.paper
    following = not editor and store.state.camera_active and g.visible and g.follow

    async def sync_camera():
        while following and store.player is not None:
            if g.view != store.view:
                g.view = store.view
            await asyncio.sleep(1 / 30)

    ft.use_effect(sync_camera, [following, store.player])
    if not stage or not (g.grid or (g.visible and ref)):
        return ft.Container(width=0, height=0, ignore_interactions=True)
    palette = palette_for(shell.page)
    visuals, parts = [], []
    if ref and g.visible:
        mirror = store.doc.state.mirrored if editor and store.doc else getattr(store.state, "mirrored", False)
        left, top, w, h, flip = g.position(mirror)
        cut = g.divider * stage.width if g.split else stage.width
        if g.split:
            visuals.append(ft.Container(left=0, top=0, bottom=0, width=cut, **backdrop(shell, store.state.backdrop)))
        visuals.append(ft.Stack(left=0, width=cut, top=0, bottom=0, clip_behavior=ft.ClipBehavior.HARD_EDGE, controls=[
            ft.Image(key="ref", src=ref.data, left=left, top=top, width=w, height=h, fit=ft.BoxFit.FILL,
                     opacity=1.0 if g.split else g.opacity, scale=ft.Scale(scale_x=-1, scale_y=1) if flip else None)]))
        if g.split:
            def slide(event):
                if event.local_delta and g.stage:
                    g.divider = min(.98, max(.02, g.divider + event.local_delta.x / g.stage.width))

            parts.append(ft.GestureDetector(key="reference-divider", left=cut - 12, top=0, bottom=0, width=24, drag_interval=16,
                         mouse_cursor=ft.MouseCursor.RESIZE_LEFT_RIGHT, on_horizontal_drag_update=slide,
                         content=ft.Stack(alignment=ft.Alignment.CENTER, controls=[
                             ft.Container(width=2, left=11, top=0, bottom=0, bgcolor=palette.primary),
                             ft.Container(width=24, height=32, border_radius=Space.SM, bgcolor=palette.primary,
                                          alignment=ft.Alignment.CENTER, content=ft.Icon(AppIcon.GUIDES, size=18, color=palette.on_primary))])))
    if g.grid:
        styles = (ft.Paint(color=ft.Colors.with_opacity(.38, palette.on_surface), stroke_width=2),
                  ft.Paint(color=ft.Colors.with_opacity(.9, palette.surface), stroke_width=.8))
        visuals.append(cv.Canvas(left=0, top=0, right=0, bottom=0, shapes=[
            cv.Line(*line, paint=p) for line in _rules(stage, g.grid) for p in styles]))
    parts.insert(0, ft.Container(left=0, top=0, right=0, bottom=0, ignore_interactions=True,
                                 content=ft.Stack(controls=visuals, clip_behavior=ft.ClipBehavior.HARD_EDGE)))
    return ft.Stack(left=0, top=0, right=0, bottom=0, controls=parts)


@ft.component
def guide_button(shell, store, *, editor, disabled):
    g, _ = ft.use_state(store.guides)
    return ft.IconButton(AppIcon.GUIDES, disabled=disabled, on_click=lambda _e: show_guides(shell, store, editor=editor),
                         tooltip=hint(tr("Compare and guides", "参考图与辅助线", "比較とガイド"), "guides"),
                         icon_color=palette_for(shell.page).primary if g.grid or g.visible or g.onion else None)


@ft.component
def OnionSettings(store, width):
    shell = use_shell()
    g, _ = ft.use_state(store.guides)
    controls = [ft.Checkbox(key="onion-toggle", label=hint(tr("Onion skin", "自动洋葱皮", "オニオンスキン"), "onion"),
                            value=g.onion, on_change=lambda e: setattr(g, "onion", bool(e.control.value)))]

    def amount(field, label, low, high):
        def change(value):
            if low <= value <= high and value.is_integer():
                setattr(g, field, int(value))
                if g.earlier + g.later == 0:
                    setattr(g, "later" if field == "earlier" else "earlier", 1)

        return number_input(shell, label, getattr(g, field), change, width=85, digits=0)

    before = amount("earlier", tr("Before", "前帧数", "前"), 0, 3)
    after = amount("later", tr("After", "后帧数", "後"), 0, 3)
    gap = amount("stride", tr("Step", "帧间隔", "間隔"), 1, 24)
    if g.onion:
        choices = {"line": tr("Outlines", "轮廓", "輪郭"), "tint": tr("Tinted", "双色", "色分け"),
                   "natural": tr("Original color", "原色", "元の色")}
        controls += [
            ft.Row(wrap=True, spacing=Space.SM, controls=[
                ft.Dropdown(key="onion-style", width=122, dense=True, value=g.ghost_style,
                            options=[ft.DropdownOption(key=k, text=v) for k, v in choices.items()],
                            on_select=lambda e: setattr(g, "ghost_style", e.control.value)),
                ft.Checkbox(key="onion-keys", label=tr("Keyframes", "按关键帧", "キー単位"), width=144,
                            value=g.ghost_keys, on_change=lambda e: setattr(g, "ghost_keys", bool(e.control.value)))]),
            ft.Row(wrap=True, controls=[before, after, *([] if g.ghost_keys else [gap])]),
            ft.Row(controls=[ft.Text(tr("Opacity", "不透明度", "不透明度")),
                             ft.Slider(expand=True, min=.05, max=1., divisions=19, value=g.ghost_alpha, height=28,
                                       on_change=lambda e: setattr(g, "ghost_alpha", e.control.value)),
                             ft.Text(f"{g.ghost_alpha:.0%}")]),
            ft.Row(wrap=True, spacing=Space.SM, controls=[
                ft.Text(tr("Earlier", "前帧", "前のコマ"), color=ONION[0]), ft.Text(tr("Later", "后帧", "次のコマ"), color=ONION[1]),
                note(shell, tr("Up to 3 each · paused only", "各 0–3 帧 · 仅暂停时显示", "前後各 0～3 枚・停止時のみ"))]),
            note(shell, tr("Current track only. Empty tracks have no neighbors.", "按所选轨道取样。空轨道没有相邻关键帧。", "選択トラックのキーを使用します。")
                 if g.ghost_keys else tr("Step by 1–24 frames.", "帧间隔范围为 1–24。", "間隔は 1～24 コマ。"))]
    return ft.Column(width=width, tight=True, spacing=Space.SM, controls=controls)


@ft.component
def Settings(store, editor):
    shell = use_shell()
    g, _ = ft.use_state(store.guides)
    width = shell.state.layout.dialog_width(360)
    choices = {"": tr("No guides", "无辅助线", "ガイドなし"), "center": tr("Center", "中心线", "中心線"),
               "thirds": tr("Rule of thirds", "三分线", "三分割線"), "grid": tr("Grid", "网格", "グリッド"),
               "safe": tr("Safe area · 90% / 80%", "安全区 · 90% / 80%", "セーフエリア · 90% / 80%")}

    def pin(label, step=0, outside=False):
        async def load(_e):
            await g.pin(store, step, external=outside)

        return ft.TextButton(label, on_click=load, disabled=g.busy)

    def adjust(title, name, a, b):
        value = getattr(g, name)
        return ft.Row(spacing=Space.XS, controls=[
            ft.Text(title, width=58, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ft.Slider(expand=True, min=a, max=b, value=value, height=28, divisions=round(100 * (b - a)),
                      on_change=lambda e: setattr(g, name, e.control.value)),
            ft.Text(f"{value:.0%}", width=52, text_align=ft.TextAlign.RIGHT)])

    controls = [
        ft.Dropdown(label=tr("Framing", "构图辅助", "構図"), value=g.grid or "-", width=width, dense=True,
                    options=[ft.DropdownOption(key=k or "-", text=v) for k, v in choices.items()],
                    on_select=lambda e: setattr(g, "grid", "" if e.control.value == "-" else e.control.value)),
        ft.Row(spacing=Space.XS, wrap=True, controls=[
            pin(hint(tr("Pin frame", "固定本帧", "現在のコマを固定"), "pin_reference")),
            pin(tr("Open image…", "打开参考图…", "画像を開く…"), outside=True)])]
    if editor and store.duration:
        controls.append(OnionSettings(store, width))
        controls.append(ft.Row(spacing=Space.XS, wrap=True, controls=[
            pin(tr("Previous frame", "参考上一帧", "前のコマを参照"), -1), pin(tr("Next frame", "参考下一帧", "次のコマを参照"), 1)]))
    if g.busy:
        controls.append(ft.ProgressBar())
    if ref := g.paper:
        controls.extend([
            ft.Row(spacing=Space.XS, controls=[
                ft.IconButton(StateIcon.VISIBLE.pick(g.visible), on_click=lambda _e: g.toggle(store),
                              tooltip=hint(tr("Show reference", "显示参考图", "参照画像を表示"), "show_reference")),
                ft.Text(ref.title, tooltip=ref.title, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ft.IconButton(AppIcon.REMOVE, tooltip=tr("Remove", "移除参考图", "削除"), on_click=lambda _e: g.clear())]),
            ft.Row(wrap=True, spacing=Space.SM, controls=[
                ft.Checkbox(value=g.split, on_change=lambda e: setattr(g, "split", bool(e.control.value)),
                            label=tr("Split view", "左右对照", "分割表示")),
                ft.Checkbox(value=g.follow, on_change=lambda e: setattr(g, "follow", bool(e.control.value)),
                            label=tr("Follow camera", "跟随视角", "視点に追従"))]),
            adjust(tr("Split", "分界", "境界"), "divider", .02, .98) if g.split else
            adjust(tr("Opacity", "透明度", "不透明度"), "opacity", 0, 1),
            adjust(tr("Scale", "缩放", "倍率"), "zoom", .1, 3),
            adjust("X", "dx", -1, 1), adjust("Y", "dy", -1, 1),
            ft.TextButton(tr("Reset alignment", "复位参考图位置", "位置をリセット"), on_click=lambda _e: g.reset_alignment())])
    controls += [
        note(shell, tr("Stage only. Drag the divider after closing this panel.", "仅在舞台显示。关闭面板后可直接拖动分界线。",
                       "ステージ専用です。パネルを閉じると境界線をドラッグできます。")),
        ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
            ft.FilledButton(tr("Done", "完成", "完了"), on_click=lambda _e: shell.dismiss_dialog())])]
    return ft.Column(width=width, tight=True, spacing=Space.SM, controls=controls)


def show_guides(shell, store, *, editor):
    if store.player is None:
        return
    shell.page.show_dialog(stage_dialog(shell,
        modal=True, scrollable=True,
        title=ft.Text(tr("Compare and guides", "参考图与辅助线", "比較とガイド")), content=component_content(Settings, store, editor)))
