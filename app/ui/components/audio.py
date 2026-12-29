"""Listen to the selected motion, or try a local file before attaching or exporting it."""
from __future__ import annotations

from pathlib import Path

import flet as ft

from ... import edition
from ...i18n import tr
from ...studio.soundtrack import DEMUX
from ..icons import AppIcon, StateIcon
from ..services import pickers
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for
from ..tokens import Space
from .form import note


def title():
    return tr("Audio preview", "配音试听", "音声プレビュー")


def audio_button(shell, store, *, disabled):
    if edition.remote():
        return []
    return [ft.IconButton(StateIcon.SOUND.pick(shell.audio.state.enabled), key="audio-preview", tooltip=title(),
                          icon_color=palette_for(shell.page).primary if shell.audio.state.enabled else None,
                          disabled=disabled, on_click=lambda _e: show_audio(shell, store))]


@ft.component
def AudioPanel(store, generation):
    shell = use_shell()
    preview = shell.audio
    state, _ = ft.use_state(preview.state)
    stage, _ = ft.use_state(store.state)
    if store._generation != generation or store.player is None:
        return ft.TextButton(tr("Close", "关闭", "閉じる"), on_click=lambda _e: shell.dismiss_dialog())
    editor = store is shell.editor
    action = stage.animation if editor else stage.actions[stage.action].motion if stage.action is not None else None
    path = preview.source(store, action) if action else ""

    async def choose(_e):
        files = await pickers.pick_files(tr("Choose audio", "选择音轨", "音声を選択"), list(DEMUX), multiple=False)
        if files and action and store._generation == generation:
            preview.override(store, action, files[0])

    async def change(event):
        await preview.enable(bool(event.control.value))

    def adjust(label, key, low, high, unit):
        return ft.Row(spacing=Space.XS, controls=[
            ft.Text(label), ft.Slider(expand=True, min=low, max=high, divisions=100, value=getattr(state, key),
                                       on_change_end=lambda e: setattr(state, key, round(e.control.value))),
            ft.Text(f"{getattr(state, key)}{unit}", width=64, text_align=ft.TextAlign.RIGHT)])

    return ft.Column(tight=True, width=shell.state.layout.dialog_width(380), spacing=Space.SM, controls=[
        ft.Switch(key="monitor-toggle", label=tr("Follow playback", "跟随舞台播放", "再生に同期"), value=state.enabled, on_change=change),
        ft.Text(Path(path).name if path else tr("No voice on this motion", "本动作没有配音", "このモーションには音声がありません"),
                tooltip=path, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
        ft.Row(wrap=True, controls=[
            ft.OutlinedButton(tr("Try a file…", "临时使用音频…", "別の音声を試す…"), icon=AppIcon.VOICE,
                              disabled=not action, on_click=choose),
            ft.TextButton(tr("Reset", "恢复原配音", "元に戻す"), disabled=not preview.external(store, action),
                          on_click=lambda _e: preview.override(store, action, ""))]),
        adjust(tr("Volume", "试听音量", "音量"), "gain", 0, 100, "%"),
        adjust(tr("Advance", "声音提前", "先行"), "advance", -500, 500, " ms"),
        note(shell, tr("Applies to this window. A temporary file can also be used on export. It is not saved to the model.",
                       "试听设置只在本窗口生效。临时音频可用于导出，不会写入模型。",
                       "試聴設定はこのウィンドウ内のみ有効です。仮の音声は書き出しに使えますがモデルには保存されません。")),
        ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
            ft.FilledButton(tr("Done", "完成", "完了"), on_click=lambda _e: shell.dismiss_dialog())])])


def show_audio(shell, store):
    if store.player is not None and not edition.remote():
        shell.page.show_dialog(ft.AlertDialog(modal=True, scrollable=True, title=ft.Text(title()),
                                              content=component_content(AudioPanel, store, store._generation)))
