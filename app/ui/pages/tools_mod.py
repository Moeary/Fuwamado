"""ViewerEX packages: a model whose skins change when a part is clicked."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ...studio.live2d_editor_session import Live2DEditorSession
from ..components.columns import two_columns
from ..components.form import badge, card, job_bar, note, reveal_look, text_input
from ..components.page_frame import message
from ..components.tool_dialogs import TriggerPicker, thumbnail
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..theme import text_style
from ..tokens import TYPE, Space

WIDE = 1200  # below it the buttons get a line of their own


def _skin(shell, model: dict, index: int, count: int) -> ft.Control:
    store, tooling, run = shell.tools.mod, shell.tooling, shell.page.run_task
    busy, main = bool(store.state.busy), index == 0
    textures = store.textures(model)
    mapped = len(store.mapping(model))
    total = len(store.textures(store.models[0]))
    details = tr(f"{len(textures)} texture(s)", f"{len(textures)} 张贴图", f"テクスチャ {len(textures)} 枚")
    marks: list[ft.Control] = [badge(shell, tr("Main model", "主模型", "メイン"), "success")] if main else \
        [badge(shell, tr(f"{mapped} of {total} replaced", f"替换 {mapped} / {total}", f"{mapped} / {total} 枚を置換"), "info" if mapped else "warning")]
    if model.get("warnings"):
        marks.append(badge(shell, tr("Notes", "提示", "注意"), "warning", "\n".join(model["warnings"])))
    model_id = model["id"]
    actions = ft.Row(spacing=0, tight=True, controls=[
        ft.IconButton(icon=AppIcon.MODEL, tooltip=tr("Preview", "预览此皮肤", "プレビュー"), disabled=busy, on_click=lambda _e: run(tooling.preview_mod, model_id)),
        ft.IconButton(icon=AppIcon.MAPPING, tooltip=tr("Which picture replaces which texture", "贴图映射", "テクスチャの割り当て"), disabled=busy or main,
                      on_click=lambda _e: tooling.map_mod_model(model)),
        ft.IconButton(icon=AppIcon.UP, tooltip=tr("Earlier", "上移", "上へ"), disabled=busy or main, on_click=lambda _e: run(tooling.move_mod_model, model_id, index - 1)),
        ft.IconButton(icon=AppIcon.DOWN, tooltip=tr("Later", "下移", "下へ"), disabled=busy or index == count - 1,
                      on_click=lambda _e: run(tooling.move_mod_model, model_id, index + 1)),
        ft.IconButton(icon=AppIcon.REMOVE, tooltip=tr("Remove", "移除", "外す"), disabled=busy, on_click=lambda _e: tooling.remove_mod_model(model_id))])
    name = text_input(shell, tr("Skin name", "皮肤名称", "スキン名"), model["skin_name"], key=f"{model_id}:{model['skin_name']}", disabled=busy, expand=True,
                      on_commit=lambda v: shell.try_now(tr("Could not rename", "重命名失败", "名前を変更できません"), store.rename_skin, model_id, v))
    about = ft.Row(spacing=Space.SM, controls=[*marks, ft.Container(expand=True, tooltip=model.get("source_path") or None, content=note(
        shell, f"{details}  ·  {model.get('source_path', '')}", lines=1))])
    wide = shell.state.layout.width >= WIDE
    return ft.Row(key=model_id, spacing=Space.MD, controls=[
        thumbnail(shell, textures[0], 72) if textures else ft.Icon(AppIcon.NO_PICTURE),
        ft.Column(expand=True, tight=True, spacing=Space.XS, controls=[
            ft.Row(controls=[name, *([actions] if wide else [])]), about, *([] if wide else [actions])])])


def _projects(shell) -> ft.Control:
    """Choose, open or make a project."""
    store, tooling, run = shell.tools.mod, shell.tooling, shell.page.run_task
    busy, project = bool(store.state.busy), store.project
    parts: list[ft.Control] = [ft.Text(tr("Project", "工程", "プロジェクト"), style=text_style(TYPE.label))]
    if store.state.known:
        parts.append(ft.Dropdown(
            value=str(project.project_file) if project else None, dense=True, expand=True, disabled=busy, hint_text=tr("Choose a project", "选择工程", "選択"),
            options=[ft.DropdownOption(key=str(k.file), text=k.name) for k in store.state.known], on_select=lambda e: run(tooling.open_mod, e.control.value)))
    buttons = [ft.FilledTonalButton(tr("New", "新建", "新規"), icon=AppIcon.ADD, disabled=busy, on_click=lambda _e: run(tooling.create_mod)),
               ft.OutlinedButton(tr("Open…", "打开…", "開く…"), icon=AppIcon.OPEN_FILE, disabled=busy, on_click=lambda _e: run(tooling.open_mod))]
    if project is not None:
        buttons.append(ft.PopupMenuButton(icon=AppIcon.MORE, disabled=busy, items=[
            ft.PopupMenuItem(content=reveal_look(tr("Open the folder", "打开工程文件夹", "フォルダーを開く"))["tooltip"], on_click=lambda _e: run(shell.reveal, project.project_dir)),
            ft.PopupMenuItem(content=tr("Rename…", "重命名…", "名前を変更…"), on_click=lambda _e: run(tooling.rename_mod)),
            ft.PopupMenuItem(content=tr("Close", "关闭工程", "閉じる"), on_click=lambda _e: store.close()),
            ft.PopupMenuItem(content=tr("Delete the files…", "删除工程文件…", "ファイルを削除…"), on_click=lambda _e: run(tooling.delete_mod))]))
    return card(shell, [*parts, ft.Row(wrap=True, controls=buttons)])


def _suggested(shell) -> str:
    """The one ArtMesh selected in the editor."""
    doc = shell.editor.doc
    if doc is None or not isinstance(doc.session, Live2DEditorSession) or len(doc.state.selection) != 1:
        return ""
    return doc.state.selection[0]


@ft.component
def ModTool():
    shell = use_shell()
    store, tooling, run = shell.tools.mod, shell.tooling, shell.page.run_task
    state, _ = ft.use_state(store.state)
    busy, models = bool(state.busy), store.models
    add = [ft.OutlinedButton(tr("Add folder", "添加文件夹", "フォルダーを追加"), icon=AppIcon.ADD_FOLDER, disabled=busy,
                             on_click=lambda _e: run(lambda: tooling.add_mod_models(folder=True))),
           ft.FilledTonalButton(tr("Add files", "添加文件", "ファイルを追加"), icon=AppIcon.OPEN_FILE, disabled=busy, on_click=lambda _e: run(tooling.add_mod_models))]
    if store.project is None:
        main = card(shell, [message(
            shell, AppIcon.WARDROBE, tr("Skins that change with a click", "点击换装包", "クリックで着せ替え"),
            tr("Make a package for Live2DViewerEX from a model and its repainted textures. Start a project, or send skins here from the editor's appearance tab.",
               "用一个模型和若干改图制作 Live2DViewerEX 换装包。新建工程，或在编辑器“外观”中将皮肤发送到此处。",
               "モデルと描き替えたテクスチャから Live2DViewerEX 用のパッケージを作ります。新規作成するか、エディターの「外観」からスキンを送ってください。"))], expand=True)
        return two_columns(shell, main, [_projects(shell), *job_bar(shell, store, cancellable=False)])
    if not models:
        main = card(shell, [message(
            shell, AppIcon.MODEL, tr("Add the main model", "先添加主模型", "メインモデルを追加"),
            tr("A complete Live2D model or package. What you add after it only gives its pictures.", "需为完整的 Live2D 模型或资源包。其后添加的内容只取其贴图。",
               "完全な Live2D モデルまたはパッケージ。以降に追加したものはテクスチャのみ使われます。"), actions=add)], expand=True)
    else:
        main = card(shell, [
            ft.Row(spacing=Space.SM, controls=[ft.Text(store.project.project_name, expand=True, style=text_style(TYPE.subtitle), max_lines=1,
                                                       overflow=ft.TextOverflow.ELLIPSIS), *add]),
            ft.ListView(expand=True, spacing=Space.LG, controls=[_skin(shell, m, i, len(models)) for i, m in enumerate(models)])], expand=True)
    side: list[ft.Control] = [_projects(shell)]
    if models:
        several, trigger = len(models) > 1, store.trigger
        areas = store.triggers()
        ready = not several or any(a["id"] == trigger for a in areas)
        export: list[ft.Control] = [ft.Text(tr("Part to click", "点击触发部件", "クリックするパーツ"), style=text_style(TYPE.label))]
        if several:
            export += [note(shell, trigger or tr("Choose a part that has no action yet.", "请选择一个尚未绑定动作的部件。", "動作のないパーツを選んでください。")),
                       TriggerPicker(areas, trigger, store.set_trigger, _suggested(shell))]
        else:
            export.append(note(shell, tr("Needed once there is a second skin.", "添加第二套皮肤后需要选择。", "2 つ目のスキンを追加すると必要です。")))
        export += job_bar(shell, store, cancellable=False) or [ft.Row(wrap=True, controls=[ft.FilledButton(
            tr("Export the package", "导出换装包", "パッケージを書き出す"), icon=AppIcon.WARDROBE, disabled=busy or not ready, on_click=lambda _e: run(tooling.export_mod))])]
        side.append(card(shell, export))
    else:
        side += job_bar(shell, store, cancellable=False)
    return two_columns(shell, main, side)
