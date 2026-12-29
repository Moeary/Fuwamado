"""Spine conversion: the skeletons, the options and the results."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...i18n import tr
from ..components.columns import add_buttons, tool_row, two_columns
from ..components.form import badge, card, choice, job_bar, note, path_input, reveal_look
from ..components.page_frame import message
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..stores.convert import DONE, FAILED, RUNNING, TARGETS, WAITING, Item
from ..theme import palette_for, text_style
from ..tokens import TYPE, Space


def _status(status: str) -> tuple[str, str]:
    return {WAITING: (tr("Waiting", "待转换", "待機中"), "info"), RUNNING: (tr("Running", "转换中", "変換中"), "info"),
            DONE: (tr("Done", "完成", "完了"), "success"), FAILED: (tr("Failed", "失败", "失敗"), "error")}[status]


def _item(shell, item: Item) -> ft.Control:
    store, run = shell.tools.convert, shell.page.run_task
    palette = palette_for(shell.page)
    label, kind = _status(item.status)
    result = item.result
    texts: list[ft.Control] = [
        ft.Text(item.source.name, style=text_style(TYPE.body), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=str(item.source)),
        note(shell, "  ·  ".join(filter(None, (item.version and f"Spine {item.version}", str(item.source.parent)))), lines=1)]
    if item.message:
        texts.append(ft.Text(item.message, max_lines=4, overflow=ft.TextOverflow.ELLIPSIS, tooltip=item.message,
                             style=text_style(TYPE.meta, color=palette.danger.fg if item.status == FAILED else palette.warning.fg)))
    parts: list[ft.Control] = [ft.Column(texts, expand=True, tight=True, spacing=0), badge(shell, label, kind)]
    if result is not None:
        if result.editor_project_path:
            parts.append(badge(shell, ".spine", "success", str(result.editor_project_path)))
        if result.warnings:  # what crossing versions may lose; the report has it all
            parts.append(badge(shell, tr(f"{len(result.warnings)} notes", f"{len(result.warnings)} 条提示", f"注意 {len(result.warnings)} 件"), "warning", "\n".join(result.warnings)))
        parts += [
            ft.IconButton(icon=AppIcon.MODEL, tooltip=tr("Preview the result", "预览结果", "結果をプレビュー"),
                          on_click=lambda _e: run(shell.open_model, result.skeleton_path)),
            ft.IconButton(icon=AppIcon.EDIT, tooltip=tr("Edit the result", "编辑结果", "結果を編集"),
                          on_click=lambda _e: run(shell.editing.open, result.skeleton_path)),
            ft.IconButton(**reveal_look(),
                          on_click=lambda _e: run(shell.reveal, result.output_dir))]
    parts.append(ft.IconButton(icon=AppIcon.REMOVE, tooltip=tr("Remove", "移除", "外す"), disabled=bool(store.state.busy),
                               on_click=lambda _e: store.remove(item.source)))
    return tool_row(shell, str(item.source), parts[:1], parts[1:])


@ft.component
def ConvertTool():
    shell = use_shell()
    store, tooling, run = shell.tools.convert, shell.tooling, shell.page.run_task
    state, _ = ft.use_state(store.state)
    busy = bool(state.busy)
    add = [ft.OutlinedButton(tr("Add folder", "添加文件夹", "フォルダーを追加"), icon=AppIcon.ADD_FOLDER, disabled=busy,
                             on_click=lambda _e: run(lambda: tooling.add_skeletons(folder=True))),
           ft.FilledTonalButton(tr("Add files", "添加文件", "ファイルを追加"), icon=AppIcon.OPEN_FILE, disabled=busy,
                                on_click=lambda _e: run(tooling.add_skeletons))]
    if not state.items:
        main = card(shell, [message(
            shell, AppIcon.CONVERT, tr("Convert between Spine versions", "在 Spine 版本之间转换", "Spine のバージョンを変換"),
            tr("Add .json or .skel skeletons, a ViewerEX model0.json, or a folder. The atlas and pictures come along; the originals stay as they are.",
               "添加 .json / .skel 骨骼、ViewerEX 的 model0.json 或文件夹。图集与贴图会一并复制，原文件不改动。",
               ".json / .skel、ViewerEX の model0.json、またはフォルダーを追加してください。アトラスと画像も一緒にコピーされ、元のファイルは変わりません。"),
            actions=add)], expand=True)
    else:
        main = card(shell, [
            ft.Row(spacing=Space.SM, controls=[
                ft.Text(tr(f"{len(state.items)} skeleton(s)", f"{len(state.items)} 个骨骼", f"{len(state.items)} 件"), expand=True, style=text_style(TYPE.subtitle)),
                *add_buttons(shell, add), ft.IconButton(icon=AppIcon.CLEAR, tooltip=tr("Clear", "清空", "クリア"),
                                                        disabled=busy, on_click=lambda _e: store.clear())]),
            ft.ListView(expand=True, spacing=Space.SM, controls=[_item(shell, i) for i in state.items])], expand=True)
    spine = store.editor
    project: list[ft.Control] = [] if edition.remote() else [  # the official editor is a desktop program
        ft.Checkbox(label=tr("Also make a .spine project", "同时生成 .spine 工程", ".spine プロジェクトも作成"), value=state.project and spine is not None,
                    disabled=busy or spine is None or state.format != "json", on_change=lambda e: store.set_project(bool(e.control.value))),
        note(shell, tr("Needs the official Spine editor and JSON.", "需要官方 Spine 编辑器与 JSON 格式。", "公式の Spine エディターと JSON が必要です。") if spine is None
             else str(spine), lines=2)]
    options: list[ft.Control] = [
        ft.Text(tr("Convert to", "目标版本", "変換先"), style=text_style(TYPE.label)),
        ft.Dropdown(value=state.target, dense=True, editable=True, expand=True, disabled=busy, enable_search=False,
                    options=[ft.DropdownOption(key=v, text=v) for v in dict.fromkeys((*TARGETS, state.target)) if v],
                    on_text_change=lambda e: store.set_target(e.control.text or ""), on_select=lambda e: store.set_target(e.control.value or "")),
        choice(state.format, {"json": "JSON", "skel": tr("Binary .skel", "二进制 .skel", "バイナリ .skel")}, store.set_format, disabled=busy),
        ft.Checkbox(label=tr("Straighten all curves", "移除曲线（改为线性）", "カーブを直線にする"), value=state.linear, disabled=busy,
                    on_change=lambda e: setattr(state, "linear", bool(e.control.value))),
        *project,
        ft.Text(tr("Save results in", "输出到", "出力先"), style=text_style(TYPE.label)),
        path_input(shell, state.output, lambda v: setattr(state, "output", v.strip()), lambda: run(tooling.pick_convert_output), disabled=busy,
                   hint=tr("Beside each source", "各源文件旁", "元ファイルと同じ場所"))]
    if not store.ready:
        options.append(badge(shell, tr("The converter is missing: run pixi run native", "缺少转换器，请先执行 pixi run native", "変換器がありません（pixi run native）"), "error"))
    options += job_bar(shell, store) or [ft.Row(controls=[ft.FilledButton(
        tr("Convert", "开始转换", "変換"), icon=AppIcon.START, disabled=not store.ready or all(i.status == DONE for i in state.items),
        on_click=lambda _e: run(tooling.convert))])]
    return two_columns(shell, main, [card(shell, options)])
