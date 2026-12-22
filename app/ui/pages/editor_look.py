"""Changing the textures of a Live2D model: the way through a PSD, and skins."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...i18n import tr
from ...studio.psd_tasks import MESH
from ..components.form import badge, note, reveal_look
from ..icons import AppIcon
from ..stores.appearance import DONE, EXPORT, ORIGINAL, PAINT, WRITE_BACK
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


def texture_tools(shell, doc) -> list[ft.Control]:
    """Beside the size of the texture that is shown next to the model."""
    editing, run = shell.editing.look, shell.page.run_task
    tools: list[ft.Control] = [
        _icon(AppIcon.PAINT, tr("Edit in another program; saving there updates the model", "用外部程序编辑，保存后自动更新", "外部プログラムで編集（保存すると反映）"),
              lambda: run(editing.edit_texture)),
        _icon(AppIcon.PICTURE, tr("Replace with a picture", "替换为图片", "画像に差し替え"), lambda: run(editing.replace_texture)),
        _icon(AppIcon.SAVE, tr("Save as a file", "另存为文件", "ファイルに保存"), lambda: run(editing.save_texture))]
    return tools[1:] if edition.remote() else tools  # the other program would open where the server is


def _step(shell, number: int, now: int, title: str, detail: str, action: ft.Control | None) -> ft.Control:
    palette = palette_for(shell.page)
    done, current = number < now, number == now
    mark = ft.Icon(AppIcon.DONE, size=Size.ICON_SM, color=palette.on_primary_container) if done else ft.Text(
        str(number), style=text_style(TYPE.label, color=palette.on_primary if current else palette.on_surface_variant))
    return ft.Row(spacing=Space.SM, vertical_alignment=ft.CrossAxisAlignment.START, controls=[
        ft.Container(width=24, height=24, border_radius=Radius.FULL, alignment=ft.Alignment.CENTER, content=mark,
                     bgcolor=palette.primary_container if done else palette.primary if current else palette.container),
        ft.Column(expand=True, tight=True, spacing=Space.XXS, controls=[
            ft.Text(title, style=text_style(TYPE.label)), note(shell, detail, lines=2), *([action] if action else [])])])


def _guide(shell, doc) -> ft.Control:
    """Export, paint, write back: what is done and what comes next."""
    look, editing, run = doc.look, shell.editing.look, shell.page.run_task
    busy = bool(shell.editor.state.busy)
    now, psd, version = look.progress()

    def button(number: int, label: str, icon, action, *, disabled: bool = False) -> ft.Control:
        kind = ft.FilledButton if number == now else ft.OutlinedButton
        return ft.Row([kind(label, icon=icon, disabled=busy or disabled, on_click=lambda _e: action())])

    name = psd.name if psd else ""
    count = len(doc.state.selection)
    if edition.remote():
        paint = tr("Edit the downloaded PSD, then send it back.", "修改下载的 PSD，再上传回来。", "ダウンロードした PSD を編集し、送り返します。")
    else:
        paint = tr("Photoshop or another program that keeps the layers.", "用 Photoshop 等保留图层的程序修改并保存。", "レイヤーを保てるプログラムで編集・保存します。")
    if now == PAINT:
        paint = f"{name}  ·  " + tr("not changed yet", "尚未修改", "未変更")
    elif now > PAINT:
        paint = f"{name}  ·  " + tr("changes saved", "已保存修改", "変更を保存済み")
    written = tr("Becomes a new skin; the present one stays.", "生成新皮肤，不覆盖现有的。", "新しいスキンになります。今のスキンは残ります。")
    if now == DONE:
        written = tr(f"Done: {version.name}", f"已完成：{version.name}", f"完了：{version.name}")
    steps = [
        _step(shell, EXPORT, now, tr("Export a PSD", "导出分层 PSD", "PSD を書き出す"),
              tr(f"{count} parts are selected.", f"已选 {count} 个部件，可只导出它们。", f"{count} 個を選択中。") if count else
              tr("The whole model, or first select the parts to paint.", "可导出整个模型，或先选中要画的部件。", "モデル全体、または描く部分を選択してから。"),
              button(EXPORT, tr("Export…", "导出…", "書き出す…"), AppIcon.LAYERS, lambda: editing.export_psd(selected=bool(count)))),
        _step(shell, PAINT, now, tr("Paint", "绘制并保存", "描いて保存"), paint, button(
            PAINT, *((tr("Send…", "上传…", "送る…"), AppIcon.UPLOAD, lambda: run(editing.replace_psd, psd.path)) if edition.remote() else
                     (tr("Open the PSD", "打开 PSD", "PSD を開く"), AppIcon.PAINT, lambda: run(editing.edit_psd, psd.path))), disabled=psd is None)),
        _step(shell, WRITE_BACK, now, tr("Write it back", "回写到模型", "モデルに書き戻す"), written, button(
            WRITE_BACK, tr("Write back…", "回写…", "書き戻す…"), AppIcon.WRITE_BACK, lambda: editing.write_back(psd.path if psd else None),
            disabled=look.project is None))]
    if now == DONE and version.comparable:
        steps.append(ft.Row(alignment=ft.MainAxisAlignment.END, controls=[ft.FilledButton(
            tr("Before and after", "对比改前 / 改后", "変更の比較"), icon=AppIcon.COMPARE, disabled=busy, on_click=lambda _e: run(editing.compare, version.token))]))
    return ft.Column(tight=True, spacing=Space.MD, controls=steps)


def _psds(shell, doc) -> list[ft.Control]:
    look, editing, run = doc.look, shell.editing.look, shell.page.run_task
    busy = bool(shell.editor.state.busy)
    files, versions = look.psds(), look.versions()
    parts: list[ft.Control] = [_head(shell, tr("Paint in a PSD", "用 PSD 改图", "PSD で描く"), []), _guide(shell, doc)]
    if files:
        parts.append(_head(shell, tr("Exported PSDs", "已导出的 PSD", "書き出した PSD"), []))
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
                      controls=[*_psds(shell, doc), ft.Divider(height=1), *_skins(shell, doc)])]
