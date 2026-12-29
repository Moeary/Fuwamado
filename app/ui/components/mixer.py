"""Audition ordered Spine tracks on the actual viewer or editor and keep their shared clock."""
from __future__ import annotations

from dataclasses import replace

import flet as ft

from ...core.spine_mix import Overlay
from ...i18n import tr
from ..icons import AppIcon, StateIcon
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note, number_input
from .stage_panel import stage_dialog, stage_form


class Audition:
    def __init__(self, shell, editor):
        self.store = shell.editor if editor else shell.viewer
        self.editor = editor
        self.owner = self.store.doc if editor else self.store
        self.before = self.owner.state.mixer
        self.player = self.store.player
        state = self.store.state
        self.playing = state.playing if editor else not self.player.paused
        self.time = self.store.time if editor else self.store.playhead
        self.duration = self.store.duration if editor else self.player.duration
        self.base = state.animation if editor else state.actions[state.action].motion
        self.names = tuple(n for n in self.owner.animations() if n) if editor else tuple(a.motion for a in state.actions)
        self.reverse = not (self.owner.session.project.version if editor else state.version).startswith("3.")
        self.closed = False
        if not editor:
            self.mode = state.play_mode
            self.store.set_play_mode("repeat")
        else:
            self.was_paused = self.owner.preview_paused
            self.selected = state.key
        self.pause()

    def valid(self):
        if self.closed:
            return False
        if self.editor:
            return self.store.doc is self.owner and self.store.state.animation == self.base
        return self.store.player is self.player

    def pause(self):
        if self.editor:
            self.store.pause()
        else:
            self.player.pause()
            self.store.state.paused = True

    def seek(self, seconds):
        if self.valid():
            (self.store.seek if self.editor else self.store.locate)(seconds)

    def finish(self, accept=False):
        if not self.valid():
            return
        if not accept:
            self.pause()
            self.owner.set_mixer(self.before)
            self.seek(self.time)
            if self.editor:
                self.store.state.key = self.selected
                self.store.show_track()
        if not self.editor:
            self.store.set_play_mode(self.mode)
        else:
            self.owner.preview_paused = self.was_paused
        if self.playing and not (self.store.state.playing if self.editor else not self.player.paused):
            self.store.toggle_play()
        self.closed = True


@ft.component
def Mixer(edit):
    shell = use_shell()
    if not edit.valid():
        return ft.Container()
    palette = palette_for(shell.page)
    store = edit.store
    ft.use_state(store.state)
    width = shell.state.layout.dialog_width(414)
    chosen, select = ft.use_state(0)
    time, set_time = ft.use_state(edit.time)
    rows, set_rows = ft.use_state(edit.before)
    index = min(chosen, len(rows) - 1)
    playing = store.state.playing if edit.editor else not store.state.paused

    def update(layers, at):
        if edit.valid():
            edit.owner.set_mixer(tuple(layers))
            set_rows(edit.owner.state.mixer)
            select(max(0, min(len(layers) - 1, at)))

    def change(i, **kwargs):
        current = edit.owner.state.mixer
        if i < len(current):
            update((*current[:i], replace(current[i], **kwargs), *current[i + 1:]), i)

    def move(i, step):
        updated = list(rows)
        updated.insert(i + step, updated.pop(i))
        update(updated, i + step)

    def add(_e):
        other = next((name for name in edit.names if name != edit.base and name not in {v.name for v in rows}), edit.names[0])
        update((*rows, Overlay(other)), len(rows))

    def seek(event):
        set_time(event.control.value)
        edit.seek(event.control.value)

    def end(accept):
        edit.finish(accept)
        shell.dismiss_dialog()

    def bake(_e):
        from .bake_dialog import show_bake
        if edit.valid():
            edit.playing = False
            end(True)
            show_bake(shell)

    def item(i, row):
        label = f"{i + 1} · {row.name}  {row.alpha:.0%}"
        return ft.Container(key=f"mix:{i}", bgcolor=palette.primary_container if i == index else palette.lowest,
                            border_radius=Radius.CONTROL, content=ft.Row(spacing=0, controls=[
            ft.IconButton(StateIcon.VISIBLE.pick(not row.muted), on_click=lambda _e: change(i, muted=not row.muted),
                          tooltip=tr("Mute or enable", "暂时停用 / 启用", "無効 / 有効")),
            ft.Container(expand=True, on_click=lambda _e: select(i), tooltip=row.name,
                         content=ft.Text(label, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                                         style=text_style(TYPE.label, color=palette.on_surface_variant if row.muted else palette.on_surface))),
            ft.IconButton(AppIcon.UP, tooltip=tr("Earlier", "向前移", "前へ"), disabled=i == 0, on_click=lambda _e: move(i, -1)),
            ft.IconButton(AppIcon.DOWN, tooltip=tr("Later", "向后移", "後ろへ"), disabled=i == len(rows) - 1, on_click=lambda _e: move(i, 1)),
            ft.IconButton(AppIcon.REMOVE, tooltip=tr("Remove", "移除", "外す"), on_click=lambda _e: update(rows[:i] + rows[i + 1:], i))]))

    controls = [ft.Row(spacing=Space.XS, controls=[
        ft.Text(f"0 · {edit.base}", expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=edit.base),
        ft.TextButton(tr("Add track", "添加轨道", "トラック追加"), icon=AppIcon.ADD, disabled=len(rows) >= 31, on_click=add)])]
    if edit.duration:
        controls.append(ft.Row(spacing=Space.XS, controls=[
            ft.IconButton(StateIcon.PLAY_PAUSE.pick(playing), on_click=lambda _e: store.toggle_play(),
                          tooltip=tr("Play or pause", "播放 / 暂停", "再生 / 一時停止")),
            ft.Slider(expand=True, min=0, max=edit.duration, value=min(edit.duration, time), on_change=seek, label="{value} s"),
            note(shell, f"{edit.duration:.2f} s")]))
    if rows:
        current = rows[index]
        controls.extend([
            ft.Container(height=min(152, 46 * len(rows)), width=width, content=ft.ListView(
                spacing=Space.XS, controls=[item(i, row) for i, row in enumerate(rows)])),
            ft.Dropdown(key=f"mix-name:{index}:{current.name}", dense=True, editable=True, enable_filter=True, menu_height=270,
                        width=width, value=current.name, label=tr(f"Track {index + 1}", f"轨道 {index + 1}", f"トラック {index + 1}"),
                        options=[ft.DropdownOption(key=n, text=n) for n in edit.names],
                        on_select=lambda e: change(index, name=e.control.value) if e.control.value in edit.names else None),
            ft.Row(spacing=Space.SM, controls=[
                note(shell, tr("Weight", "权重", "ウェイト")),
                ft.Slider(expand=True, min=0.0, max=1.0, value=current.alpha, divisions=100,
                          on_change=lambda e: change(index, alpha=e.control.value)),
                note(shell, f"{current.alpha:.0%}")]),
            ft.Row(spacing=Space.SM, wrap=True, controls=[
                number_input(shell, tr("Speed ×", "倍速", "速度"), current.speed, lambda n: change(index, speed=n), width=96),
                number_input(shell, tr("Offset (s)", "相位 (秒)", "位相 (秒)"), current.offset, lambda n: change(index, offset=n), width=112)]),
            ft.Row(wrap=True, spacing=Space.XS, controls=[
                ft.Checkbox(label=tr("Loop", "循环", "ループ"), value=current.loop, on_change=lambda e: change(index, loop=bool(e.control.value))),
                ft.Checkbox(label=tr("Additive", "叠加", "加算"), value=current.additive, on_change=lambda e: change(index, additive=bool(e.control.value))),
                ft.Checkbox(label=tr("Reverse", "倒放", "逆再生"), value=current.reverse, disabled=not edit.reverse,
                            on_change=lambda e: change(index, reverse=bool(e.control.value)))])])
    controls.extend([
        note(shell, tr("Later tracks play on top. Speed 0 holds a pose. Mixes are included in images, video and editor projects.",
                       "后面的轨道叠在上方。倍速 0 可定格。混合会保留在图像、视频和编辑工程中。",
                       "後のトラックが上になります。速度 0 で静止。合成は画像・動画と編集プロジェクトに反映されます。")),
        ft.Row(wrap=True, alignment=ft.MainAxisAlignment.END, spacing=Space.XS, controls=[
            *([ft.TextButton(tr("Bake…", "烘焙…", "ベイク…"), key="mixer-bake", disabled=not any(not r.muted for r in rows),
                             on_click=bake)] if edit.editor else []),
            ft.TextButton(tr("Clear", "清空", "クリア"), on_click=lambda _e: update((), 0), disabled=not rows),
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: end(False)),
            ft.FilledButton(tr("Apply", "应用", "適用"), on_click=lambda _e: end(True))])])
    return stage_form(shell, store.player, width, controls)


def show_mixer(shell, *, editor):
    store = shell.editor if editor else shell.viewer
    if store.player is None or (store.state.busy or not store.state.animation if editor else store.state.action is None):
        return
    trial = Audition(shell, editor)
    shell.page.show_dialog(stage_dialog(shell,
        title=ft.Text(tr("Spine motion mixer", "Spine 动作混合", "Spine モーション合成")), modal=True,
        content=component_content(Mixer, trial), on_dismiss=lambda _e: trial.finish()))
