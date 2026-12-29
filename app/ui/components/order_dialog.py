"""Reorder slots and key their depth with detached preview and local undo."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ...presentation.draw_order import Draft
from ..icons import AppIcon
from ..services.dialogs import component_content, prompt_time
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note, scroll_form, text_input
from .slot_dialog import Trial


class OrderTrial(Trial):
    def __init__(self, store):
        super().__init__(store, store.doc.state.name)
        self.draft = Draft(self.doc.session, self.animation, store.time)
        self.before = store.time
        self.closed = False

    def current(self, store):
        return (not self.closed and store.doc is self.doc and store.state.revision == self.revision
                and store.state.animation == self.animation)

    def discard(self, store):
        if self.current(store):
            self.closed = True
            self.restore(store)
            if store.time != self.before:
                store.locate(self.before)


@ft.component
def OrderEditor(trial):
    shell = use_shell()
    store, palette = shell.editor, palette_for(shell.page)
    d = trial.draft
    revision, update = ft.use_state(0)
    chosen, choose = ft.use_state(frozenset([trial.slot]))
    query, search = ft.use_state("")
    error, report = ft.use_state("")
    if not trial.current(store):
        return ft.Container()
    width = shell.state.layout.dialog_width(426)
    shown = list(reversed(d.current))
    selected = chosen.intersection(shown)
    matches = [name for name in shown if all(w in name.casefold() for w in query.casefold().split())]
    animation, here = bool(d.animation), d.here is not None

    def change(action, *args, history=False):
        if not trial.current(store):
            return
        try:
            if history:
                d.history(*args)
            else:
                d.edit(action, *args)
            trial.previewed = True
            trial.doc.preview_slot(d)
            if store.time != d.time:
                store.locate(d.time)
            report("")
            update(revision + 1)
        except REFUSED as exc:
            report(str(exc))

    def reorder(e):
        if e.old_index is None or e.new_index is None or e.old_index == e.new_index:
            return
        index = min(e.new_index, len(matches) - 1)
        moving = matches[e.old_index]
        choose(frozenset([moving]))
        change(d.move, [moving], shown.index(matches[index]))

    def jump(seconds):
        if trial.current(store):
            d.jump(seconds)
            store.locate(d.time)
            report("")
            update(revision + 1)

    async def relocate(operation):
        seconds = await prompt_time(shell.page, d.time, d.duration)
        if seconds is not None and trial.current(store):
            if operation == "go":
                jump(seconds)
            else:
                change(d.shift, seconds, operation == "copy")

    def lane(e):
        d.lane = int(e.control.value)
        search("")
        choose(frozenset())
        jump(d.time)

    def close(_e):
        trial.discard(store)
        shell.dismiss_dialog()

    def apply(_e):
        if not trial.current(store):
            return
        try:
            d.commit(trial.doc.session)
            trial.closed = True
            store.changed()
            shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))

    def item(icon, text, fn, disabled=False):
        return ft.PopupMenuItem(icon=icon, content=text, disabled=disabled, on_click=lambda _e: fn())

    def tool(icon, label, action, disabled=False, key=None):
        return ft.IconButton(icon=icon, tooltip=label, on_click=lambda _e: action(), disabled=disabled, key=key)

    ordered = [item(AppIcon.REPLAY, tr("Setup order", "恢复初始顺序", "初期順に戻す"),
                    lambda: change(d.key, d.base if animation else d.original))]
    parts = []
    if animation:
        ordered.extend([
            item(AppIcon.TIME, tr("Move key to…", "移动关键帧到…", "キーを移動…"),
                 lambda: shell.page.run_task(relocate, "move"), not here),
            item(AppIcon.COPY, tr("Copy key to…", "复制关键帧到…", "キーをコピー…"),
                 lambda: shell.page.run_task(relocate, "copy"), not here)])
        if d.version.startswith("4.3."):
            if d.lane >= 0:
                ordered.append(item(AppIcon.REMOVE, tr("Release folder and its keys", "解散此组并移除组内关键帧", "グループとキーを解除"),
                                    lambda: change(d.release_folder)))
            else:
                ordered.append(item(AppIcon.ADD_FOLDER, tr("Group selected slots", "将选中插槽编组", "選択したスロットをグループ化"),
                                    lambda: change(d.create_folder, selected), len(selected) < 2))
        if d.groups:
            choices = {-1: tr("Main order", "主绘制顺序", "メイン描画順")}
            for i, row in enumerate(d.groups):
                choices[i] = f"{i + 1}  ·  " + " / ".join(row["slots"][:3])
            parts.append(ft.Dropdown(label=tr("Layer group", "绘制分组", "描画グループ"), key=f"order-group:{d.lane}",
                                    value=str(d.lane), dense=True, menu_height=260, on_select=lane,
                                    options=[ft.DropdownOption(key=str(k), text=v) for k, v in choices.items()]))
        parts.append(ft.Row(spacing=0, controls=[
            ft.TextButton(f"{d.time:.4f} s", icon=AppIcon.TIME, key="order-time",
                          on_click=lambda _e: shell.page.run_task(relocate, "go")),
            ft.Row(expand=True, scroll=ft.ScrollMode.AUTO, spacing=Space.XS, controls=[
                ft.Chip(label=f"{k.get('time', 0.):g} s", selected=d.here is k, show_checkmark=False,
                        on_select=lambda _e, k=k: jump(k.get("time", 0.))) for k in d.keys]),
            tool(AppIcon.DELETE_KEY if here else AppIcon.ADD_KEY, tr("Delete key", "删帧", "キーを削除") if here else
                 tr("Add key", "打帧", "キーを追加"), lambda: change(d.remove) if here else change(d.key, d.current),
                 disabled=here and d.lane >= 0 and len(d.keys) == 1, key="order-key")]))
    parts.extend([
        ft.Row(spacing=0, controls=[
            text_input(shell, tr("Find slots", "搜索插槽", "スロットを検索"), query, expand=True, on_change=search),
            tool(AppIcon.UP, tr("Bring to front", "置于最前", "最前面へ"), lambda: change(d.move, selected, 0), not selected, "order-front"),
            tool(AppIcon.DOWN, tr("Send to back", "置于最后", "最背面へ"), lambda: change(d.move, selected, len(shown)),
                 not selected, "order-back"),
            ft.PopupMenuButton(icon=AppIcon.MORE, items=ordered)]),
        note(shell, tr("Drag a row from front to back. Check several slots to move them together.",
                       "拖动单行调整前后顺序。勾选多行后可一起置前或置后。",
                       "ドラッグして前後を変更します。複数選択でまとめて移動できます。"))])

    positions = {name: i + 1 for i, name in enumerate(shown)}

    def slot(name):
        active = name in selected
        return ft.Container(key=f"order:{name}", height=40, border_radius=Radius.CONTROL,
                            bgcolor=palette.primary_container if active else None,
                            on_click=lambda _e: choose(frozenset([name])),
                            content=ft.Row(spacing=Space.XS, controls=[
                                ft.Checkbox(value=active, on_change=lambda _e: choose(selected ^ {name})),
                                note(shell, str(positions[name])),
                                ft.Text(name, expand=True, style=text_style(TYPE.body), max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS, tooltip=name), ft.Container(width=40)]))

    if matches:
        parts.append(ft.ReorderableListView(key="order-list", controls=[slot(name) for name in matches], spacing=1,
                                            height=min(286, max(150, shell.state.layout.form_height(550) - 268)),
                                            on_reorder=reorder))
    else:
        parts.append(note(shell, tr("No matching slots.", "没有匹配的插槽。", "一致するスロットはありません。")))
    if selected:
        parts.append(ft.Row(controls=[ft.Text(tr(f"{len(selected)} selected", f"已选 {len(selected)} 项",
                                                f"{len(selected)} 件選択中"), style=text_style(TYPE.meta), expand=True),
                                      ft.TextButton(tr("Clear", "取消选择", "選択解除"),
                                                    on_click=lambda _e: choose(frozenset()))]))
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg, selectable=True))
    parts.append(ft.Row(spacing=0, wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
        tool(AppIcon.UNDO, tr("Undo", "撤销", "取り消す"), lambda: change(None, False, history=True),
             not d.undo, "order-undo"),
        tool(AppIcon.REDO, tr("Redo", "重做", "やり直す"), lambda: change(None, True, history=True),
             not d.redo, "order-redo"),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), key="order-cancel", on_click=close),
        ft.FilledButton(tr("Apply", "应用", "適用"), key="order-apply", disabled=not d.dirty, on_click=apply)]))
    return scroll_form(shell, width, parts, height=562, gutter=6)


def show_order(shell):
    store = shell.editor
    if not store.doc or store.state.busy:
        return
    store.pause()
    trial = OrderTrial(store)
    name = tr("Draw order", "绘制顺序", "描画順")
    scope = trial.animation or tr("Setup", "初始姿态", "初期ポーズ")
    shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(f"{name}  ·  {scope}", max_lines=2),
                           on_dismiss=lambda _e: trial.discard(store), content=component_content(OrderEditor, trial)))
