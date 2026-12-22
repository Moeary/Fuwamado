"""The appearance tab of a Live2D model: skins, textures and PSDs."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...i18n import tr
from ...studio.psd_tasks import MESH
from ..components.form import badge, note, reveal_look
from ..components.stage import backdrop
from ..icons import AppIcon
from ..stores.appearance import ORIGINAL
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space


def _icon(icon, tip: str, action, *, disabled: bool = False) -> ft.IconButton:
    return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, icon_size=Size.ICON, on_click=lambda _e: action())


def _head(shell, title: str, tools: list[ft.Control]) -> ft.Control:
    return ft.Row(spacing=0, height=40, controls=[
        ft.Text(title, expand=True, style=text_style(TYPE.label, color=palette_for(shell.page).on_surface_variant)), *tools])


def _line(shell, title: str, detail: str, *, on: bool = False, on_click=None, tooltip: str = "", tail: list[ft.Control] | None = None,
          key: str | None = None) -> ft.Control:
    palette = palette_for(shell.page)
    color = palette.on_primary_container if on else palette.on_surface
    texts = [ft.Text(title, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.body, color=color))]
    if detail:
        texts.append(ft.Text(detail, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                             style=text_style(TYPE.badge, color=color if on else palette.on_surface_variant)))
    return ft.Container(
        key=key, border_radius=Radius.CONTROL, padding=ft.Padding.only(left=Space.MD), bgcolor=palette.primary_container if on else None,
        height=44, on_click=on_click, tooltip=tooltip or None, ink=on_click is not None,
        content=ft.Row(spacing=0, controls=[ft.Column(texts, expand=True, spacing=0, alignment=ft.MainAxisAlignment.CENTER), *(tail or [])]))


def _when(text: str) -> str:
    return text[5:16].replace("T", " ")


def _skins(shell, doc) -> list[ft.Control]:
    look, editing, run = doc.look, shell.editing.look, shell.page.run_task
    session = doc.session
    where = {"original": tr("Original", "原始", "オリジナル"), "psd": "PSD", "current": tr("Edited", "编辑结果", "編集"),
             "model": tr("Imported", "导入", "読み込み")}

    def menu(skin: dict) -> ft.Control:
        original = skin["id"] == ORIGINAL
        return ft.PopupMenuButton(icon=AppIcon.MORE, icon_size=Size.ICON, items=[
            ft.PopupMenuItem(content=tr("Export the model with it…", "导出带此皮肤的模型…", "このスキンでモデルを書き出す…"),
                             on_click=lambda _e: run(editing.export_skin, skin)),
            ft.PopupMenuItem(content=tr("Add to the click-to-change project", "加入 ViewerEX 换装工程", "着せ替えプロジェクトに追加"),
                             on_click=lambda _e: run(shell.tooling.send_skin, skin)),
            ft.PopupMenuItem(content=tr("Rename…", "重命名…", "名前を変更…"), disabled=original, on_click=lambda _e: run(editing.rename_skin, skin)),
            ft.PopupMenuItem(content=tr("Delete", "删除", "削除"), disabled=original, on_click=lambda _e: run(editing.remove_skin, skin))])

    skins = look.skins()
    rows = [_line(shell, skin["name"],
                  where.get(skin["source_kind"], skin["source_kind"]) if skin["id"] != ORIGINAL else "",
                  on=skin["id"] == session.active_skin_id, on_click=lambda _e, s=skin["id"]: look.apply(s), tail=[menu(skin)], key=f"skin:{skin['id']}")
            for skin in skins]
    head = _head(shell, tr("Skins", "皮肤", "スキン"), [
        _icon(AppIcon.ADD, tr("Keep the present textures as a skin", "将当前贴图存为皮肤", "現在のテクスチャをスキンにする"), lambda: run(editing.capture_skin)),
        ft.PopupMenuButton(icon=AppIcon.OPEN_FILE, icon_size=Size.ICON, tooltip=tr("Import a skin", "导入皮肤", "スキンを読み込む"), items=[
            ft.PopupMenuItem(content=tr("Model, package or picture…", "模型、资源包或图片…", "モデル・パッケージ・画像…"), on_click=lambda _e: run(editing.import_skin)),
            ft.PopupMenuItem(content=tr("Folder…", "文件夹…", "フォルダー…"), on_click=lambda _e: run(lambda: editing.import_skin(folder=True)))])])
    if session.skin_modified:
        rows.insert(0, ft.Row(controls=[badge(shell, tr("Textures changed since this skin", "贴图已改动，尚未存为皮肤", "スキンから変更あり"), "warning")]))
    return [head, ft.Column(rows, spacing=1, tight=True)]


def _textures(shell, doc) -> list[ft.Control]:
    look, editing, run = doc.look, shell.editing.look, shell.page.run_task
    sizes = doc.session.texture_sizes
    tools: list[ft.Control] = [
        _icon(AppIcon.PAINT, tr("Edit in another program; saving there updates the model", "用外部程序编辑，保存后自动更新", "外部プログラムで編集（保存すると反映）"),
              lambda: run(editing.edit_texture)),
        _icon(AppIcon.PICTURE, tr("Replace with a picture", "替换为图片", "画像に差し替え"), lambda: run(editing.replace_texture)),
        _icon(AppIcon.SAVE, tr("Save as a file", "另存为文件", "ファイルに保存"), lambda: run(editing.save_texture))]
    if edition.remote():  # the other program would open where the server is
        del tools[0]
    width, height = sizes[look.texture]
    title = tr("Textures", "贴图", "テクスチャ") + f"  {width} × {height}"
    parts = [_head(shell, title, tools)]
    if len(sizes) > 1:
        parts.append(ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=[
            ft.Chip(label=f"#{i}", selected=i == look.texture, show_checkmark=False, on_select=lambda _e, i=i: setattr(look.state, "texture", i))
            for i in range(len(sizes))]))
    parts.append(ft.Container(height=220, border_radius=Radius.CONTROL, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, "checker"),
                              content=ft.InteractiveViewer(max_scale=8, content=ft.Image(src=look.picture(), fit=ft.BoxFit.CONTAIN, gapless_playback=True))))
    return parts


def _psds(shell, doc) -> list[ft.Control]:
    look, editing, run = doc.look, shell.editing.look, shell.page.run_task
    busy = bool(shell.editor.state.busy)
    files, versions = look.psds(), look.versions()
    parts: list[ft.Control] = [_head(shell, "PSD", [
        ft.TextButton(tr("Export…", "导出…", "書き出す…"), icon=AppIcon.LAYERS, disabled=busy, on_click=lambda _e: editing.export_psd()),
        ft.TextButton(tr("Write back…", "回写…", "書き戻す…"), icon=AppIcon.WRITE_BACK, disabled=busy or look.project is None,
                      on_click=lambda _e: editing.write_back(files[0].path if files else None))])]
    if not files:
        parts.append(note(shell, tr("Export layers, paint them in Photoshop or another program, then write them back as a new skin.",
                                    "导出分层 PSD，用 Photoshop 等程序修改并保存，再回写为新皮肤。",
                                    "レイヤーを書き出し、Photoshop などで編集して、新しいスキンとして書き戻せます。")))
    parts.append(ft.Column(spacing=1, tight=True, controls=[_line(
        shell, f.name, f"{_when(f.created)}  ·  {tr('As posed', '人物姿态', 'ポーズ') if f.mode == MESH else tr('Texture layers', '图集拆层', 'テクスチャ')}",
        tooltip=str(f.path), key=f"psd:{f.path}", tail=[
            _icon(AppIcon.UPLOAD, tr("Send the edited PSD", "上传编辑后的 PSD", "編集した PSD を送る"), lambda f=f: run(editing.replace_psd, f.path)) if edition.remote() else
            _icon(AppIcon.PAINT, tr("Edit the PSD", "编辑 PSD", "PSD を編集"), lambda f=f: run(editing.edit_psd, f.path)),
            _icon(AppIcon.WRITE_BACK, tr("Write back", "回写", "書き戻す"), lambda f=f: editing.write_back(f.path), disabled=busy),
            _icon(*reveal_look(tr("Show the file", "显示文件", "ファイルを表示")).values(), lambda f=f: run(shell.reveal, f.path))]) for f in files]))
    if versions:
        parts.append(_head(shell, tr("Written back", "回写版本", "書き戻しの履歴"), []))
        active = doc.session.active_skin_id
        rows = []
        for version in versions:
            skin = look.skin_of(version.token)
            on = skin is not None and skin["id"] == active and not doc.session.skin_modified
            rows.append(_line(
                shell, version.name, f"{_when(version.created)}  ·  {', '.join(version.sources)}", on=on, key=version.token,
                tooltip=tr("Put this version on", "应用此版本", "このバージョンを適用"), on_click=lambda _e, v=version: run(editing.use_version, v),
                tail=[_icon(AppIcon.COMPARE, tr("Before and after", "改前 / 改后对比", "変更の比較"), lambda v=version: run(editing.compare, v.token),
                            disabled=busy or not version.comparable)]))
        parts.append(ft.Column(rows, spacing=1, tight=True))
    return parts


def look_tab(shell, _state) -> list[ft.Control]:
    doc = shell.editor.doc
    return [ft.Column(expand=True, scroll=ft.ScrollMode.AUTO, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                      controls=[*_skins(shell, doc), ft.Divider(height=1), *_textures(shell, doc), ft.Divider(height=1), *_psds(shell, doc)])]
