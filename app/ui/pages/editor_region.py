"""A slot's rigid artwork and alternate images on its attachment timeline."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..components.form import note, number_input, scroll_form, text_input
from ..icons import AppIcon
from ..services import pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..theme import palette_for, text_style
from ..tokens import TYPE, Space


def placement_bar(shell, doc):
    modes = [
        ("move", AppIcon.TRANSLATE, tr("Move artwork", "移动附件", "画像を移動")),
        ("rotate", AppIcon.ROTATE, tr("Rotate around center", "绕中心旋转", "中心を軸に回転")),
        ("scale", AppIcon.SCALE, tr("Scale from center", "从中心缩放", "中心から拡大・縮小"))]
    return ft.Row(tight=True, spacing=0, controls=[
        ft.IconButton(icon=AppIcon.BACK, tooltip=tr("Exit placement", "退出附件变换", "変形を終了"),
                      on_click=lambda _e: doc.art.close()),
        *(ft.IconButton(icon=icon, key=f"placement-{mode}", tooltip=label, on_click=lambda _e, m=mode: doc.art.open(m),
                        icon_color=palette_for(shell.page).primary if doc.state.placement == mode else None)
          for mode, icon, label in modes)])


@ft.component
def Variant(doc, placement):
    shell = use_shell()
    width = shell.state.layout.dialog_width(390)
    names = set(doc.session.attachments(placement.ref.slot))
    base = placement.ref.name[:240]
    default = next(f"{base}-{i}" for i in range(2, len(names) + 3) if f"{base}-{i}" not in names)
    name, rename = ft.use_state(default)
    source, use = ft.use_state("")
    resize, change = ft.use_state(False)
    data, show = ft.use_state(None)
    regions = {r["name"]: r for r in doc.session.atlas_regions()}
    allowed = (name.strip() not in names and name.strip() and len(name.strip()) <= 255)

    def preview():
        if source in regions:
            try:
                show(pictures.export_preview(doc.region_image(regions[source]), 260))
            except REFUSED:
                show(None)
        else:
            show(None)

    ft.use_effect(preview, [source])

    def commit(_e):
        if shell.editor.doc is doc and doc.art.duplicate(placement, name, source, resize):
            shell.dismiss_dialog()

    parts = [
        text_input(shell, tr("New name", "新附件名", "新しい名前"), name, on_change=rename, key="variant-name"),
        ft.Dropdown(key="variant-region", dense=True, editable=True, enable_filter=True, menu_height=300,
            value=source or " ", label=tr("Atlas image", "图集图片", "アトラス画像"), width=width - 12,
            options=[ft.DropdownOption(key=" ", text=tr("Keep artwork", "沿用原图", "画像を維持")),
                     *(ft.DropdownOption(key=n, text=n) for n in regions)],
            on_select=lambda e: use("" if e.control.value == " " else e.control.value))]
    if source in regions:
        w, h = regions[source]["size"]
        if data:
            parts.append(ft.Container(alignment=ft.Alignment.CENTER, content=ft.Image(
                src=data, height=128, width=width - 16, fit=ft.BoxFit.CONTAIN)))
        parts.append(ft.Checkbox(value=resize, on_change=lambda e: change(bool(e.control.value)),
                     label=tr("Use original size", "使用图片原始尺寸", "元のサイズを使う") + f" · {w} × {h}"))
    store = shell.editor
    if store.state.animation:
        t = store.time
        parts.append(note(shell, tr(f"Switch with a key at {t:.3f} s. The original attachment is unchanged.",
                       f"在 {t:.3f} 秒打帧切换到副本，保留原附件。", f"{t:.3f} 秒でコピーに切り替え。元の画像は維持します。")))
    else:
        parts.append(note(shell, tr("Switch the setup slot to this copy.", "初始姿态的插槽将切换到副本。", "セットアップの表示をコピーに切り替えます。")))
    if not allowed:
        parts.append(note(shell, tr("Enter an unused name.", "请输入未使用的名称。", "未使用の名前を入力してください。")))
    parts.append(ft.Row(wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog()),
        ft.FilledButton(tr("Create", "创建并切换", "作成して切替"), key="variant-create", disabled=not allowed, on_click=commit)]))
    return scroll_form(shell, width, parts, height=500, gutter=8)


@ft.component
def Measurements(doc, placement):
    shell = use_shell()
    values = placement.fields

    def field(key, label):
        return number_input(shell, label, values[key], lambda v: doc.art.change(placement, **{key: v}), width=100, digits=5)

    def mirror(axis):
        label = tr("Flip", "翻转", "反転") + " " + axis
        key = "scale" + axis
        return ft.TextButton(label, icon=AppIcon.MIRROR,
                             on_click=lambda _e: doc.art.change(placement, **{key: -values[key]}))

    return ft.Column(tight=True, controls=[
        ft.Row(wrap=True, controls=[field("x", "X"), field("y", "Y"), field("rotation", tr("Angle °", "旋转 °", "角度 °"))]),
        ft.Row(wrap=True, controls=[field("scaleX", tr("Scale X", "缩放 X", "倍率 X")), field("scaleY", tr("Scale Y", "缩放 Y", "倍率 Y"))]),
        ft.Row(wrap=True, controls=[field("width", tr("Width", "宽度", "幅")), field("height", tr("Height", "高度", "高さ"))]),
        ft.Row(wrap=True, controls=[mirror("X"), mirror("Y")])])


def placement_panel(shell, doc):
    tool = doc.art
    placement = tool.current()
    header = ft.Row(spacing=0, controls=[
        ft.IconButton(icon=AppIcon.BACK, key="placement-back", on_click=lambda _e: tool.close(),
                      tooltip=tr("Back to slots", "返回插槽", "スロットに戻る")),
        ft.Text(tr("Placement", "附件变换", "画像の配置") + " · " + doc.state.name, expand=True, max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.body))])
    if not placement:
        return [header, note(shell, tr("No region at this time.", "当前时刻没有普通图片附件。", "現在位置に画像がありません。"))]
    title = tr("Duplicate and switch", "复制并切换", "複製して切替")

    def duplicate(_e):
        doc.store.pause()
        shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title), content=component_content(Variant, doc, placement)))

    return [header, ft.Column(expand=True, scroll=ft.ScrollMode.ADAPTIVE, spacing=Space.SM, controls=[
        note(shell, f"{placement.ref.skin} / {placement.ref.name}", lines=2),
        note(shell, tr("Drag to transform. Changes affect every use of this attachment.",
                       "在舞台上拖动变换。所有引用该附件的动作都会改变。",
                       "ステージでドラッグ。この画像を使用する全モーションに適用します。")),
        ft.Row(wrap=True, spacing=Space.XS, controls=[
            ft.FilledTonalButton(title, icon=AppIcon.COPY, key="variant-open", on_click=duplicate),
            ft.IconButton(icon=AppIcon.FOCUS, tooltip=tr("Frame selection", "聚焦附件", "選択範囲を表示"),
                          on_click=lambda _e: doc.store.focus_selection())]),
        Measurements(doc, placement)])]
