"""Use the real positions, with one cached pose per player. No screen or other app contents."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ...presentation.desktop_map import Map, workspace
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..stores.desktop import FILL
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .form import badge, note


def _screen(area, transform, colors):
    bounds = transform.rect(area)
    faint = ft.Colors.with_opacity(.12, colors.primary)
    return ft.Container(**bounds, bgcolor=colors.primary_container, border_radius=Radius.CHIP,
                         clip_behavior=ft.ClipBehavior.ANTI_ALIAS, content=ft.Stack(controls=[
        *(ft.Container(top=0, bottom=0, width=1, left=bounds["width"] * i / 4, bgcolor=faint) for i in range(1, 4)),
        *(ft.Container(left=0, right=0, height=1, top=bounds["height"] * i / 4, bgcolor=faint) for i in range(1, 4))]))


def _model(store, pet, frame, transform, selected, colors):
    rect = transform.rect(frame)
    portrait = store.portraits.get(pet.number)
    w, h = rect["width"], rect["height"]
    thumb = ft.Image(src=portrait, width=w * FILL, height=h * FILL, fit=ft.BoxFit.CONTAIN,
                     scale=ft.Scale(scale_x=-1, scale_y=1) if pet.mirror else None) if portrait else ft.Icon(AppIcon.MODEL)
    label = ft.Container(left=Space.XS, top=Space.XS, width=Size.ICON, height=Size.ICON, border_radius=Radius.FULL,
                         bgcolor=colors.primary if selected else colors.card, alignment=ft.Alignment.CENTER,
                         content=ft.Text(str(pet.number), style=text_style(TYPE.badge, color=colors.on_primary if selected else colors.on_surface)))
    return ft.Container(key=f"desktop-map-{pet.number}", **rect, border_radius=Radius.CHIP,
                        bgcolor=ft.Colors.with_opacity(.36, colors.card) if selected else None,
                        border=ft.Border.all(2, colors.primary) if selected else None,
                        content=ft.Stack(fit=ft.StackFit.EXPAND, controls=[
                            ft.Container(alignment=ft.Alignment.CENTER, content=thumb, opacity=max(.25, pet.opacity) if pet.visible else .24),
                            label]))


@ft.component
def PlacementMap(pets, selected, screens, size):
    shell = use_shell()
    store = shell.desktop
    colors = palette_for(shell.page)
    width, height = size
    drag = ft.use_ref()
    preview, show = ft.use_state(None)
    # Selected gets first hit, even underneath another layer. The rail can select fully occluded ones.
    models = sorted((p for p in pets if p.frame), key=lambda p: (p == selected, p.mode != "wallpaper", p.mode == "floating"))
    if not models:
        return note(shell, tr("The window manager did not report model positions.",
                              "窗口管理器没有提供坐标，可用下方控件调整。", "ウィンドウの位置を取得できません。"))
    areas, known = workspace([p.frame for p in models], (*screens, *(p.area for p in models)))
    transform = Map.within(areas, width, height)

    def point(event):
        pos = event.local_position
        return transform.at(pos.x, pos.y)

    def hit(x, y):
        return next((p for p in reversed(models) if p.frame.distance(x, y) == 0), None)

    def commit(number, frame):
        if number in {p.number for p in store.state.pets}:
            store.state.selected = number
            shell.page.run_task(store.configure, number, x=frame.x, y=frame.y)

    def tap(event):
        drag.current = None
        x, y = point(event)
        if touched := hit(x, y):
            store.state.selected = touched.number
        elif selected.frame and not min(s.distance(x, y) for s in areas):
            commit(selected.number, transform.place(selected.frame, x, y))

    def down(event):
        x, y = point(event)
        target = hit(x, y) or selected
        frame = target.frame
        if frame:
            offset = (x - frame.x, y - frame.y) if frame.distance(x, y) == 0 else None
            drag.current = (target.number, frame, offset)

    def move(event):
        if drag.current:
            number, frame, offset = drag.current
            target = transform.place(frame, *point(event), offset=offset)
            drag.current = number, target, offset
            show((number, target))

    def clear(_event):
        drag.current = None
        show(None)

    def finish(event):
        if drag.current:
            number, target, _ = drag.current
            commit(number, target)
        clear(event)

    number, frame = preview or (selected.number, selected.frame)
    layers = [_screen(area, transform, colors) for area in areas]
    for pet in sorted(models, key=lambda p: p.number == number):
        current = pet.number == number
        layers.append(_model(store, pet, frame if current else pet.frame, transform, current, colors))
    canvas = ft.GestureDetector(
        key="desktop-map", width=width, height=height, mouse_cursor=ft.MouseCursor.GRAB, drag_interval=24,
        on_tap_up=tap, on_pan_down=down, on_pan_update=move, on_pan_end=finish, on_pan_cancel=clear,
        content=ft.Container(bgcolor=colors.container, border_radius=Radius.CARD, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                             content=ft.Stack(fit=ft.StackFit.EXPAND, controls=layers)))
    status = (tr("Hidden", "已隐藏", "非表示") if not selected.visible else tr("Paused", "已暂停", "一時停止")
              if selected.paused else tr("Playing", "播放中", "再生中"))
    title = tr("Position", "位置", "位置") if known else tr("Relative position", "相对位置", "相対位置")
    loc = f"X {frame.x}   Y {frame.y}" if frame else "—"
    return ft.Column(tight=True, spacing=Space.SM, controls=[
        canvas,
        ft.Row(controls=[ft.Text(f"{title}   {loc}", expand=True, max_lines=1,
                                 overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label, color=colors.on_surface_variant)),
                         badge(shell, status, "success" if selected.visible and not selected.paused else "info")]),
        note(shell, tr("Drag a model or tap empty space to position the selected model.",
                       "拖动角色调整位置，或点按空白处移动选中角色。",
                       "ドラッグで移動。空いている場所を押すと、選択したモデルをそこに配置します。"))])
