"""Region tessellation and UV-space weight painting, with an isolated bind-pose sample."""
from __future__ import annotations

import asyncio
import io

import flet as ft
import flet.canvas as cv
from PIL import Image, ImageDraw

from ...core.spine_geometry import weight_color
from ...i18n import tr
from ...presentation.mesh_grid import Grid
from ..icons import AppIcon
from ..services import pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.editor_spine import SETUP
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Radius, Space
from .form import note, scroll_form
from .stage import backdrop
from .stage_panel import stage_dialog, stage_form


class Trial:
    def __init__(self, store, *, grid=False):
        self.doc, self.store = store.doc, store
        self.revision = store.state.revision
        self.ref = self.doc.mesh.attachment()
        self.surface = self.doc.mesh.surface
        self.previewed = self.closed = False
        self.grid = grid
        self.goal = None
        self.lock = asyncio.Lock()

    def current(self):
        return not self.closed and self.store.doc is self.doc and self.store.state.revision == self.revision

    def restore(self):
        if self.current() and self.previewed:
            self.doc.preview_slot()
            self.previewed = False
        if self.current() and self.doc.player:
            if self.grid:
                self.doc.player.mark_mesh(None)
            else:
                self.doc.mesh.weights()

    def close(self, _e=None):
        self.restore()
        self.closed = True

    def dismiss(self, _e):
        self.close()
        self.store.shell.dismiss_dialog()

    def apply(self, change):
        if self.current():
            change.commit(self.doc.session)
            self.closed = True
            if not self.grid:
                self.doc.mesh.weights()
            self.store.changed()
            if self.grid:
                self.doc.mesh.open()
            self.store.shell.dismiss_dialog()


@ft.component
def GridPanel(trial):
    shell = use_shell()
    palette, layout = palette_for(shell.page), shell.state.layout
    width = layout.dialog_width(334)
    doc = trial.doc
    counts, update = ft.use_state((4, 4))
    picture, show = ft.use_state(None)
    error, report = ft.use_state("")
    nx, ny = counts
    trial.goal = counts

    async def refresh():
        await asyncio.sleep(.09)
        async with trial.lock:
            if not trial.current() or trial.goal != counts:
                return
            try:
                change = Grid.make(doc.session, trial.ref, nx, ny)
                trial.previewed = True
                doc.preview_slot(change)
                doc.player.mark_mesh(change.overlay())
                if layout.compact:
                    await doc.player.flush()
                    if trial.current() and trial.goal == counts:
                        frame = await doc.player.capture()
                        show(pictures.export_preview(frame.crop(frame.getbbox()) if frame.getbbox() else frame, 760))
                report("")
            except REFUSED as exc:
                report(str(exc))

    ft.use_effect(refresh, [counts, layout.compact])

    def save(_e):
        try:
            trial.apply(Grid.make(doc.session, trial.ref, nx, ny))
        except REFUSED as exc:
            report(str(exc))

    def slider(key, label, n, fn):
        return ft.Row(spacing=Space.XS, controls=[
            note(shell, label), ft.Slider(key=key, value=n, min=1, max=48, divisions=47, expand=True, height=34,
                                         padding=Space.XS, on_change=lambda e: fn(round(e.control.value))),
            ft.Text(str(n), width=22)])

    parts = []
    if layout.compact:
        parts.append(ft.Container(width=width, height=168, bgcolor=palette.lowest, border_radius=Radius.CONTROL,
                                  alignment=ft.Alignment.CENTER, content=ft.Image(src=picture, fit=ft.BoxFit.CONTAIN)
                                  if picture else ft.ProgressRing()))
    parts.extend([
        note(shell, tr("Converts this region in all motions. Undo restores the original attachment.",
                       "此附件在全部动作中都会转为网格，可撤销回原贴图。", "全アニメーションでメッシュに変換します。元に戻せます。")),
        slider("grid-columns", tr("Columns", "列", "列"), nx, lambda n: update((n, ny))),
        slider("grid-rows", tr("Rows", "行", "行"), ny, lambda n: update((nx, n))),
        note(shell, tr(f"{(nx+1)*(ny+1)} vertices · {2*nx*ny} triangles", f"{(nx+1)*(ny+1)} 个顶点 · {2*nx*ny} 个三角形",
                       f"{(nx+1)*(ny+1)} 頂点 · {2*nx*ny} 三角形"))])
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg))
    parts.append(ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), key="grid-cancel", on_click=trial.dismiss),
        ft.FilledButton(tr("Convert", "转为网格", "変換"), key="grid-apply", on_click=save, disabled=bool(error))]))
    return scroll_form(shell, width, parts, height=(414 if layout.compact else 245) + (55 if error else 0))


def _panel(shell, trial, title, component):
    shell.page.show_dialog(stage_dialog(shell, modal=True, title=ft.Text(title),
                           on_dismiss=trial.close, content=component_content(component, trial)))


def show_grid(shell):
    store = shell.editor
    if store.doc and store.doc.art.current() and not store.state.busy:
        store.pause()
        store.doc.art.close()
        _panel(shell, Trial(store, grid=True), tr("Make mesh", "生成网格", "メッシュを作成"), GridPanel)

def _draw(art, points, triangles, values, selected, hot, size):
    scale = 2
    w, h = (max(1, round(d * scale)) for d in size)
    overlay = Image.new("RGBA", (w, h))
    if art:
        image = art.resize((w - 16 * scale, h - 16 * scale), Image.Resampling.LANCZOS)
        image.putalpha(image.getchannel("A").point(lambda a: round(.58 * a)))
        overlay.alpha_composite(image, (8 * scale, 8 * scale))
    draw = ImageDraw.Draw(overlay)
    xy = [(x * scale, y * scale) for x, y in points]
    for i in range(0, len(triangles), 3):
        a, b, c = triangles[i:i + 3]
        draw.line((xy[a], xy[b], xy[c], xy[a]), fill=(43, 94, 149, 218), width=2)
    radius = 4 if len(xy) > 750 else 7
    for i, (x, y) in enumerate(xy):
        r = radius + (2 if i in selected else 0)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=weight_color(values[i]),
                     outline=(255, 252, 174) if i in selected else (16, 36, 51), width=2)
    x, y = xy[hot]
    for offset, color in ((3, (16, 36, 51)), (5, (255, 255, 255))):
        r = radius + offset
        draw.ellipse((x - r, y - r, x + r, y + r), outline=color, width=2)
    output = io.BytesIO()
    overlay.save(output, "PNG", compress_level=1)
    return output.getvalue()


@ft.component
def BrushMap(brush, w, h, image, radius, points, tap, start, paint, end):
    shell = use_shell()
    palette = palette_for(shell.page)
    pointer, hover = ft.use_state(None)

    def move(e, action=None):
        if action:
            action(e)
        hover((e.local_position.x, e.local_position.y))

    def release(event):
        end(event)
        hover(None)

    layers = [ft.Container(width=w, height=h, **backdrop(shell, "checker"),
                           clip_behavior=ft.ClipBehavior.HARD_EDGE, border_radius=Radius.CONTROL, alignment=ft.Alignment.CENTER,
                           content=ft.Image(key="weight-heat", src=image, fit=ft.BoxFit.FILL, width=w, height=h,
                                            gapless_playback=True) if image else ft.ProgressRing())]
    if pointer:
        marks = [cv.Circle(*pointer, radius, paint=ft.Paint(style=ft.PaintingStyle.STROKE, stroke_width=stroke, color=color))
                 for color, stroke in ((palette.surface, 3), (palette.primary, 1.5))]
        if brush.strokes and len(brush.strokes) <= 720:
            marks.extend(cv.Circle(*points[i], 5., paint=ft.Paint(style=ft.PaintingStyle.STROKE, stroke_width=2,
                         color=ft.Colors.with_opacity(.3 + .7 * alpha, palette.primary))) for i, alpha in brush.strokes.items())
        layers.append(cv.Canvas(width=w, height=h, shapes=marks))
    return ft.GestureDetector(key="weight-map", width=w, height=h, drag_interval=24, hover_interval=32, on_tap_up=tap,
                              on_hover=move, on_exit=lambda _: hover(None), on_pan_start=lambda e: move(e, start),
                              on_pan_update=lambda e: move(e, paint), on_pan_end=release, mouse_cursor=ft.MouseCursor.PRECISE,
                              content=ft.Stack(width=w, height=h, controls=layers))


@ft.component
def Paint(trial, brush, art):
    shell = use_shell()
    layout, doc = shell.state.layout, trial.doc
    width = layout.dialog_width(418)
    side = (width - Space.SM) / 2
    selected = frozenset(doc.state.vertices)
    masked, mask = ft.use_state(bool(selected))
    bone, target = ft.use_state(brush.parent)
    radius, resize = ft.use_state(30)
    strength, adjust = ft.use_state(.5)
    mode, choose = ft.use_state("add")
    revision, update = ft.use_state(0)
    error, report = ft.use_state("")
    image, show = ft.use_state(None)
    if not trial.current():
        return ft.Container()
    scale = min(width / art.width, 250 / art.height)
    w, h = max(36, art.width * scale), max(36, art.height * scale)
    points = [(u * (w - 16) + 8, v * (h - 16) + 8) for u, v in brush.uvs]
    allowed = selected if masked else ()
    values = brush.weights(bone)
    palette = palette_for(shell.page)
    stamp = (revision, bone, w, h)
    trial.goal = stamp

    async def render():
        async with trial.lock:
            if not trial.current() or trial.goal != stamp:
                return
            try:
                data = await asyncio.to_thread(_draw, art, points, trial.surface.triangles, values, selected, brush.hot, (w, h))
                if trial.current() and trial.goal == stamp:
                    show(data)
                    doc.mesh.weights(values)
            except REFUSED as exc:
                report(str(exc))

    ft.use_effect(render, [stamp])

    def edited(fn, *args):
        if not trial.current():
            return
        try:
            if trial.previewed:
                trial.restore()
            changed = fn(*args)
            report(tr("No change. Paint a second bone before erasing the last one.",
                      "权重未变。要减去唯一的父骨骼权重，请先涂上另一根骨骼。", "ウェイト未変更。別のボーンにウェイトを追加してください。")
                   if changed is False else "")
            update(revision + 1)
        except REFUSED as exc:
            report(str(exc))

    def execute(preview):
        try:
            operation = brush.proposal()
            if preview:
                trial.previewed = True
                doc.preview_slot(operation)
                doc.mesh.weights(values)
                report("")
            else:
                trial.apply(operation)
        except REFUSED as exc:
            report(str(exc))

    def start(event):
        xy = event.local_position.x, event.local_position.y
        brush.sample(points, xy)
        brush.stroke(points, xy, radius, allowed, start=True)

    def paint(event):
        xy = event.local_position.x, event.local_position.y
        brush.stroke(points, xy, radius, allowed)

    def end(_e):
        if mode == "inspect":
            update(revision + 1)
        else:
            edited(brush.finish, bone, mode, strength)

    def tap(event):
        start(event)
        end(event)

    def all_points(command):
        edited(brush.edit, dict.fromkeys(allowed or range(len(points)), 1.), bone, command, strength)

    def slider(key, label, value, units, low, high, divisions, change):
        return ft.Row(spacing=Space.SM, controls=[
            note(shell, label), ft.Slider(key="weight-" + key, value=value, min=low, max=high, divisions=divisions, height=26,
                                         expand=True, padding=0, on_change=lambda e: change(e.control.value)), note(shell, units)])

    kinds = dict(add=tr("Add", "增加", "加算"), erase=tr("Erase", "减弱", "減算"), set=tr("Set", "指定", "設定"),
                 smooth=tr("Smooth", "平滑", "平滑化"), inspect=tr("Inspect", "取样", "確認"))
    parts = [
        ft.Container(alignment=ft.Alignment.CENTER, content=BrushMap(
            brush, w, h, image, 6 if mode == "inspect" else radius, points, tap, start, paint, end)),
        ft.Dropdown(key=f"weight-bone-{bone}", width=width, label=tr("Bone · blue 0 to red 1", "骨骼 · 蓝 0 至红 1", "ボーン · 青 0 から赤 1"),
                    dense=True, value=str(bone), editable=True, enable_filter=True, menu_height=250,
                    options=[ft.DropdownOption(key=str(i), text=name) for i, name in enumerate(brush.names) if brush.binding.transforms[i]],
                    on_select=lambda e: target(int(e.control.value))),
        ft.Row(spacing=Space.SM, wrap=True, controls=[
            ft.Dropdown(key="weight-mode", width=side, value=mode, dense=True, label=tr("Brush", "笔刷", "ブラシ"),
                        options=[ft.DropdownOption(key=k, text=v) for k, v in kinds.items()],
                        on_select=lambda e: choose(e.control.value)),
            ft.Container(width=side, content=ft.Checkbox(value=masked, disabled=not selected, on_change=lambda e: mask(e.control.value),
                         label=tr(f"Selected ({len(selected)})", f"仅选中 ({len(selected)})", f"選択のみ ({len(selected)})")))]),
        slider("radius", tr("Radius", "半径", "半径"), radius, f"{radius} px", 3, 160, 157, lambda n: resize(round(n))),
        slider("value", tr("Weight", "权重", "ウェイト"), strength, f"{strength:.0%}", 0., 1., 100, adjust),
        ft.Row(wrap=True, run_spacing=0, spacing=0, controls=[
            note(shell, f"#{brush.hot + 1}"),
            *[ft.TextButton(f"{brush.names[k]} {weight:.1%}", on_click=lambda _e, i=k: target(i))
              for k, weight in sorted(brush.row(brush.hot).items(), key=lambda pair: -pair[1])]]),
        ft.Row(wrap=True, run_spacing=0, spacing=0, controls=[
            ft.TextButton(tr("Set selection", "设定选中点", "選択に設定") if allowed else tr("Set all", "设定全部点", "すべてに設定"),
                          key="weight-set", on_click=lambda _e: all_points("set")),
            ft.TextButton(tr("Keep top 4", "保留前四骨", "上位 4 つ"), on_click=lambda _e: all_points("prune")),
            ft.TextButton(tr("Reset", "恢复", "戻す"), on_click=lambda _e: all_points("reset"))]),
        note(shell, tr("Affects linked meshes and all motions. Rebind preserves the setup pose. Existing animation can change.",
                       "影响关联网格与全部动作。改绑保持初始姿势，播放时的形变可能改变。",
                       "リンク先と全モーションに反映されます。セットアップは維持しますが動きは変わる場合があります。"))]
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg))
    parts.append(ft.Row(wrap=True, spacing=0, run_spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.IconButton(icon=AppIcon.UNDO, disabled=not brush.history, tooltip=tr("Undo stroke", "撤销笔画", "元に戻す"),
                      on_click=lambda _e: edited(brush.undo)),
        ft.IconButton(icon=AppIcon.REDO, disabled=not brush.future, tooltip=tr("Redo stroke", "重做笔画", "やり直し"),
                      on_click=lambda _e: edited(brush.undo, True)),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), key="weight-cancel", on_click=trial.dismiss),
        ft.TextButton(tr("Try", "试用", "試す"), key="weight-try", disabled=not brush.changed, on_click=lambda _e: execute(True)),
        ft.FilledButton(tr("Apply", "应用", "適用"), key="weight-apply", disabled=not brush.changed, on_click=lambda _e: execute(False))]))
    return stage_form(shell, doc.player, width, parts, height=664, footer=2 if error else 1)


@ft.component
def WeightPanel(trial):
    shell = use_shell()
    data, bind = ft.use_state(None)
    error, report = ft.use_state("")

    async def load():
        try:
            doc = trial.doc
            region = doc.region_of(trial.ref.slot)
            if not region:
                raise ValueError(tr("The mesh has no matching atlas region.", "网格找不到匹配的图集图片。", "アトラス画像が見つかりません。"))
            art = doc.region_image(region)
            art.thumbnail((920, 610), Image.Resampling.LANCZOS)
            brush = await doc.mesh.brush(SETUP)
            if trial.current():
                bind((brush, art))
        except REFUSED as exc:
            if trial.current():
                report(str(exc))

    ft.use_effect(load, [])
    if data:
        return Paint(trial, *data)
    return ft.Column(tight=True, width=shell.state.layout.dialog_width(380), controls=[
        note(shell, error) if error else ft.ProgressBar(),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=trial.dismiss)])


def show_weights(shell):
    store = shell.editor
    if store.doc and store.doc.mesh.surface and not store.state.busy:
        store.pause()
        store.doc.mesh.cancel()
        _panel(shell, Trial(store), tr("Paint weights", "绘制骨骼权重", "ウェイトをペイント"), WeightPanel)
