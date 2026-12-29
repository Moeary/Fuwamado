"""Non-destructive camera preview and key editing on the current motion."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

import flet as ft

from ...i18n import tr
from ...presentation.viewport import Viewport
from ...studio.camera import EPSILON, Key, Track
from ..icons import AppIcon
from ..services import pictures
from ..services.dialogs import component_content
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Space
from .form import hint, note, scroll_form
from .stage import backdrop
from .stage_panel import stage_dialog


@dataclass(frozen=True)
class Draft:
    shot: Track
    time: float
    view: Viewport
    ease: str | tuple
    fields: tuple[tuple[str, str], ...] = ()

    @classmethod
    def at(cls, shot, time, view=None):
        key = shot.key(time)
        return cls(shot, key.time if key else time, view or Viewport(*shot.at(time)), key.ease if key else "smooth")

    def label(self, field):
        values = {"time": self.time, "zoom": 100 * self.view.zoom, "x": self.view.x, "y": self.view.y}
        return dict(self.fields).get(field, f"{values[field]:.6f}".rstrip("0").rstrip("."))

    def key(self, duration):
        values = {field: float(text) for field, text in self.fields}
        key = Key(values.get("time", self.time), values["zoom"] / 100 if "zoom" in values else self.view.zoom,
                  values.get("x", self.view.x), values.get("y", self.view.y), self.ease)
        key.validate(duration)
        return key

    def record(self, duration):
        key = self.key(duration)
        return self.at(self.shot.change(self.time, key).checked(duration), key.time)


class Trial:
    def __init__(self, store):
        self.store, self.doc = store, store.doc
        self.time, self.view = store.time, store.view
        self.animation, self.revision = store.state.animation, store.state.revision
        self.closed = False

    def valid(self):
        state = self.store.state
        return (not self.closed and self.doc is self.store.doc and state.animation == self.animation
                and state.revision == self.revision and not state.busy)

    def preview(self, seconds, view):
        if self.valid():
            self.doc.show(self.animation, seconds, playing=False)
            self.store._show(view)

    def close(self):
        if self.valid():
            self.preview(self.time, self.view)
        self.closed = True


@ft.component
def Viewfinder(trial, width, draft, display):
    """In a small window the modal covers the stage. Reuse its frame and pan in the thumbnail."""
    store = trial.store
    data, set_data = ft.use_state(None)
    stamp = ft.use_ref()
    stamp.current = draft
    player = store.player
    aspect = (player.width or 1) / (player.height or 1)
    width = min(width, 116 * aspect)
    height = width / aspect

    async def refresh():
        try:
            await asyncio.sleep(.04)
            if trial.valid() and stamp.current is draft:
                await player.flush()
                image = await player.capture()
                value = await asyncio.to_thread(pictures.export_preview, image, 640)
                if trial.valid() and stamp.current is draft:
                    set_data(value)
        except (OSError, TimeoutError, RuntimeError, ValueError):
            return

    ft.use_effect(refresh, [draft, player])

    def position(view):
        fields = tuple(item for item in draft.fields if item[0] == "time")
        display(replace(draft, view=view, fields=fields), modified=True)

    def pan(e):
        if e.local_delta:
            position(store.view.moved(2 * e.local_delta.x / width, -2 * e.local_delta.y / height))

    def zoom(factor, icon):
        return ft.IconButton(icon, on_click=lambda _e: position(store.view.zoomed(factor)))

    picture = ft.Image(src=data, fit=ft.BoxFit.CONTAIN, gapless_playback=True) if data else ft.ProgressRing(width=20, height=20)
    return ft.Column(spacing=Space.XS, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
        ft.GestureDetector(key="camera-pan", drag_interval=16, on_pan_update=pan,
                           content=ft.Container(width=width, height=height, alignment=ft.Alignment.CENTER,
                                                **backdrop(store.shell, store.state.backdrop), content=picture)),
        ft.Row(alignment=ft.MainAxisAlignment.CENTER, spacing=Space.XS, controls=[
            zoom(1 / 1.2, AppIcon.ZOOM_OUT), note(store.shell, tr("Drag to pan", "拖动预览平移", "ドラッグで移動")),
            zoom(1.2, AppIcon.ZOOM_IN)])])


@ft.component
def CameraEditor(trial):
    store = trial.store
    shell, duration = store.shell, store.duration
    draft, set_draft = ft.use_state(lambda: Draft.at(store.camera.track(), trial.time, trial.view))
    error, report = ft.use_state("")
    dirty, set_dirty = ft.use_state(False)
    shot, now = draft.shot, draft.time
    current = shot.key(now)
    width = shell.state.layout.dialog_width(380)
    options = {"smooth": tr("Ease in and out", "缓入缓出", "イーズイン・アウト"),
               "linear": tr("Linear", "线性", "リニア"), "hold": tr("Hold until cut", "保持到下一镜", "次のキーまで保持"),
               "in": tr("Ease in", "缓入", "イーズイン"), "out": tr("Ease out", "缓出", "イーズアウト")}
    if isinstance(draft.ease, tuple):
        options["custom"] = tr("Trimmed curve", "保留截取的曲线", "切り出した曲線")

    def display(value, *, modified=False):
        set_draft(value)
        set_dirty(modified)
        try:
            key = value.key(duration)
            trial.preview(key.time, Viewport(*key.view))
            report("")
        except REFUSED:
            report(tr("Check time, zoom (10–2000%) and offsets (±20).", "请检查时间、缩放（10–2000%）和偏移（±20）。",
                      "時刻、倍率（10–2000%）と移動量（±20）をご確認ください。"))

    def record(_e=None, *, done=False):
        try:
            result = draft.record(duration) if dirty or not done else draft
        except REFUSED as exc:
            report(str(exc))
            return
        if not done:
            display(result)
            return
        if trial.valid():
            trial.close()
            if store.camera.apply(result.shot) and result.time != store.time:
                store.seek(result.time)
        shell.dismiss_dialog()

    def jump(seconds):
        if dirty:
            try:
                active = draft.record(duration).shot
            except REFUSED as exc:
                report(str(exc))
                return
        else:
            active = shot
        display(Draft.at(active, seconds, trial.view if not active.keys else None))

    def discard(_e):
        active = shot.change(now, None)
        display(Draft.at(active, now, trial.view if not active.keys else None))

    def field(name, title):
        def update(e):
            fields = {**dict(draft.fields), name: e.control.value}
            display(replace(draft, fields=tuple(fields.items())), modified=True)
        return ft.TextField(key=f"camera-{name}-{now}", expand=True, dense=True, label=title,
                            value=draft.label(name), on_change=update, on_submit=record)

    def cancel(_e):
        trial.close()
        shell.dismiss_dialog()

    prev = next((k for k in reversed(shot.keys) if k.time < now - EPSILON), None)
    after = next((k for k in shot.keys if k.time > now + EPSILON), None)
    ease_label = draft.ease if isinstance(draft.ease, str) else "custom"
    controls = [
        *([Viewfinder(trial, width, draft, display)] if shell.state.layout.compact else []),
        ft.Row(spacing=Space.XS, controls=[
            ft.IconButton(AppIcon.PREVIOUS, disabled=not prev, on_click=lambda _e: jump(prev.time),
                          tooltip=tr("Previous camera key", "上一个镜头关键帧", "前のカメラキー")),
            ft.Dropdown(key=f"camera-list-{now}", expand=True, dense=True, disabled=not shot.keys,
                        hint_text=tr(f"{len(shot.keys)} camera keys", f"{len(shot.keys)} 个镜头关键帧", f"カメラキー {len(shot.keys)} 個"),
                        value=str(current.time) if current else None, menu_height=250,
                        options=[ft.DropdownOption(key=str(k.time), text=f"{k.time:.3f} s  ·  {store.view.zoom if k is current else k.zoom:.0%}")
                                 for k in shot.keys],
                        on_select=lambda e: jump(float(e.control.value))),
            ft.IconButton(AppIcon.NEXT, disabled=not after, on_click=lambda _e: jump(after.time),
                          tooltip=tr("Next camera key", "下一个镜头关键帧", "次のカメラキー"))]),
        ft.Slider(key="camera-scrub", min=0., max=duration, value=now, on_change=lambda e: jump(e.control.value)),
        ft.Row(controls=[field("time", tr("Time (s)", "时间（秒）", "時間（秒）")), field("zoom", tr("Zoom (%)", "缩放（%）", "倍率（%）"))]),
        ft.Row(controls=[field("x", "X"), field("y", "Y")]),
        ft.Dropdown(label=tr("Move to next key", "到下一镜的过渡", "次のキーへの補間"), dense=True, value=ease_label, width=width,
                    options=[ft.DropdownOption(key=k, text=v) for k, v in options.items()],
                    on_select=lambda e: display(replace(draft, ease=e.control.value if e.control.value != "custom" else draft.ease), modified=True)),
        ft.Row(spacing=Space.XS, wrap=True, controls=[
            ft.FilledTonalButton(tr("Update key", "更新关键帧", "キーを更新") if current else tr("Add key", "添加关键帧", "キーを追加"),
                                 key="camera-add", icon=AppIcon.ADD_KEY, on_click=record),
            ft.IconButton(AppIcon.DELETE_KEY, disabled=not current, tooltip=tr("Remove key", "删除关键帧", "キーを削除"), on_click=discard),
            ft.IconButton(AppIcon.FIT, tooltip=tr("Center at 100%", "居中复位至 100%", "中央に戻す"),
                          on_click=lambda _e: display(replace(draft, view=Viewport(), fields=()), modified=True))]),
        ft.Checkbox(value=shot.enabled, label=tr("Play this camera track", "启用此动作的镜头", "このカメラを有効にする"),
                    on_change=lambda e: set_draft(replace(draft, shot=replace(shot, enabled=e.control.value)))),
        note(shell, hint(tr("Pan or zoom on stage, then capture a key", "在舞台平移或缩放后，直接记录镜头", "画面を動かしてキーを記録"), "camera_key")),
        note(shell, tr("X points right, Y up. One unit is half the frame. Camera keys stay in the project and rendered output.",
                       "X 向右，Y 向上。1 表示半幅画面。镜头随工程保存，可应用到渲染导出。",
                       "X は右、Y は上。1 は画面の半分です。キーはプロジェクトとレンダリング結果に反映されます。")),
        *([ft.Text(error, color=palette_for(shell.page).danger.fg)] if error else []),
        ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=cancel),
            ft.FilledButton(tr("Apply", "应用", "適用"), key="camera-apply", disabled=bool(error),
                            on_click=lambda _e: record(done=True))])]
    return scroll_form(shell, width, controls, height=520)


def show_camera(shell):
    store = shell.editor
    if not store.doc or not store.state.animation or store.state.busy or store.duration <= 0.:
        return
    store.pause()
    trial = Trial(store)
    shell.page.show_dialog(stage_dialog(shell, modal=True, title=ft.Text(tr("Camera track", "镜头轨道", "カメラトラック")),
                           content=component_content(CameraEditor, trial), on_dismiss=lambda _e: trial.close()))
