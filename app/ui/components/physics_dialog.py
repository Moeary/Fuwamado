"""Live2D physics groups, signal wiring and a detached, repeatable swing preview."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import flet as ft
import flet.canvas as cv

from ...i18n import tr
from ...live2d.physics import preview
from ...presentation.physics import Draft
from ...studio import physics_editing as rigs
from ..icons import AppIcon
from ..services import pickers
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space
from .form import note, number_input, scroll_form, text_input


class Trial:
    def __init__(self, doc):
        self.doc = doc
        self.draft = Draft(doc.session)
        self.closed = False
        self.request = 0

    def close(self, _e):
        self.closed = True


def _response(shell, result, width):
    palette = palette_for(shell.page)
    values = result.values
    low, high = min(values), max(values)
    w = width - 26
    path = [(cv.Path.MoveTo if not i else cv.Path.LineTo)(i * w / (len(values) - 1),
            18 if high == low else 33 - 30 * (v - low) / (high - low)) for i, v in enumerate(values)]
    return ft.Column(tight=True, spacing=Space.XS, controls=[
        ft.Container(height=165, alignment=ft.Alignment.CENTER, border_radius=Radius.CONTROL, bgcolor=palette.lowest,
                     content=ft.Image(src=result.image, key="physics-clip", fit=ft.BoxFit.CONTAIN)),
        ft.Text(f"{result.output}     {low:.3f} … {high:.3f}", style=text_style(TYPE.label)),
        cv.Canvas([cv.Path(path, paint=ft.Paint(style=ft.PaintingStyle.STROKE, color=palette.primary, stroke_width=2))],
                  width=w, height=38)])


def _choice(label, options, current, on_select, *, width=None, key="", expand=None):
    return ft.Dropdown(
        label=label, key=f"{key}:{current}", value=str(current), width=width, expand=expand, dense=True, menu_height=300,
        options=[ft.DropdownOption(key=str(k), text=label) for k, label in options.items()],
        on_select=lambda e: on_select(e.control.value))


@ft.component
def RigEditor(trial):
    shell = use_shell()
    palette, width = palette_for(shell.page), shell.state.layout.dialog_width(480)
    state, doc = trial.draft, trial.doc
    version, refresh = ft.use_state(0)
    error, report = ft.use_state("")
    audition, show = ft.use_state(None)
    busy, working = ft.use_state(False)
    if shell.editor.doc is not doc or trial.closed:
        return ft.Container()
    group, section, index = state.group, state.section, state.index
    meta = state.data["Meta"]
    names = rigs.labels(state.data)
    options = {"Input": tr("Inputs", "输入", "入力"), "Vertices": tr("Particles", "粒子", "粒子"),
               "Output": tr("Outputs", "输出", "出力"), "Normalization": tr("Normalization", "归一化", "正規化"),
               "Meta": tr("Simulation", "模拟设置", "シミュレーション")}

    def change(action, *args, record=True):
        trial.request += 1
        working(False)
        show(None)
        try:
            if record:
                state.change(action, *args)
            else:
                action(*args)
            report("")
        except REFUSED as exc:
            report(str(exc))
        refresh(version + 1)

    def number(row, key, label, *, disabled=False):
        return number_input(shell, label, row.get(key), lambda v: change(row.__setitem__, key, v), digits=6,
                            width=102, disabled=disabled, tooltip=key)

    def close(_event):
        trial.close(None)
        shell.dismiss_dialog()

    def apply(_event):
        if shell.editor.doc is doc and shell.editor.edit(rigs.save, doc.session, state.data):
            close(None)

    async def load(_event):
        paths = await pickers.pick_files(tr("Import physics", "导入物理设置", "物理演算の読み込み"), ["json"], multiple=False)
        if paths and not trial.closed:
            try:
                path = Path(paths[0])
                if path.stat().st_size > 16 * 1024 ** 2:
                    raise ValueError("Physics JSON exceeds 16 MiB.")
                data = await asyncio.to_thread(path.read_text, encoding="utf-8-sig")
                change(state.replace, json.loads(data))
            except REFUSED as exc:
                report(str(exc))

    async def save(_event):
        try:
            data = rigs.validate(state.data, doc.limits)
            await shell.editing.export_json(tr("Export physics", "导出物理设置", "物理演算を書き出す"),
                                            shell.editor.state.name + ".physics3", data)
        except REFUSED as exc:
            report(str(exc))

    async def test(_event):
        if busy or trial.closed:
            return
        working(True)
        request = trial.request = trial.request + 1

        def stale():
            return trial.closed or trial.request != request or shell.editor.doc is not doc
        try:
            data = rigs.validate(state.data, doc.limits)
            result = await preview(doc, data, index, input_index=state.selection("Input"),
                                   output_index=state.selection("Output"), cancelled=stale)
            if not stale():
                show(result)
                report("")
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not stale():
                report(str(exc))
        finally:
            if not stale():
                working(False)

    def manage(label, operation, disabled=False):
        return ft.PopupMenuItem(content=label, disabled=disabled, key="rig-" + operation,
                                on_click=lambda _e: change(state.manage, operation))

    header = ft.Row(spacing=0, controls=[
        _choice(tr("Physics group", "物理组", "物理演算グループ"),
                {i: names.get(item["Id"]) or item["Id"] for i, item in enumerate(state.groups)}, index,
                lambda v: change(state.choose, int(v), record=False), expand=True, key="rig-group"),
        ft.IconButton(icon=AppIcon.UNDO, disabled=not state.undo, tooltip=tr("Undo", "撤销", "元に戻す"),
                      on_click=lambda _e: change(state.history, False, record=False)),
        ft.IconButton(icon=AppIcon.REDO, disabled=not state.redo, tooltip=tr("Redo", "重做", "やり直し"),
                      on_click=lambda _e: change(state.history, True, record=False)),
        ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("Group actions", "管理物理组", "グループ操作"), items=[
            manage(tr("New group", "新建物理组", "グループ追加"), "new"),
            manage(tr("Duplicate", "复制物理组", "複製"), "duplicate"),
            manage(tr("Move earlier", "提前计算", "順序を上げる"), "up", index == 0),
            manage(tr("Move later", "推后计算", "順序を下げる"), "down", index == len(state.groups) - 1),
            manage(tr("Delete group", "删除物理组", "グループ削除"), "delete", len(state.groups) == 1)])])
    parts = [header,
             ft.Row(spacing=Space.XS, controls=[
                 text_input(shell, tr("Name", "名称", "名前"), names.get(group["Id"], ""),
                            lambda v: change(rigs.label, state.data, group["Id"], v.strip()),
                            expand=True, key=f'rig-name:{index}:{state.revision}'),
                 _choice(tr("Section", "属性", "設定"), options, section,
                         lambda v: change(setattr, state, "section", v, record=False), key="rig-tab", width=124)])]
    if section in ("Input", "Output", "Vertices"):
        rows, current = group[section], state.selection()
        row = rows[current]
        target = "Source" if section == "Input" else "Destination"
        titles = {i: f"{i}   " + (r[target]["Id"] if section != "Vertices" else f'r = {r["Radius"]:g}')
                  for i, r in enumerate(rows)}
        minimum = 2 if section == "Vertices" else 1
        parts.append(ft.Row(spacing=0, controls=[
            _choice(options[section], titles, current, lambda v: change(state.selected.__setitem__, section, int(v), record=False),
                    expand=True, key="rig-item:" + section),
            ft.IconButton(icon=AppIcon.ADD, tooltip=tr("Add", "添加", "追加"), on_click=lambda _e: change(state.duplicate)),
            ft.IconButton(icon=AppIcon.DELETE, tooltip=tr("Remove", "删除", "削除"),
                          disabled=len(rows) <= minimum or section == "Vertices" and not current,
                          on_click=lambda _e: change(state.remove))]))
        if section == "Vertices":
            fields = dict(zip(rigs.VERTEX_FIELDS,
                              (tr("Mobility", "移动性", "移動性"), tr("Delay", "延迟", "遅れ"),
                               tr("Acceleration", "加速度", "加速度"), tr("Radius", "半径", "半径")), strict=True))
            parts.append(ft.Row(wrap=True, run_spacing=Space.SM, spacing=Space.SM, controls=[
                *(number(row, k, v, disabled=not current and k == "Radius") for k, v in fields.items()),
                number(row["Position"], "X", "X"), number(row["Position"], "Y", "Y")]))
        else:
            parameter = row[target]
            parts.append(_choice(tr("Parameter", "参数", "パラメータ"), {p: f"{doc.names[p]}  ·  {p}" for p in doc.limits},
                                 parameter["Id"], lambda v: change(parameter.__setitem__, "Id", v), key="rig-param"))
            parts.append(ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=[
                _choice(tr("Axis", "方向", "軸"), {"X": "X", "Y": "Y", "Angle": tr("Angle", "角度", "角度")}, row["Type"],
                        lambda v: change(row.__setitem__, "Type", v), key="rig-axis", width=110),
                number(row, "Weight", tr("Weight %", "权重 %", "重み %")),
                ft.Checkbox(label=tr("Reflect", "反向", "反転"), value=row["Reflect"],
                            on_change=lambda _e: change(row.__setitem__, "Reflect", not row["Reflect"]))]))
            if section == "Output":
                parts.append(ft.Row(spacing=Space.SM, controls=[
                    _choice(tr("Particle", "粒子", "粒子"), {i: str(i) for i in range(1, len(group["Vertices"]))},
                            row["VertexIndex"], lambda v: change(row.__setitem__, "VertexIndex", int(v)),
                            key="rig-output", width=104),
                    number(row, "Scale", tr("Scale", "倍率", "倍率"))]))
    elif section == "Normalization":
        for key, title in (("Position", tr("Position", "位置", "位置")), ("Angle", tr("Angle", "角度", "角度"))):
            bounds = group[section][key]
            parts.extend([note(shell, title), ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
                number(bounds, "Minimum", tr("Min", "最小", "最小")), number(bounds, "Default", tr("Rest", "默认", "既定")),
                number(bounds, "Maximum", tr("Max", "最大", "最大"))])])
    else:
        parts.append(number(meta, "Fps", tr("FPS", "模拟帧率", "FPS")))
        if not meta.get("Fps"):
            parts.append(note(shell, tr("Default 60 Hz", "未填写时默认 60 Hz", "既定値 60 Hz")))
        for key, title in (("Gravity", tr("Gravity", "重力", "重力")), ("Wind", tr("Wind", "风力", "風力"))):
            point = meta["EffectiveForces"][key]
            parts.extend([note(shell, title), ft.Row(controls=[number(point, "X", "X"), number(point, "Y", "Y")])])
        parts.append(note(shell, tr("Some Cubism runtimes use their own gravity and wind.", "部分运行时会自行指定重力与风力。",
                                    "実行環境によっては独自の重力・風を使用します。")))
    source = group["Input"][state.selection("Input")]["Source"]["Id"]
    output = group["Output"][state.selection("Output")]["Destination"]["Id"]
    parts.extend([ft.Divider(height=1), note(shell, f"{source}   →   {output}", lines=2)])
    if audition:
        parts.insert(1, _response(shell, audition, width))
    elif busy:
        parts.insert(1, ft.ProgressBar())
    else:
        parts.append(note(shell, tr("Test drives the selected input for one cycle. Your playhead stays put.",
                                    "试摆会驱动所选输入并显示输出曲线，舞台播放头保持不变。",
                                    "入力を一周期動かし、出力曲線を表示します。再生位置は変わりません。")))
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg, selectable=True))
    parts.extend([ft.Row(spacing=0, wrap=True, controls=[
        ft.TextButton(tr("Import", "导入", "読み込み"), icon=AppIcon.IMPORT, on_click=load),
        ft.TextButton(tr("Export", "导出", "書き出し"), icon=AppIcon.DOWNLOAD, on_click=save),
        ft.TextButton(tr("Reset", "还原", "戻す"), icon=AppIcon.REPLAY,
                      on_click=lambda _e: change(state.replace, rigs.draft(doc.session)))]),
        ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=close),
            ft.TextButton(tr("Test swing", "试摆", "テスト"), key="rig-test", disabled=busy, on_click=test),
            ft.FilledButton(tr("Apply", "应用", "適用"), disabled=busy, key="rig-apply", on_click=apply)])])
    return scroll_form(shell, width, parts, height=580, gutter=8)


def show_physics(shell):
    store = shell.editor
    if not store.doc or store.state.busy or not store.doc.limits:
        return
    store.pause()
    try:
        trial = Trial(store.doc)
    except REFUSED as exc:
        store.refused(str(exc))
        return
    shell.page.show_dialog(ft.AlertDialog(modal=True, on_dismiss=trial.close, title=ft.Text(
        tr("Physics editor", "物理编辑器", "物理演算エディター")), content=component_content(RigEditor, trial)))
