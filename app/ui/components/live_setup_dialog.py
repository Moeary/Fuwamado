"""Model3 interaction groups and pose switches with searchable IDs and a detached preview."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import flet as ft

from ...i18n import tr
from ...live2d.setup_preview import compare
from ...presentation.live_setup import Draft
from ..icons import AppIcon
from ..services import pickers, pictures
from ..services.dialogs import component_content, prompt_text
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note, number_input, scroll_form, text_input


class Trial:
    def __init__(self, store, tab):
        self.doc = store.doc
        self.state = Draft(self.doc.session)
        self.state.tab = tab
        self.revision = store.state.revision
        self.closed = False
        self.request = 0

    def close(self, _e):
        self.closed = True

    def stale(self, store):
        return self.closed or store.doc is not self.doc or store.state.revision != self.revision


def _select(name, label, value, options, choose, *, expand=None):
    return ft.Dropdown(label=label, dense=True, menu_height=260, expand=expand, key=f"{name}:{value}",
                       value=str(value), options=[ft.DropdownOption(key=str(k), text=v) for k, v in options.items()],
                       on_select=lambda e: choose(e.control.value))


@ft.component
def SetupEditor(trial):
    shell = use_shell()
    store, palette = shell.editor, palette_for(shell.page)
    width = shell.state.layout.dialog_width(458)
    version, refresh = ft.use_state(0)
    error, report = ft.use_state("")
    images, show = ft.use_state(())
    busy, working = ft.use_state(False)
    query, search = ft.use_state("")
    if trial.stale(store):
        return ft.Container()
    d, doc = trial.state, trial.doc
    setup, selected = d.setup, d.selected
    labels = {"EyeBlink": tr("Blink", "眨眼", "まばたき"), "LipSync": tr("Lip sync", "口型", "リップシンク"),
              "HitAreas": tr("Hit areas", "点击区域", "当たり判定"), "Pose": tr("Pose groups", "姿势组", "ポーズグループ")}
    names = {k: f"{labels[k]}   ·   {k}" for k in labels}
    source = doc.state.selection or ((doc.state.picked,) if doc.state.picked else ())

    def change(action, *args, record=True):
        if trial.stale(store):
            return
        trial.request += 1
        working(False)
        show(())
        try:
            if record:
                d.change(action, *args)
            else:
                action(*args)
                search("")
            report("")
            refresh(version + 1)
        except REFUSED as exc:
            report(str(exc))

    def close(_e):
        trial.close(None)
        shell.dismiss_dialog()

    def apply(_e):
        if trial.stale(store):
            return
        try:
            setup.save()
            trial.close(None)
            store.changed()
            shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))

    async def inspect(_e):
        if busy or trial.stale(store):
            return
        request = trial.request = trial.request + 1
        working(True)
        show(())
        report("")

        def stale():
            return trial.stale(store) or trial.request != request
        try:
            result = await compare(doc, d, cancelled=stale)
            if not stale():
                show(tuple(pictures.export_preview(img, 512) for img in result))
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not stale():
                report(str(exc))
        finally:
            if not stale():
                working(False)

    async def area(new):
        name = await prompt_text(shell.page, tr("New hit area", "新建点击区域", "当たり判定を追加") if new else
                                 tr("Rename hit area", "重命名点击区域", "当たり判定の名前を変更"),
                                 tr("Name, e.g. Head", "区域名称，例如 Head", "名前、例 Head"),
                                 confirm_label=tr("Next", "继续", "次へ"), value="" if new else d.area)
        if name is not None:
            change(d.name_area, name.strip(), new, list(source))

    async def load(_e):
        paths = await pickers.pick_files(tr("Import pose", "导入姿势组", "ポーズの読み込み"), ["json"], multiple=False)
        if paths and not trial.stale(store):
            try:
                path = Path(paths[0])
                if path.stat().st_size > 4 * 1024 ** 2:
                    raise ValueError("Pose JSON exceeds 4 MiB.")
                raw = await asyncio.to_thread(path.read_text, encoding="utf-8-sig")
                change(d.load, json.loads(raw))
            except REFUSED as exc:
                report(str(exc))

    async def save(_e):
        if not trial.stale(store):
            await shell.editing.export_json(tr("Export pose groups", "导出姿势组", "ポーズを書き出す"),
                                            store.state.name + ".pose3", setup.pose)

    def choose_group(i):
        d.index, d.link = int(i), -1

    def tool(icon, label, action, *, disabled=False, key=None):
        return ft.IconButton(icon=icon, key=key, tooltip=label, disabled=disabled, on_click=lambda _e: action())

    parts = [_select("setup-tab", tr("Model settings", "模型设置", "モデル設定"), d.tab, names,
                     lambda tab: change(setattr, d, "tab", tab, record=False))]
    active = True
    if d.tab == "HitAreas":
        choices = {name: name for name in setup.areas}
        if d.area:
            choices[d.area] = d.area
        active = bool(d.area)
        parts.extend([
            ft.Row(spacing=0, controls=[
                _select("setup-area", tr("Area", "区域", "エリア"), d.area, choices,
                        lambda name: change(setattr, d, "area", name, record=False), expand=True) if d.area else ft.Container(expand=True),
                tool(AppIcon.ADD, tr("Add from selection", "用当前选择新建", "選択から新規作成"), lambda: shell.page.run_task(area, True)),
                tool(AppIcon.EDIT, tr("Rename", "重命名", "名前変更"), lambda: shell.page.run_task(area, False), disabled=not d.area),
                tool(AppIcon.DELETE, tr("Delete", "删除区域", "削除"), lambda: change(d.remove), disabled=not d.area)]),
            note(shell, tr("Checks each ArtMesh bounding box. The player matches names like Head to tap motions.",
                           "按每个网格的包围框判定。播放器会根据 Head 等名称匹配点击动作。",
                           "各アートメッシュの外接枠で判定し、Head などの名前からタップ動作を選びます。"))])
        if source and active:
            parts.append(ft.TextButton(tr("Add stage selection", "加入舞台选区", "ステージの選択を追加"),
                                       on_click=lambda _e: change(d.set_members, list(dict.fromkeys([*selected, *source])))))
    elif d.tab == "Pose":
        groups = {i: f"{i + 1}   ·   " + " / ".join(row["Id"] for row in group[:2]) for i, group in enumerate(d.groups)}
        groups[-1] = tr("New group", "新建姿势组", "新規グループ")
        parts.append(ft.Row(spacing=0, controls=[
            _select("setup-group", tr("Group", "互斥组", "グループ"), d.index, groups,
                    lambda i: change(choose_group, i, record=False), expand=True),
            tool(AppIcon.DELETE, tr("Delete group", "删除此组", "グループを削除"), lambda: change(d.remove), disabled=d.index < 0)]))
        if d.group:
            links = {-1: tr("Group members", "组内成员", "メンバー")}
            links.update({i: r["Id"] + tr("  ·  links", "  ·  同步部件", "  ·  連動") for i, r in enumerate(d.group)})
            parts.append(ft.Row(controls=[
                _select("setup-link", tr("Edit", "编辑", "編集"), d.link, links,
                        lambda k: change(setattr, d, "link", int(k), record=False), expand=True),
                number_input(shell, tr("Fade (s)", "渐变秒数", "遷移 (秒)"), setup.pose.get("FadeInTime", .5),
                             lambda value: change(d.fade, value), width=92)]))
        parts.append(note(shell, tr("One part is active per group. Move a member to the top to make it the default. Links follow its opacity.",
                                    "每组只显示一个成员，置顶即为默认。可切换到成员的同步部件，设置随它一起显隐的部件。",
                                    "各グループで先頭が既定の表示です。連動パーツはそのメンバーの不透明度に従います。")))
    else:
        description = (tr("An empty blink group disables linked blinking.", "清空眨眼组可关闭联动眨眼。",
                          "空のまばたきグループで連動を無効にします。") if d.tab == "EyeBlink" else
                       tr("If empty, the player falls back to standard mouth IDs.", "口型组为空时，播放器会回退到标准嘴部参数。",
                          "空の場合は標準の口パラメータを使います。"))
        parts.append(note(shell, description))

    if active:
        candidates = dict.fromkeys([*selected, *d.candidates])
        matches = [k for k in candidates if all(w in k.casefold() for w in query.casefold().split())]
        parts.append(ft.Row(spacing=0, controls=[
            text_input(shell, tr("Search IDs", "搜索 ID", "ID を検索") + f"    ·    {len(selected)} / {len(candidates)}",
                       query, on_change=search, expand=True, key=f"setup-filter:{d.tab}"),
            *([tool(AppIcon.REPLAY, tr("Auto", "恢复自动识别", "自動検出"), lambda: change(setup.group, d.tab, None))]
              if d.tab in ("EyeBlink", "LipSync") else [])]))

        def row(key):
            promote = d.tab == "Pose" and d.link < 0 and key in selected[1:]
            return ft.Container(key=f"member:{key}", height=38, border_radius=Radius.CONTROL,
                                bgcolor=palette.primary_container if key in selected else None,
                                on_click=lambda _e: change(d.toggle, key), content=ft.Row(spacing=2, controls=[
                                    ft.Checkbox(key=f"choose:{key}", value=key in selected, on_change=lambda _e: change(d.toggle, key)),
                                    ft.Text(key, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=key,
                                            style=text_style(TYPE.body)), *([tool(AppIcon.UP, tr("Default", "设为默认", "既定値"),
                                        lambda: change(d.set_members, [key, *(v for v in selected if v != key)]))] if promote else [])]))

        parts.append(ft.ListView(key=f"ids:{d.tab}:{query}", height=min(195, max(68, 39 * len(matches))), spacing=1,
                                 controls=[row(k) for k in matches[:150]]))
        if len(matches) > 150:
            parts.append(note(shell, tr("Showing 150 matches. Refine your search.", "显示前 150 项，可继续筛选。", "先頭 150 件を表示中です。")))
        elif not matches:
            parts.append(note(shell, tr("No available members", "没有可选成员", "該当なし")))
    if d.tab == "Pose":
        parts.append(ft.Row(wrap=True, controls=[
            ft.TextButton(tr("Import pose", "导入姿势组", "読み込み"), icon=AppIcon.IMPORT, on_click=load),
            ft.TextButton(tr("Export", "导出", "書き出し"), icon=AppIcon.DOWNLOAD, disabled=not d.groups, on_click=save)]))
    if error:
        parts.insert(1, ft.Text(error, color=palette.danger.fg, selectable=True))
    if busy:
        parts.insert(1, ft.ProgressBar())
    elif images:
        captions = ([d.area] if d.tab == "HitAreas" else
                    [d.group[0]["Id"], d.group[d.link if d.link >= 0 else -1]["Id"]] if d.tab == "Pose" else
                    [tr("Minimum", "最小值", "最小"), tr("Maximum", "最大值", "最大")])
        parts.insert(1, ft.Row(spacing=4, controls=[ft.Column(expand=True, tight=True, spacing=2,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                ft.Container(height=138, alignment=ft.Alignment.CENTER, bgcolor=palette.lowest, border_radius=Radius.CONTROL,
                             content=ft.Image(src=image, fit=ft.BoxFit.CONTAIN, key=f"setup-sample:{i}")),
                note(shell, captions[i], lines=1)]) for i, image in enumerate(images)]))
    parts.append(ft.Row(spacing=0, wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
        tool(AppIcon.UNDO, tr("Undo", "撤销", "元に戻す"), lambda: change(d.history, record=False), disabled=not d.undo),
        tool(AppIcon.REDO, tr("Redo", "重做", "やり直す"), lambda: change(d.history, True, record=False), disabled=not d.redo),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=close),
        ft.TextButton(tr("Test", "试览", "テスト"), key="setup-test", on_click=inspect,
                      disabled=busy or (not d.group if d.tab == "Pose" else not selected)),
        ft.FilledButton(tr("Apply", "应用", "適用"), key="setup-apply", disabled=not setup.dirty or busy, on_click=apply)]))
    return scroll_form(shell, width, parts, height=602, spacing=Space.SM, gutter=6)


def show_setup(shell, tab="EyeBlink"):
    store = shell.editor
    if not store.doc or store.state.busy:
        return
    store.pause()
    try:
        trial = Trial(store, tab)
    except REFUSED as exc:
        store.refused(str(exc))
        return
    shell.page.show_dialog(ft.AlertDialog(modal=True, on_dismiss=trial.close,
        title=ft.Text(tr("Groups and interaction", "模型联动与交互", "連動と当たり判定")),
        content=component_content(SetupEditor, trial)))
