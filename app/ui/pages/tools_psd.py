"""PSDs back to textures without opening the model."""
from __future__ import annotations

from pathlib import Path

import flet as ft

from ... import edition
from ...i18n import tr
from ..components.columns import add_buttons, tool_row, two_columns
from ..components.form import badge, card, job_bar, note, path_input, reveal_look, text_input
from ..components.page_frame import message
from ..components.tool_dialogs import thumbnail
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Space


@ft.component
def PsdTool():
    shell = use_shell()
    store, tooling, run = shell.tools.psd, shell.tooling, shell.page.run_task
    state, _ = ft.use_state(store.state)
    busy, psds, missing = bool(state.busy), state.psds, store.missing()
    add = ft.FilledTonalButton(tr("Add PSD project", "添加 PSD 工程", "PSD プロジェクトを追加") if edition.remote() else tr("Add PSD", "添加 PSD", "PSD を追加"),
                               icon=AppIcon.ADD_FOLDER if edition.remote() else AppIcon.OPEN_FILE, disabled=busy, on_click=lambda _e: run(tooling.add_psds))
    if not psds:
        return card(shell, [message(
            shell, AppIcon.LAYERS, tr("Turn edited PSDs back into textures", "将编辑后的 PSD 写回贴图", "編集した PSD をテクスチャに戻す"),
            tr("Send the whole PSD project folder (with snapshots and the .lpkpsd.json files) that this app or LpkUnpackerGUI made, after editing its PSDs.",
               "编辑好 PSD 后，发送本软件或 LpkUnpackerGUI 生成的整个 PSD 工程文件夹（含 snapshots 与 .lpkpsd.json）。",
               "PSD を編集したら、本アプリまたは LpkUnpackerGUI が作った PSD プロジェクトのフォルダー全体（snapshots と .lpkpsd.json を含む）を送ってください。") if edition.remote() else
            tr("For PSDs exported from a Live2D model here or in LpkUnpackerGUI; keep the .lpkpsd.json beside them. To export one, open the model in the editor and choose Paint.",
               "适用于由本软件或 LpkUnpackerGUI 从 Live2D 模型导出的 PSD，请保留旁边的 .lpkpsd.json。导出 PSD 请在编辑器的“改贴图”中进行。",
               "本アプリまたは LpkUnpackerGUI で Live2D モデルから書き出した PSD 用です。隣の .lpkpsd.json を残してください。書き出しはエディターの「テクスチャ」で行います。"),
            actions=[add])], expand=True)

    def line(index: int, path: Path) -> ft.Control:
        return tool_row(shell, str(path), [
            ft.Icon(AppIcon.LAYERS), ft.Column(expand=True, tight=True, spacing=0, controls=[
                ft.Text(path.name, style=text_style(TYPE.body), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS), note(shell, str(path.parent), lines=1)]),
        ], [
            *([badge(shell, tr("No .lpkpsd.json", "缺少 .lpkpsd.json", ".lpkpsd.json なし"), "error")] if path in missing else []),
            ft.IconButton(icon=AppIcon.UP, tooltip=tr("Earlier", "上移", "上へ"), disabled=busy or not index, on_click=lambda _e: store.shift(index, -1)),
            ft.IconButton(icon=AppIcon.DOWN, tooltip=tr("Later", "下移", "下へ"), disabled=busy or index == len(psds) - 1, on_click=lambda _e: store.shift(index, 1)),
            ft.IconButton(icon=AppIcon.REMOVE, tooltip=tr("Remove", "移除", "外す"), disabled=busy, on_click=lambda _e: store.remove(path))])

    main: list[ft.Control] = [ft.Row(controls=[ft.Text("PSD", expand=True, style=text_style(TYPE.subtitle)), *add_buttons(shell, [add])])]
    if len(psds) > 1:
        main.append(note(shell, tr("Where PSDs overlap, the upper one wins.", "多个 PSD 重叠处以靠上的为准。", "重なる部分は上の PSD が優先されます。")))
    main += [line(i, p) for i, p in enumerate(psds)]
    if outcome := state.outcome:
        main += [ft.Divider(height=1), tool_row(shell, "psd-outcome", [
            ft.Text(tr("Result", "结果", "結果"), style=text_style(TYPE.subtitle)), ft.Container(expand=True, tooltip=str(outcome.path), content=note(shell, str(outcome.path), lines=1)),
        ], [
            ft.TextButton(reveal_look()["tooltip"], icon=reveal_look()["icon"], on_click=lambda _e: run(shell.reveal, outcome.path)),
            ft.TextButton(tr("Compare", "改前 / 改后对比", "比較"), icon=AppIcon.COMPARE, disabled=busy or outcome.metadata is None or not outcome.textures,
                          on_click=lambda _e: run(tooling.compare))])]
        if outcome.affected:
            main.append(note(shell, tr("Also changed: ", "同时影响：", "同時に変更：") + ", ".join(outcome.affected)))
        main += [ft.Text(w, style=text_style(TYPE.meta, color=palette_for(shell.page).warning.fg)) for w in outcome.warnings]
        main.append(ft.Row(wrap=True, spacing=Space.MD, controls=[thumbnail(shell, p, 180) for p in outcome.textures.values()]))
    side: list[ft.Control] = [
        text_input(shell, tr("Name", "名称", "名前"), state.name, lambda v: setattr(state, "name", v.strip()), key=f"name:{psds[0]}", disabled=busy),
        ft.Text(tr("Save results in", "输出到", "出力先"), style=text_style(TYPE.label)),
        path_input(shell, state.output, lambda v: setattr(state, "output", v.strip()), lambda: run(tooling.pick_psd_output), disabled=busy)]
    if len(psds) == 1 and (missing or state.metadata):
        side.append(ft.OutlinedButton(state.metadata.name if state.metadata else tr("Choose its .lpkpsd.json", "指定 .lpkpsd.json", ".lpkpsd.json を選択"),
                                      icon=AppIcon.OPEN_FILE, on_click=lambda _e: run(tooling.pick_metadata)))
    if shared := store.shared_ids():
        side.append(ft.Checkbox(value=state.shared, disabled=busy, tooltip=", ".join(shared), on_change=lambda e: setattr(state, "shared", bool(e.control.value)),
                                label=tr(f"Also change the {len(shared)} ArtMeshes that share these pixels", f"同步修改共用这些像素的 {len(shared)} 个部件",
                                         f"同じ画素を使う {len(shared)} 個のメッシュも変更")))
    side += job_bar(shell, store) or [ft.Row(controls=[ft.FilledButton(tr("Write back", "开始回写", "書き戻す"), icon=AppIcon.WRITE_BACK,
                                                                       disabled=bool(missing) or not state.output, on_click=lambda _e: run(tooling.write_back))])]
    return two_columns(shell, card(shell, [ft.ListView(expand=True, spacing=Space.SM, controls=main)], expand=True), [card(shell, side)])
