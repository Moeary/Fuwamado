"""Author and audition exp3 files on the editor's current model."""
from __future__ import annotations

from dataclasses import dataclass, replace

import flet as ft

from ...core.animation_render import safe_name
from ...core.models import LIVE2D
from ...i18n import tr
from ...studio import expression_editing as faces
from ..icons import AppIcon
from ..services import pickers
from ..services.dialogs import component_content, confirm
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note
from .stage_panel import stage_dialog, stage_form


@dataclass(frozen=True)
class _Row:
    key: str
    value: str
    blend: str = "Overwrite"


@dataclass(frozen=True)
class Draft:
    name: str
    rows: tuple[_Row, ...]
    start: str = "0.3"
    end: str = "0.3"
    source: str = ""

    def expression(self):
        return faces.Expression(tuple(faces.Operand(row.key, float(row.value), row.blend) for row in self.rows),
                                float(self.start), float(self.end))

    @classmethod
    def load(cls, name, expression, *, source=""):
        return cls(name, tuple(_Row(row.identifier, str(row.value), row.blend) for row in expression.rows),
                   str(expression.fade_in), str(expression.fade_out), source)


class Trial:
    def __init__(self, doc):
        self.doc = doc
        self.previewing = False
        self.pose = doc.displayed_pose()
        self.held = doc.active_values()
        self.defaults = {p["id"]: p["default"] for p in doc.session.parameters}

    def new(self):
        names = set(self.doc.state.expressions)
        i = 1
        while f"Face_{i}" in names:
            i += 1
        selected = self.doc.state.parameter
        values = self.held or ({selected: self.pose[selected]} if selected in self.pose else {})
        return Draft(f"Face_{i}", tuple(_Row(k, f"{v:.9g}") for k, v in values.items()))

    def stop(self, shell):
        if self.previewing and shell.editor.doc is self.doc:
            self.doc.try_expression(None)
        self.previewing = False


@ft.component
def ExpressionEditor(trial):
    shell = use_shell()
    doc = trial.doc
    if shell.editor.doc is not doc:
        return ft.Container()
    layout, palette = shell.state.layout, palette_for(shell.page)
    width = layout.dialog_width(525)
    draft, set_draft = ft.use_state(trial.new())
    query, search = ft.use_state("")
    problem, report = ft.use_state("")
    audition, set_audition = ft.use_state(False)
    names = doc.state.expressions
    missing = [r.key for r in draft.rows if r.key not in doc.limits]
    overwrite = draft.name.strip() == draft.source and draft.source in names
    collision = draft.name.strip() in names and not overwrite
    known = {row.key for row in draft.rows}
    words = query.casefold().split()

    def matches(key):
        return all(w in f"{key} {doc.names.get(key, '')}".casefold() for w in words)

    def update(**values):
        set_draft(replace(draft, **values))
        report("")

    def reset(value):
        trial.stop(shell)
        set_audition(False)
        set_draft(value)
        search("")
        report("")

    def choose(event):
        value = event.control.value
        if value == "-":
            reset(trial.new())
            return
        name = names[int(value)]
        try:
            reset(Draft.load(name, faces.get(doc.session, name), source=name))
        except REFUSED as exc:
            report(str(exc))

    async def load(_event):
        paths = await pickers.pick_files(tr("Import expression", "导入表情", "表情を読み込む"), ["json"], multiple=False)
        if paths and shell.editor.doc is doc:
            from pathlib import Path
            path = Path(paths[0])
            try:
                reset(Draft.load(safe_name(path.stem.removesuffix(".exp3")), faces.Expression.read(path)))
            except REFUSED as exc:
                report(str(exc))

    async def remove(_event):
        if draft.source and await confirm(shell.page, tr("Remove expression?", "移除表情？", "表情を削除しますか？"), draft.source,
                                          informative=tr("The source file stays intact.", "保留原始表情文件，可撤销。", "元ファイルは残ります。"),
                                          confirm_label=tr("Remove", "移除", "削除"), danger=True) and shell.editor.doc is doc:
            trial.stop(shell)
            if shell.editor.edit(faces.remove, doc.session, draft.source):
                shell.dismiss_dialog()

    def execute(action):
        if shell.editor.doc is not doc:
            return
        try:
            expression = draft.expression()
            data = expression.data()
            if action == "export":
                title = tr("Export expression", "导出表情", "表情を書き出す")
                shell.page.run_task(shell.editing.export_json, title, draft.name.strip() + ".exp3", data)
            elif action == "preview":
                doc.try_expression(expression)
                trial.previewing = True
                set_audition(True)
            elif action == "apply":
                trial.stop(shell)
                doc.save_expression(draft.name.strip(), expression, overwrite=overwrite)
                shell.dismiss_dialog()
            report("")
        except REFUSED as exc:
            report(str(exc))

    def cancel(_event):
        trial.stop(shell)
        shell.dismiss_dialog()

    def restore(_event):
        trial.stop(shell)
        set_audition(False)

    def add(values):
        update(rows=(*draft.rows, *(_Row(k, f"{v:.9g}") for k, v in values.items() if k not in known)))
        search("")

    def add_one(event):
        key = event.control.value
        if key in doc.limits:
            add({key: trial.pose.get(key, trial.defaults[key])})

    def edit_row(index, **values):
        current = list(draft.rows)
        current[index] = replace(current[index], **values)
        update(rows=tuple(current))

    def drop(index):
        update(rows=draft.rows[:index] + draft.rows[index + 1:])

    modes = {"Overwrite": tr("Set", "覆盖", "上書き"), "Add": tr("Add", "加算", "加算"), "Multiply": tr("Multiply", "乘算", "乗算")}

    def line(i, row):
        title = doc.names.get(row.key, row.key)
        label = ft.Text(title, tooltip=row.key, color=palette.danger.fg if row.key in missing else None,
                        style=text_style(TYPE.meta), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
        inputs = [ft.Dropdown(width=112, dense=True, value=row.blend, options=[ft.DropdownOption(key=k, text=s) for k, s in modes.items()],
                             on_select=lambda e: edit_row(i, blend=e.control.value)),
                  ft.TextField(width=98, dense=True, value=row.value, on_change=lambda e: edit_row(i, value=e.control.value or "")),
                  ft.IconButton(AppIcon.REMOVE, tooltip=tr("Remove parameter", "移除参数", "パラメータを削除"), on_click=lambda _e: drop(i))]
        return ft.Container(key=f"operand:{row.key}", border_radius=Radius.CONTROL, bgcolor=palette.lowest,
                            padding=ft.Padding.symmetric(horizontal=Space.XS, vertical=Space.XS),
                            content=(ft.Column(tight=True, spacing=2, controls=[label, ft.Row(spacing=0, controls=inputs)]) if layout.compact else
                                     ft.Row(spacing=Space.XS, controls=[ft.Container(expand=True, content=label), *inputs])))

    changed = {key: value for key, value in trial.pose.items()
               if key in trial.defaults and abs(value - trial.defaults[key]) > 1e-5}
    choices = [key for key in doc.limits if key not in known and matches(key)]
    empty = not draft.rows or not draft.name.strip()
    issue = problem
    if not issue and missing:
        issue = tr("Unknown parameters", "未匹配的参数", "一致しないパラメータ") + " · " + ", ".join(missing[:5])
    if not issue and collision:
        issue = tr("Pick another name or load the existing expression to edit it.", "名称已使用。请换名，或从列表选择原表情再修改。",
                   "別の名前を指定するか、既存の表情を選択して編集してください。")
    return stage_form(shell, shell.editor.player, width, [
        ft.Row(spacing=Space.XS, controls=[
            ft.Dropdown(dense=True, expand=True, menu_height=280, value=str(names.index(draft.source)) if draft.source in names else "-",
                        options=[ft.DropdownOption(key="-", text=tr("New from pose", "从姿态新建", "ポーズから作成")),
                                 *(ft.DropdownOption(key=str(i), text=n) for i, n in enumerate(names))], on_select=choose),
            ft.IconButton(AppIcon.IMPORT, tooltip=tr("Import exp3.json", "导入 exp3.json", "exp3.json を読み込む"), on_click=load),
            ft.IconButton(AppIcon.EXPORT, tooltip=tr("Export exp3.json", "导出 exp3.json", "exp3.json を書き出す"),
                          disabled=empty, on_click=lambda _e: execute("export")),
            ft.IconButton(AppIcon.DELETE, tooltip=tr("Remove expression", "移除表情", "表情を削除"), disabled=not draft.source, on_click=remove)]),
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            ft.TextField(width=width if layout.compact else 204, label=tr("Name", "名称", "名前"), dense=True, value=draft.name,
                         on_change=lambda e: update(name=e.control.value or "")),
            ft.TextField(width=108, label=tr("Fade in (s)", "淡入（秒）", "フェードイン秒"), dense=True, value=draft.start,
                         on_change=lambda e: update(start=e.control.value or "")),
            ft.TextField(width=108, label=tr("Fade out (s)", "淡出（秒）", "フェードアウト秒"), dense=True, value=draft.end,
                         on_change=lambda e: update(end=e.control.value or ""))]),
        ft.Row(spacing=Space.XS, wrap=True, controls=[
            ft.TextButton(tr("Add held", "添加固定参数", "固定値を追加"), disabled=not trial.held, on_click=lambda _e: add(trial.held)),
            ft.TextButton(tr("Non-default pose", "添加非默认值", "変更値を追加"), disabled=not changed, on_click=lambda _e: add(changed)),
            ft.TextButton(tr("Clear", "清空", "クリア"), on_click=lambda _e: update(rows=())),
            *([ft.TextButton(tr("Drop unknown", "移除未匹配项", "一致しない項目を除外"),
                             on_click=lambda _e: update(rows=tuple(r for r in draft.rows if r.key not in missing)))] if missing else [])]),
        ft.Row(wrap=True, spacing=Space.SM, controls=[
            ft.TextField(width=min(164, width), value=query, label=tr("Filter", "筛选参数", "検索"), dense=True,
                         prefix_icon=AppIcon.SEARCH, on_change=lambda e: search(e.control.value or "")),
            ft.Dropdown(key=f"add:{len(known)}", dense=True, menu_height=260, width=min(240, width), on_select=add_one,
                        hint_text=tr("Add parameter", "添加参数", "パラメータを追加"), disabled=not choices,
                        options=[ft.DropdownOption(key=k, text=doc.names[k]) for k in choices])]),
        ft.Container(height=min(226, max(100, layout.height - (600 if layout.compact else 510)), max(96, len(draft.rows) * (82 if layout.compact else 54))), width=width, content=ft.ListView(spacing=Space.XS,
                     controls=[line(i, row) for i, row in enumerate(draft.rows) if matches(row.key)])),
        ft.Text(issue, color=palette.danger.fg, selectable=True) if issue else
        note(shell, tr("Set uses an absolute value. Add and Multiply use a delta or factor.", "覆盖使用绝对值，加算填写增量，乘算填写倍数。",
                       "上書きは絶対値、加算は差分、乗算は倍率です。")),
        ft.Row(wrap=True, spacing=Space.XS, alignment=ft.MainAxisAlignment.END, controls=[
            *([ft.TextButton(tr("Restore", "还原", "元に戻す"), on_click=restore)] if audition else []),
            ft.TextButton(tr("Preview", "试用", "プレビュー"), disabled=empty or bool(missing), on_click=lambda _e: execute("preview")),
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=cancel),
            ft.FilledButton(tr("Update", "更新表情", "更新") if overwrite else tr("Add to model", "加入模型", "モデルに追加"),
                            disabled=empty or collision or bool(missing), on_click=lambda _e: execute("apply"))])])


def show_expression(shell):
    store = shell.editor
    if not store.doc or store.state.kind != LIVE2D or store.state.busy:
        return
    store.pause()
    trial = Trial(store.doc)
    shell.page.show_dialog(stage_dialog(shell, modal=True, title=ft.Text(tr("Expression editor", "表情编辑器", "表情エディター")),
                           on_dismiss=lambda _e: trial.stop(shell), content=component_content(ExpressionEditor, trial)))
