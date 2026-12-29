"""Bind hit regions to one-shot motion choices while inspecting a frozen stage frame."""
from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from ...core import reactions
from ...core.animation_render import SourceFileError, safe_name
from ...i18n import tr
from ...presentation.clicks import Draft
from ...presentation.viewport import Stage
from ..icons import AppIcon
from ..services import pickers, pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for
from ..tokens import Radius, Space
from .form import note, number_input, scroll_form, text_input


class Trial:
    def __init__(self, store):
        self.store = store
        self.player = store.player
        self.closed = False
        self.request = 0
        self.draft = Draft(store.reactions.profile, store.state.actions, store.hit_options, store.last_hit)
        self.resume = not self.player.paused
        if self.resume:
            self.player.pause()
            store.state.paused = True

    def stale(self):
        return self.closed or self.store.player is not self.player

    def close(self, _event=None):
        if not self.stale() and self.resume:
            self.player.play()
            self.store.state.paused = False
        self.closed = True


def _name(target):
    key, value = target
    fields = {"areas": tr("Area", "点击区域", "当たり判定"), "boxes": tr("Box", "碰撞框", "境界"),
              "slots": tr("Slot", "插槽", "スロット"), "bones": tr("Bone", "骨骼", "ボーン"),
              "drawables": "ArtMesh", "parts": tr("Part", "部件", "パーツ")}
    return tr("Whole model", "整个模型", "モデル全体") if key == "any" else f"{fields[key]}  ·  {value}"


@ft.component
def ClickEditor(trial):
    store, shell = trial.store, use_shell()
    width = shell.state.layout.dialog_width(460)
    palette = palette_for(shell.page)
    d = trial.draft
    version, refresh = ft.use_state(0)
    still, show = ft.use_state(None)
    error, report = ft.use_state("")
    query, search = ft.use_state("")
    enabled, enable = ft.use_state("react_to_clicks" in store.state.effects)

    async def capture():
        try:
            image = (await trial.player.flush()).image()
            size = image.size
            png = await asyncio.to_thread(pictures.export_preview, image, 832)
            if not trial.stale():
                show((png, size))
        except REFUSED as exc:
            if not trial.stale():
                report(str(exc))

    ft.use_effect(capture, [])
    if trial.stale():
        return ft.Container()
    rule = d.current
    options = d.choices

    def redraw(*, clear=False):
        trial.request += 1
        report("")
        if clear:
            search("")
        refresh(version + 1)

    def edit(action, *args, **fields):
        action(*args, **fields)
        redraw(clear=action in (d.add, d.remove, d.open))

    def select(index):
        d.index = int(index)
        redraw(clear=True)

    w, h = width - 10, 158

    async def pick(event):
        if not still or trial.stale():
            return
        trial.request += 1
        request = trial.request
        picture = Stage(w, h, still[1])
        x, y = picture.point(event.local_position.x, event.local_position.y)
        if not (-1 <= x < 1 and -1 < y <= 1):
            return
        try:
            found = await trial.player.hit_test((x + 1) * still[1][0] / 2, (1 - y) * still[1][1] / 2)
            if trial.stale() or request != trial.request:
                return
            hits = reactions.targets(found)
            if hits:
                d.pick(hits)
                redraw()
            else:
                report(tr("No target here.", "这里没有可命中的对象。", "対象がありません。"))
        except REFUSED as exc:
            if not trial.stale():
                report(str(exc))

    def close(_event=None):
        trial.close()
        shell.dismiss_dialog()

    def checked():
        for i, row in enumerate(d.rules):
            if row.mode != "ignore" and not row.actions:
                raise ValueError(f"#{i + 1}   " + tr("Choose a motion.", "请至少选择一个动作。", "動作を選択してください。"))
            if any(r.target == row.target for r in d.rules[:i]):
                raise ValueError(f"#{i + 1}   " + tr("This target has a rule.", "此目标已有规则。", "対象が重複しています。"))
            if not 0 <= row.cooldown <= 60:
                raise ValueError(tr("Use a cooldown of 0–60 seconds.", "冷却时间须在 0 到 60 秒之间。", "待機時間は 0〜60 秒です。"))
        return d.build()

    def apply(_e):
        try:
            if not trial.stale():
                store.configure_clicks(checked(), enabled)
                close()
        except REFUSED as exc:
            report(str(exc))

    async def load(_e):
        paths = await pickers.pick_files(tr("Import click rules", "导入点击规则", "クリック設定を読み込む"), ["json"], multiple=False)
        try:
            if paths:
                profile = await asyncio.to_thread(reactions.Profile.load, Path(paths[0]))
                if not trial.stale():
                    edit(d.open, profile)
        except (*REFUSED, RecursionError) as exc:
            report(str(exc))

    async def save(_e):
        try:
            profile = checked()
            title = tr("Save click rules", "保存点击规则", "クリック設定を書き出す")
            target = await shell._export_file(title, safe_name(store.state.name) + ".clicks", ".json")
            if target and not trial.stale():
                await asyncio.to_thread(profile.save, target)
                await shell.saved(title, target)
        except SourceFileError:
            report(tr("Choose another file name.", "请选择其他文件名，避免覆盖素材。", "別のファイル名を選んでください。"))
        except REFUSED as exc:
            report(str(exc))

    def icon(art, label, fn, disabled=False, key=None):
        return ft.IconButton(icon=art, tooltip=label, on_click=lambda _e: edit(fn), disabled=disabled, key=key)

    def menu(label, key, items, value, fn, **kwargs):
        return ft.Dropdown(key=f"{key}:{value}", dense=True, label=label, value=str(value), menu_height=240, **kwargs,
                           options=[ft.DropdownOption(key=str(i), text=text) for i, text in items.items()],
                           on_select=lambda e: fn(e.control.value))

    parts = [
        ft.Row(spacing=0, controls=[
            menu(tr("Priority", "优先顺序", "優先順位"), "click-rules",
                 {i: f"{i + 1}  ·  {_name(r.target)}" for i, r in enumerate(d.rules)},
                 d.index, select, expand=True) if rule else ft.Container(expand=True),
            icon(AppIcon.ADD, tr("Add rule", "新增规则", "ルール追加"), d.add, len(d.rules) >= reactions.MAX_RULES),
            ft.PopupMenuButton(icon=AppIcon.MORE, disabled=not rule, items=[
                ft.PopupMenuItem(icon=AppIcon.UP, content=tr("Earlier", "提前匹配", "優先度を上げる"),
                                 on_click=lambda _e: edit(d.move, -1), disabled=not d.index),
                ft.PopupMenuItem(icon=AppIcon.DOWN, content=tr("Later", "推后匹配", "優先度を下げる"),
                                 on_click=lambda _e: edit(d.move, 1), disabled=d.index >= len(d.rules) - 1),
                ft.PopupMenuItem(icon=AppIcon.DELETE, content=tr("Remove rule", "删除规则", "ルール削除"),
                                 on_click=lambda _e: edit(d.remove))])]),
        ft.GestureDetector(key="click-pick", on_tap_up=pick,
            content=ft.Container(width=w, height=h, bgcolor=palette.lowest, border_radius=Radius.CONTROL,
                                 alignment=ft.Alignment.CENTER, content=ft.Image(src=still[0], width=w, height=h, fit=ft.BoxFit.CONTAIN)
                                 if still else ft.ProgressRing())),
        note(shell, tr("Tap the image to pick a target. The first matching rule wins.",
                       "点图选择目标，可在下拉框中挑选重叠部件。按顺序执行第一条匹配规则。",
                       "画像で対象を指定。最初に一致するルールが使われます。"))]

    if rule:
        modes = {"cycle": tr("Cycle", "依次轮换", "順番"), "random": tr("Random", "随机选择", "ランダム"),
                 "ignore": tr("Ignore", "忽略点击", "無視")}
        parts.extend([
            menu(tr("Target", "命中目标", "対象"), "click-target",
                 {i: ("●  " if t in d.hits and t != reactions.ANY else "") + _name(t) for i, t in enumerate(options)},
                 options.index(rule.target), lambda i: edit(d.set, target=options[int(i)])),
            ft.Row(controls=[
                menu(tr("Response", "回应方式", "反応"), "click-mode", modes, rule.mode,
                     lambda key: edit(d.set, mode=key), expand=True),
                number_input(shell, tr("Delay (s)", "冷却秒数", "間隔 (秒)"), rule.cooldown,
                             lambda value: edit(d.set, cooldown=value), width=102, disabled=rule.mode == "ignore")])])
        if rule.mode != "ignore":
            known = {a.key: a.key if store.state.titles[a.index].text == a.key else f"{store.state.titles[a.index].text}  ·  {a.key}"
                     for a in store.state.actions}
            choices = dict.fromkeys((*rule.actions, *known))
            matches = [k for k in choices if all(word in known.get(k, k).casefold() for word in query.casefold().split())]

            def action(key):
                i = rule.actions.index(key) + 1 if key in rule.actions else 0
                return ft.Container(height=38, key="choice:" + key, on_click=lambda _e: edit(d.toggle, key),
                                    bgcolor=palette.primary_container if i else None, border_radius=Radius.CONTROL,
                                    content=ft.Row(spacing=2, controls=[
                                        ft.Checkbox(value=bool(i), on_change=lambda _e: edit(d.toggle, key)),
                                        ft.Text((f"{i}  " if i else "") + known.get(key, "?  " + key), expand=True,
                                                tooltip=key, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]))

            parts.extend([text_input(shell, tr("Motions in selection order", "搜索动作，按勾选顺序播放", "選択順に再生"),
                                     query, on_change=search, key="click-filter"),
                          ft.ListView(height=min(138, max(46, 39 * len(matches))), spacing=1, key="click-options:" + query,
                                      controls=[action(k) for k in matches[:150]])])
            if len(matches) > 150:
                parts.append(note(shell, tr("Showing the first 150. Refine the search to see more.",
                                            "显示前 150 项，可输入名称筛选。", "先頭 150 件です。絞り込んでください。")))
    parts.extend([
        ft.Checkbox(value=d.automatic, label=tr("Auto-match unassigned targets", "未匹配时自动寻找互动动作", "未設定時に自動で選ぶ"),
                    on_change=lambda e: edit(setattr, d, "automatic", e.control.value)),
        ft.Checkbox(value=enabled, label=tr("Enable clicks in this preview", "本次预览启用点击互动", "プレビューでクリックを有効にする"),
                    on_change=lambda e: enable(e.control.value))])
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg, selectable=True))
    parts.append(ft.Row(spacing=0, wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
        ft.IconButton(icon=AppIcon.IMPORT, tooltip=tr("Import", "导入", "読み込み"), on_click=load),
        ft.IconButton(icon=AppIcon.DOWNLOAD, tooltip=tr("Export", "导出", "書き出し"), on_click=save),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=close),
        ft.FilledButton(tr("Apply", "应用", "適用"), key="click-apply", on_click=apply)]))
    return scroll_form(shell, width, parts, height=642, spacing=Space.SM, gutter=8)


def show_clicks(shell):
    store = shell.viewer
    if not store.player or not store.state.actions:
        return
    trial = Trial(store)
    shell.page.show_dialog(ft.AlertDialog(modal=True, on_dismiss=trial.close,
        title=ft.Text(tr("Click reactions", "点击互动规则", "クリック反応")), content=component_content(ClickEditor, trial)))
