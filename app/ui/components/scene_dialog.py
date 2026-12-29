"""Session backdrop and overlays for both stages, stills and animation output."""
from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from ...core.animation_render import ExportOptions, safe_name
from ...core.scene import MAX_LAYERS, Scene
from ...i18n import tr
from ...presentation.scene_edit import Draft, append
from ..icons import AppIcon
from ..services import pickers, pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Space
from .form import note, number_input, scroll_form
from .stage import backdrop


def _size(width, height, limit):
    scale = min(2., limit / max(1, width, height))
    return max(1, round(scale * width)), max(1, round(scale * height))


@ft.component
def SceneryLayer(store, front):
    shell = use_shell()
    state, _ = ft.use_state(shell.scenery)
    guides, _ = ft.use_state(store.guides)
    active = state.current
    shown = guides.stage.shown if guides.stage else (0, 0)
    size = _size(*shown, 1920)
    image, show = ft.use_state(None)
    stamp = ft.use_ref()
    stamp.current = (active, front, size)
    painted = bool(min(shown) and any(row.front == front and row.visible and row.opacity for row in active.layers))

    async def paint():
        if not painted:
            show(None)
            return

        def render():
            return pictures.export_preview(active.render(size, front=front), 1920)

        await asyncio.sleep(.05)
        if stamp.current == (active, front, size):
            data = await asyncio.to_thread(render)
            if stamp.current == (active, front, size):
                show((active, data))

    ft.use_effect(paint, [active, front, size, painted])
    if not painted or not image or active != image[0]:
        return ft.Container(width=0, height=0, ignore_interactions=True)
    return ft.Container(expand=True, alignment=ft.Alignment.CENTER, ignore_interactions=True,
                        content=ft.Image(key=f"scenery-{front}", src=image[1], width=shown[0], height=shown[1], fit=ft.BoxFit.FILL))


@ft.component
def SceneView(store, trial, scene, width, change, report):
    """Freeze a clean pose. Dragging the artwork here never disturbs the model or camera."""
    actor, capture = ft.use_state(None)
    data, show = ft.use_state(None)
    stamp = ft.use_ref()
    stamp.current = scene
    player = store.player
    source = getattr(player, "render_size", None) or getattr(player, "_size", None) or (640, 480)
    aspect = source[0] / max(1, source[1])
    width = min(width, (156 if store.shell.state.layout.compact else 224) * aspect)
    height = width / aspect

    async def snapshot():
        try:
            doc = getattr(store, "doc", None)
            if doc:
                w, h = _size(width, height, 832)
                t = store.time
                options = ExportOptions("pose", max(16, w), max(16, h), start=t, end=t + .001)
                still = await doc.export_animation(None, options, keep_view=True, progress=lambda _: None, cancelled=lambda: False)
            else:
                still = await store.picture()
            still.thumbnail((832, 832))
            capture(still)
        except REFUSED as exc:
            report(str(exc))

    async def refresh():
        if actor is None:
            return

        def composite():
            return pictures.export_preview(scene.prepare(actor.size).render(actor), 832)

        await asyncio.sleep(.025)
        if scene == stamp.current:
            try:
                image = await asyncio.to_thread(composite)
                if scene == stamp.current:
                    show(image)
            except REFUSED as exc:
                report(str(exc))

    ft.use_effect(snapshot, [player])
    ft.use_effect(refresh, [scene, actor])

    def pan(event):
        if event.local_delta:
            change(trial.pan, event.local_delta.x / width, event.local_delta.y / height)

    return ft.Container(alignment=ft.Alignment.CENTER, content=ft.GestureDetector(
        key="scene-pan", drag_interval=16, on_pan_start=lambda _e: setattr(trial, "group", ""), on_pan_update=pan,
        content=ft.Container(width=width, height=height, alignment=ft.Alignment.CENTER, **backdrop(store.shell, store.state.backdrop),
                     content=ft.Image(src=data, width=width, height=height, fit=ft.BoxFit.FILL) if data else ft.ProgressRing())))


@ft.component
def Transform(trial, layer, change, width):
    shell = use_shell()

    def edit(group="", **fields):
        change(trial.edit, group, **fields)

    def check(label, name):
        size = (110 if name == "front" else 80) if width >= 300 else 85
        return ft.Checkbox(key=f"scene-{name}", label=label, width=size, value=getattr(layer, name),
                           on_change=lambda e: edit(**{name: bool(e.control.value)}))

    def adjust(name, label, lo, hi):
        value = getattr(layer, name)
        return ft.Row(spacing=Space.XS, controls=[
            ft.Text(label), ft.Slider(key=f"scene-{name}", expand=True, min=lo, max=hi, value=value, label="{value}",
                          on_change_start=lambda _e: setattr(trial, "group", ""),
                          on_change=lambda e: edit(name, **{name: float(e.control.value)})),
            number_input(shell, "%", 100 * value, lambda v: edit(**{name: v / 100}), digits=2, width=76)])

    fits = {"cover": tr("Fill", "铺满裁切", "全面"),
            "contain": tr("Fit", "完整显示", "全体"), "stretch": tr("Stretch", "拉伸", "伸縮")}
    return ft.Column(tight=True, spacing=Space.XS, controls=[
        ft.Row(wrap=True, spacing=Space.XS, run_spacing=0, controls=[
            check(tr("Show", "显示", "表示"), "visible"),
            check(tr("Foreground", "前景", "前景"), "front"),
            check(tr("Flip", "镜像", "反転"), "flip")]),
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            ft.Dropdown(key=f"scene-fit-{layer.fit}", width=min(140, width), value=layer.fit, dense=True,
                        options=[ft.DropdownOption(key=v, text=text) for v, text in fits.items()],
                        on_select=lambda e: edit(fit=e.control.value)),
            number_input(shell, "X %", 100 * layer.x, lambda v: edit(x=v / 100), width=83),
            number_input(shell, "Y %", 100 * layer.y, lambda v: edit(y=v / 100), width=83),
            ft.IconButton(icon=AppIcon.REPLAY, tooltip=tr("Reset placement", "重置位置和缩放", "位置と拡大率をリセット"),
                          on_click=lambda _e: edit(scale=1., x=0., y=0.))]),
        adjust("scale", tr("Scale", "缩放", "倍率"), .01, 8.),
        adjust("opacity", tr("Opacity", "不透明度", "不透明度"), 0., 1.)])


@ft.component
def SceneEditor(store, trial):
    shell = use_shell()
    width = shell.state.layout.dialog_width(508)
    error, report = ft.use_state("")
    visible, toggle = ft.use_state(shell.scenery.visible)
    working, busy = ft.use_state(False)
    revision, refresh = ft.use_state(0)
    scene, layer = trial.scene, trial.layer

    def change(fn, *args, **fields):
        try:
            fn(*args, **fields)
            report("")
            refresh(revision + 1)
        except REFUSED as exc:
            report(str(exc))

    async def read(package):
        busy(True)
        try:
            if package:
                files = await pickers.pick_files(tr("Open scene", "打开布景包", "シーンを開く"), ["zip"], multiple=False)
                if files:
                    change(trial.commit, await asyncio.to_thread(Scene.load, Path(files[0])))
            else:
                files = await pickers.pick_files(tr("Choose images", "选择布景图片", "画像を選択"),
                                                 ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"])
                if files:
                    change(trial.commit, await asyncio.to_thread(append, scene, files))
        except REFUSED as exc:
            report(str(exc))
        finally:
            busy(False)

    async def save(_e):
        busy(True)
        try:
            name = safe_name(store.state.name) + ".scene"
            path = await shell._export_file(tr("Save scene", "保存布景包", "シーンを保存"), name, ".zip")
            if path:
                await asyncio.to_thread(scene.save, path)
                await shell.saved(tr("Scene saved", "布景包已保存", "シーンを保存しました"), path)
        except REFUSED as exc:
            report(str(exc))
        finally:
            busy(False)

    def apply(_e):
        shell.scenery.layout, shell.scenery.visible = trial.scene, visible
        shell.dismiss_dialog()

    def icon(name, label, fn, *args, off=False):
        return ft.IconButton(icon=name, tooltip=label, disabled=off or working, on_click=lambda _e: change(fn, *args))

    def caption(i):
        row = scene.layers[i]
        side = tr("Front", "前景", "前景") if row.front else tr("Back", "背景", "背景")
        if not row.visible:
            side = tr("Hidden", "已隐藏", "非表示")
        return f"{side} · {i + 1} · {row.asset.name}"

    parts = [
        SceneView(store, trial, scene, width - 8, change, report),
        ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
            ft.FilledTonalButton(tr("Add image", "添加图片", "画像を追加"), key="scene-add", icon=AppIcon.ADD,
                         disabled=working or len(scene.layers) >= MAX_LAYERS, on_click=lambda _e: shell.page.run_task(read, False)),
            ft.IconButton(icon=AppIcon.OPEN_FILE, tooltip=tr("Open scene…", "打开布景包…", "シーンを開く…"), disabled=working,
                          on_click=lambda _e: shell.page.run_task(read, True)),
            ft.IconButton(icon=AppIcon.SAVE, tooltip=tr("Save scene…", "保存布景包…", "シーンを保存…"), disabled=working or not layer,
                          on_click=save),
            icon(AppIcon.UNDO, tr("Undo", "撤销", "元に戻す"), trial.undo, off=not trial.history),
            icon(AppIcon.REDO, tr("Redo", "重做", "やり直す"), trial.undo, True, off=not trial.future)])]
    if working:
        parts.append(ft.ProgressBar())
    if error:
        parts.append(ft.Text(error, color=palette_for(shell.page).danger.fg))
    if layer:
        parts.extend([
            ft.Dropdown(key=f"scene-layer-{trial.index}", value=str(trial.index), width=width - 10, dense=True, menu_height=240,
                        options=[ft.DropdownOption(key=str(i), text=caption(i)) for i in trial.order],
                        on_select=lambda e: change(trial.select, int(e.control.value))),
            ft.Row(spacing=Space.XS, wrap=True, run_spacing=0, controls=[
                icon(AppIcon.UP, tr("Bring forward", "上移一层", "前面へ"), trial.move, 1, off=trial.neighbor(1) is None),
                icon(AppIcon.DOWN, tr("Send backward", "下移一层", "背面へ"), trial.move, -1, off=trial.neighbor(-1) is None),
                icon(AppIcon.COPY, tr("Duplicate", "复制图层", "複製"), trial.copy, off=len(scene.layers) >= MAX_LAYERS),
                icon(AppIcon.DELETE, tr("Delete layer", "删除图层", "削除"), trial.remove),
                note(shell, f"{layer.asset.size[0]} × {layer.asset.size[1]}")]),
            Transform(trial, layer, change, width),
            note(shell, tr("Drag in the preview to position the selected layer.", "拖动预览图移动选中图层。", "プレビューのドラッグで選択したレイヤーを移動。"))])
    parts.extend([
        note(shell, tr("Shared by both stages in this window. Save a scene ZIP to reuse the images.",
                       "播放器和编辑器在此窗口共用布景。保存布景包可连同图片一起带走。",
                       "このウィンドウの再生・編集で共有します。画像ごと ZIP に保存できます。")),
        ft.Row(wrap=True, run_spacing=0, spacing=Space.XS, alignment=ft.MainAxisAlignment.END, controls=[
            ft.Checkbox(label=tr("Enable", "启用", "有効"), width=82, value=visible, on_change=lambda e: toggle(bool(e.control.value))),
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog(), disabled=working),
            ft.FilledButton(tr("Apply", "应用", "適用"), key="scene-apply", on_click=apply, disabled=working)])])
    return scroll_form(shell, width, parts, height=750, gutter=8, spacing=Space.SM)


def show_scene(shell, store):
    if store.player is None:
        return
    shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(tr("Scene layers", "布景与叠图", "シーンレイヤー")),
                             content=component_content(SceneEditor, store, Draft(shell.scenery.layout))))


def scene_item(shell, state):
    store = shell.viewer if state is shell.viewer.state else shell.editor
    return ft.PopupMenuItem(key="scene-open", icon=AppIcon.LAYERS, disabled=store.player is None,
                           content=tr("Scene layers…", "布景与叠图…", "シーンレイヤー…"), on_click=lambda _e: show_scene(shell, store))
