"""Select actions without disturbing the timeline, then share the regular export form."""
from __future__ import annotations

import flet as ft

from ...core import animation_render
from ...core.animation_batch import Clip
from ...core.models import LIVE2D
from ...i18n import tr
from ..icons import AppIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..tokens import Size, Space
from .export_dialog import ExportForm
from .form import note


@ft.component
def BatchPicker(player, clips, initial, speed, manual_count, render, save):
    shell = use_shell()
    query, set_query = ft.use_state("")
    chosen, set_chosen = ft.use_state(initial)
    ready, set_ready = ft.use_state(False)
    selected = frozenset(chosen)
    by_key = {item.key: item for item in clips}
    if ready and selected:
        ordered = tuple(by_key[key] for key in chosen)

        async def begin(options, keep_view):
            await save(ordered, options, keep_view)

        return ExportForm(player, 0.0, ordered[0].duration, speed, begin, manual_count=manual_count,
                          on_preview=render, clips=ordered, back=lambda: set_ready(False))

    def toggle(key):
        set_chosen(tuple(k for k in chosen if k != key) if key in selected else (*chosen, key))

    def matches(item):
        text = (item.key + " " + item.label).casefold()
        return all(word in text for word in query.casefold().split())

    matches_now = [item for item in clips if matches(item)]
    lines = [ft.Checkbox(key="clip:" + c.key, label=f"{c.label}  ·  {c.duration:.3f} s", tooltip=c.key, value=c.key in selected,
                         on_change=lambda _e, key=c.key: toggle(key)) for c in matches_now]
    height = min(Size.SMALL_DIALOG, max(118, shell.state.layout.height - 420))
    return ft.Column(width=Size.DIALOG_MAX_WIDTH, tight=True, spacing=Space.SM, controls=[
        ft.TextField(label=tr("Find motions", "筛选动作", "モーションを検索"), dense=True, value=query, prefix_icon=AppIcon.SEARCH,
                     on_change=lambda e: set_query(e.control.value or "")),
        ft.Row(wrap=True, spacing=Space.XS, controls=[
            ft.TextButton(tr("Select matching", "选中筛选结果", "一致する項目を選択"), disabled=not lines,
                          on_click=lambda _e: set_chosen(tuple(dict.fromkeys((*chosen, *(c.key for c in matches_now)))))),
            ft.TextButton(tr("Clear", "清空", "クリア"), on_click=lambda _e: set_chosen(())),
            note(shell, f"{len(chosen)} / {len(clips)}")]),
        ft.Container(height=height, content=ft.ListView(controls=lines, spacing=Space.XXS) if lines else
                     note(shell, tr("No matching motions", "没有匹配的动作", "一致するモーションがありません"))),
        note(shell, tr("Full motions in selection order. A new folder contains all results and animations.json.",
                       "按勾选顺序导出完整动作，全部结果和 animations.json 放在一个新文件夹。",
                       "選択順にモーション全体を書き出し、結果と animations.json を新規フォルダーに保存します。")),
        ft.Row(alignment=ft.MainAxisAlignment.END, wrap=True, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog()),
            ft.FilledButton(tr("Settings", "导出设置", "書き出し設定"), disabled=not selected, on_click=lambda _e: set_ready(True))])])


def show_batch(shell, *, editor: bool, sequence=False) -> None:
    if sequence:
        shell.arrange("sequence")
        return
    store = shell.editor if editor else shell.viewer
    state, player = store.state, store.player
    if player is None or (state.busy if editor else state.exporting is not None):
        return
    if editor:
        store.pause()
        doc, revision = store.doc, state.revision
        clips = tuple(Clip(key, label, doc.duration(key), sound=shell.audio.source(store, key))
                      for key, label in doc.animations().items() if key and doc.duration(key) > 0)
        initial = (state.animation,) if state.animation else ()
        manual = len(doc.active_values()) if state.kind == LIVE2D else 0
    else:
        clips = tuple(Clip(a.key, state.titles[a.index].text, a.duration, a.motion, shell.audio.source(store, a.motion))
                      for a in state.actions if a.duration)
        indexes = state.playlist or ((state.action,) if state.action is not None else ())
        initial = tuple(state.actions[i].key for i in indexes if state.actions[i].duration)
        manual = state.held
    if not clips:
        shell.notify("warning", tr("No motions with a duration", "没有可按时长导出的动作", "長さのあるモーションがありません"))
        return

    def changed():
        return (store.doc is not doc or revision != state.revision) if editor else store.player is not player

    async def preview(clip, options, keep_view, *, on_frame=None):
        if changed():
            raise InterruptedError
        if editor:
            return await doc.export_animation(None, options, keep_view=keep_view, progress=lambda _: None,
                                              cancelled=changed, on_frame=on_frame, motion_name=clip.key)
        return await animation_render.export(player, None, options, keep_view=keep_view, cancelled=changed,
                                             on_frame=on_frame, motion=clip.motion)

    async def save(selected, options, keep_view):
        async def write(target):
            if changed():
                raise InterruptedError
            export = store.export_animation if editor else store.export
            return await export(target, options, keep_view=keep_view, clips=selected)

        await shell.write_animation(animation_render.safe_name(state.name), options, write, batch=True)

    content = component_content(BatchPicker, player, clips, initial, state.speed, manual, preview, save)
    title = tr("Batch export", "批量导出动作", "一括書き出し")
    shell.page.show_dialog(ft.AlertDialog(modal=True, scrollable=True, title=ft.Text(title), content=content))
