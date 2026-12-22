"""The editor's side panel and stage tools for Spine."""
from __future__ import annotations

import io
from functools import lru_cache

import flet as ft

from ...i18n import tr
from ...presentation import skeleton
from ..components.form import note, number_input, text_input
from ..components.stage_bar import task_switch
from ..icons import AppIcon, StateIcon
from ..stores.app_state import use_shell
from ..stores.editor_spine import (
    BONE,
    REGION,
    ROTATE,
    SETUP_FIELDS,
    SLOT,
    TRANSLATE,
    channel_label,
)
from ..stores.tasks import MOTION, PARTS, TEXTURES
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .editor_live2d import _button, _hint

ROW = 30
INDENT = 12


# ── below the stage ──────────────────────────────────────────────────────────


@ft.component
def _Tools(doc):
    shell = use_shell()
    state, _ = ft.use_state(doc.state)
    kinds = {skeleton.ALL: tr("All bones", "全部骨骼", "すべてのボーン"), skeleton.FK: tr("Free bones", "FK 骨骼", "FK ボーン"),
             skeleton.IK: tr("IK chains and targets", "IK 链与目标", "IK とターゲット"),
             skeleton.CONSTRAINED: tr("Other constraints", "受其他约束的骨骼", "その他の制約")}
    skins = doc.session.skin_names
    parts: list[ft.Control] = [
        _button(shell, StateIcon.BONES.pick(state.bones), _hint(tr("Show and grab bones", "骨骼模式：显示并拖动骨骼", "ボーンを表示して操作"), "tool_box"),
                doc.toggle_bones, on=state.bones),
        _button(shell, AppIcon.ROTATE, _hint(tr("Drag rotates", "拖动旋转骨骼", "ドラッグで回転"), "tool_pick"), lambda: doc.set_tool(ROTATE),
                on=state.bones and state.tool == ROTATE),
        _button(shell, AppIcon.TRANSLATE, _hint(tr("Drag moves", "拖动平移骨骼", "ドラッグで移動"), "tool_move"), lambda: doc.set_tool(TRANSLATE),
                on=state.bones and state.tool == TRANSLATE),
        ft.PopupMenuButton(icon=AppIcon.MORE, tooltip=tr("Which bones", "骨骼筛选", "表示するボーン"), items=[
            *(ft.PopupMenuItem(content=label, checked=state.shown == kind, on_click=lambda _e, k=kind: doc.set_shown(k)) for kind, label in kinds.items()),
            ft.PopupMenuItem(),
            ft.PopupMenuItem(content=tr("Names", "显示骨骼名称", "名前を表示"), checked=state.names, on_click=lambda _e: doc.toggle_names())])]
    if len(skins) > 1:
        parts.append(ft.PopupMenuButton(
            tooltip=tr("Skin", "皮肤", "スキン"),
            items=[ft.PopupMenuItem(content=s, checked=s == state.skin, on_click=lambda _e, s=s: doc.set_skin(s)) for s in skins],
            content=ft.Container(padding=Space.SM, content=ft.Row(tight=True, spacing=Space.XS, controls=[
                ft.Icon(AppIcon.SKIN, size=Size.ICON_SM),
                ft.Container(width=90, content=ft.Text(state.skin, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label)))]))))
    return ft.Row(tight=True, spacing=0, controls=parts)


def spine_tools(shell) -> list[ft.Control]:
    return [_Tools(shell.editor.doc)]


# ── shared pieces ────────────────────────────────────────────────────────────


def _visibility(shell, state) -> ft.Control:
    """Hide, solo and show all: only the picture changes."""
    doc = shell.editor.doc
    targets = doc.targets()
    seen = not targets or not set(targets) <= set(state.hidden)
    return ft.Row(spacing=0, controls=[
        _button(shell, StateIcon.VISIBLE.pick(seen), _hint(tr("Hide or show the selected in the picture", "临时隐藏 / 显示所选（不改动模型）",
                                                              "選択を一時的に隠す / 表示"), "hide"), doc.toggle_hidden, disabled=not targets),
        _button(shell, StateIcon.ISOLATE.pick(bool(state.hidden)), _hint(tr("Show only the selected", "只看所选", "選択のみ表示"), "isolate"),
                doc.solo, disabled=not targets),
        ft.TextButton(tr(f"Show all ({len(state.hidden)})", f"显示全部 ({len(state.hidden)})", f"すべて表示 ({len(state.hidden)})"),
                      disabled=not state.hidden, on_click=lambda _e: doc.show_all())])


def _row(shell, *, key: str, selected: bool, content: list[ft.Control], on_click, indent: int = 0) -> ft.Control:
    palette = palette_for(shell.page)
    return ft.Container(key=key, height=ROW, border_radius=Radius.CONTROL, on_click=lambda _e: on_click(),
                        padding=ft.Padding.only(left=Space.XS + indent), bgcolor=palette.primary_container if selected else None,
                        content=ft.Row(spacing=Space.XS, controls=content))


def _name(shell, text: str, *, selected: bool, dim: bool = False, tooltip: str | None = None) -> ft.Control:
    palette = palette_for(shell.page)
    color = palette.on_primary_container if selected else palette.disabled if dim else palette.on_surface
    return ft.Text(text, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.meta, color=color), tooltip=tooltip)


def _eye(doc, slot: str, hidden: bool) -> ft.Control:
    return ft.IconButton(icon=StateIcon.VISIBLE.pick(not hidden), icon_size=Size.ICON_SM, visual_density=ft.VisualDensity.COMPACT,
                         tooltip=tr("Only in the picture", "仅影响预览", "プレビューのみ"), on_click=lambda _e: doc.toggle_hidden([slot]))


@ft.component
def _List(rows: list[ft.Control], selected: int | None, reveal: int):
    """Rows of equal height; ``reveal`` changes when the selection was made elsewhere and should come into view."""
    view = ft.use_ref()

    async def scroll() -> None:
        if reveal and selected is not None and view.current is not None:
            try:
                await view.current.scroll_to(offset=max(0, (selected - 4) * ROW), duration=200)
            except RuntimeError:  # the page changed meanwhile
                pass

    ft.use_effect(scroll, [reveal])
    return ft.ListView(ref=view, expand=True, item_extent=ROW, controls=rows)


def _list(state, rows: list[ft.Control], selected: int | None) -> ft.Control:
    return ft.Row(expand=True, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[_List(rows, selected, state.reveal, key=use_shell().editor.state.task)])


def _index(items, wanted) -> int | None:
    return next((i for i, item in enumerate(items) if item == wanted), None)


def _numbers(controls: list[ft.Control]) -> ft.Control:
    return ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=controls)


# ── bones ────────────────────────────────────────────────────────────────────


def _tree_row(shell, doc, state, row: skeleton.Row) -> ft.Control:
    selected = (row.kind, row.name) == (state.kind, state.name)
    hidden = row.kind == SLOT and row.name in state.hidden
    palette = palette_for(shell.page)
    if row.parent:
        mark: ft.Control = ft.IconButton(icon=StateIcon.BRANCH.pick(row.name not in state.closed), icon_size=Size.ICON_SM, width=22, height=22, padding=0,
                                         on_click=lambda _e: doc.toggle_closed(row.name))
    else:
        mark = ft.Container(width=22)
    icon = ft.Icon(AppIcon.BONE if row.kind == BONE else AppIcon.PICTURE, size=14,
                   color=palette.on_primary_container if selected else palette.on_surface_variant)
    return _row(shell, key=f"{row.kind}:{row.name}", selected=selected, indent=min(row.depth, 10) * INDENT,
                on_click=lambda: doc.select(row.kind, row.name),
                content=[mark, icon, _name(shell, row.name, selected=selected, dim=hidden, tooltip=row.name),
                         *([_eye(doc, row.name, hidden)] if row.kind == SLOT else [])])


def _bone_details(shell, doc, state) -> list[ft.Control]:
    store = shell.editor
    bone = doc.session.bone(state.name)
    animation = store.state.animation
    keyed = {channel for name, channel in doc.tracks(animation) if name == state.name} if animation else set()
    labels = {"x": "X", "y": "Y", "rotation": tr("Rotation", "旋转", "回転"), "scaleX": tr("Scale X", "缩放 X", "拡大 X"),
              "scaleY": tr("Scale Y", "缩放 Y", "拡大 Y"), "shearX": tr("Shear X", "斜切 X", "せん断 X"),
              "shearY": tr("Shear Y", "斜切 Y", "せん断 Y"), "length": tr("Length", "长度", "長さ")}
    parts: list[ft.Control] = []
    if animation:
        parts += [
            note(shell, tr("Track on the timeline (• has keys)", "时间轴轨道（• 已有关键帧）", "タイムラインのトラック（• キーあり）")),
            ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=[
                ft.Chip(label=f"{channel_label(c)}{' •' if c in keyed else ''}", selected=c == state.channel, show_checkmark=False,
                        on_select=lambda _e, c=c: doc.set_channel(c)) for c in doc.channels])]
    parts.append(ft.ExpansionTile(
        title=ft.Text(tr("Setup pose of the bone", "骨骼初始变换", "ボーンのセットアップ"), style=text_style(TYPE.label)), dense=True, tile_padding=0,
        expanded=not animation, key=f"setup:{bool(animation)}", controls=[ft.Container(
            padding=ft.Padding.symmetric(vertical=Space.SM), content=_numbers([number_input(
                shell, labels[f], bone.get(f, 1 if f.startswith("scale") else 0), lambda v, f=f: doc.set_setup(f, v), width=84)
                for f in SETUP_FIELDS]))]))
    return parts


def _tracks(shell, doc) -> ft.Control:
    """Jump to anything the animation moves."""
    tracks = doc.tracks(shell.editor.state.animation)
    return ft.PopupMenuButton(icon=AppIcon.TRACK, disabled=not tracks, tooltip=tr("Go to a track with keys", "跳转到已有关键帧的轨道", "キーのあるトラックへ"), items=[
        ft.PopupMenuItem(content=f"{b}  ·  {channel_label(c)}", on_click=lambda _e, b=b, c=c: doc.select_track(b, c)) for b, c in tracks])


def _structure(shell, state) -> list[ft.Control]:
    doc = shell.editor.doc
    rows = skeleton.tree(doc.session.document, closed=state.closed, search=state.search)
    return [
        ft.Row(spacing=0, controls=[
            ft.Container(expand=True, content=text_input(
                shell, tr("Search bones and slots", "搜索骨骼与插槽", "ボーンとスロットを検索"), state.search, key="structure",
                on_change=lambda t: setattr(state, "search", t), prefix_icon=AppIcon.SEARCH)), _tracks(shell, doc)]),
        _visibility(shell, state),
        _list(state, [_tree_row(shell, doc, state, r) for r in rows], _index([(r.kind, r.name) for r in rows], (state.kind, state.name))),
        ft.Divider(height=1),
        ft.Text(state.name if state.kind != REGION else "", max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.body)),
        *(_bone_details(shell, doc, state) if state.kind == BONE else _slot_details(shell, doc, state) if state.kind == SLOT else [])]


# ── slots ────────────────────────────────────────────────────────────────────


def _slot_details(shell, doc, state) -> list[ft.Control]:
    store, slot = shell.editor, state.name
    now = doc.attachment(slot)
    known = doc.session.attachments(slot)
    keys = doc.slot_keys(slot)
    animated = bool(store.state.animation)
    nothing = tr("(nothing)", "（不显示）", "（なし）")
    parts: list[ft.Control] = [
        ft.Row(spacing=0, controls=[
            ft.Dropdown(key=f"attachment:{slot}:{now}", expand=True, dense=True, label=tr("Attachment", "附件", "アタッチメント"), value=now or " ",
                        menu_height=320, options=[ft.DropdownOption(key=" ", text=nothing), *(ft.DropdownOption(key=n, text=n) for n in known)],
                        on_select=lambda e: doc.set_attachment((e.control.value or "").strip() or None)),
            _button(shell, AppIcon.ADD_KEY, _hint(tr("Key it here", "在当前时间为附件打关键帧", "ここにキーを追加"), "key_slot"), doc.key_slot, disabled=not animated),
            _button(shell, AppIcon.UP, _hint(tr("Further to the front", "前移一层", "前面へ"), "raise_slot"), lambda: doc.move_slot(1)),
            _button(shell, AppIcon.DOWN, _hint(tr("Further to the back", "后移一层", "背面へ"), "lower_slot"), lambda: doc.move_slot(-1))]),
        note(shell, tr(f"Changes are keyed in {store.state.animation} at {store.time:.2f} s.", f"改动会记录为「{store.state.animation}」{store.time:.2f} 秒处的关键帧。",
                       f"変更は「{store.state.animation}」の {store.time:.2f} 秒のキーになります。") if animated else
             tr("Changes the setup pose.", "改动写入初始姿态。", "セットアップポーズを変更します。"))]
    if animated and keys:
        def chip(key: dict) -> ft.Control:
            seconds = float(key.get("time", 0))
            return ft.Chip(label=f"{seconds:.2f} s  {key.get('name') or nothing}", selected=abs(seconds - store.time) < 1e-3, show_checkmark=False,
                           on_select=lambda _e: _go(doc, store, seconds), on_delete=lambda _e: doc.delete_slot_key(seconds))

        parts.append(ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=[chip(k) for k in keys]))
    return parts


def _go(doc, store, seconds: float) -> None:
    store.seek(seconds)
    doc.state.view += 1


def _slots(shell, state) -> list[ft.Control]:
    doc = shell.editor.doc
    words = state.search.casefold().split()
    order = [s for s in reversed(doc.draw_order()) if all(w in s.casefold() for w in words)]
    hidden = set(state.hidden)

    def row(slot: str) -> ft.Control:
        selected = state.kind == SLOT and state.name == slot
        return _row(shell, key=f"slot:{slot}", selected=selected, on_click=lambda: doc.select(SLOT, slot), content=[
            _name(shell, slot, selected=selected, dim=slot in hidden),
            ft.Container(width=110, content=note(shell, doc.attachment(slot) or "—", lines=1)), _eye(doc, slot, slot in hidden)])

    return [
        text_input(shell, tr("Search slots", "搜索插槽", "スロットを検索"), state.search, key="slots",
                   on_change=lambda t: setattr(state, "search", t), prefix_icon=AppIcon.SEARCH),
        _visibility(shell, state),
        note(shell, tr("Front to back", "由前到后的绘制顺序", "前面から背面の順")),
        _list(state, [row(s) for s in order], _index(order, state.name) if state.kind == SLOT else None),
        ft.Divider(height=1),
        *([ft.Text(state.name, style=text_style(TYPE.body)), *_slot_details(shell, doc, state)] if state.kind == SLOT else
          [note(shell, tr("Select a slot to change its attachment and order.", "选择插槽以更换附件和调整顺序。", "スロットを選ぶと変更できます。"))])]


# ── the atlas ────────────────────────────────────────────────────────────────


@lru_cache(maxsize=1)
def _region_png(doc, key: str, _revision: int) -> bytes | None:
    region = doc.region()
    if region is None:
        return None
    image = doc.region_image(region)
    image.thumbnail((640, 320))
    data = io.BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def _atlas(shell, state) -> list[ft.Control]:
    store = shell.editor
    doc, atlas, run = store.doc, shell.editing.atlas, shell.page.run_task
    words = state.atlas_search.casefold().split()
    regions = [r for r in doc.session.atlas_regions() if all(w in r["name"].casefold() for w in words)]
    chosen = doc.region()
    busy = bool(store.state.busy)

    def row(region: dict) -> ft.Control:
        key = doc.region_key(region)
        selected = state.kind == REGION and state.name == key
        return _row(shell, key=f"region:{key}", selected=selected, on_click=lambda: doc.select(REGION, key), content=[
            _name(shell, region["name"], selected=selected, tooltip=region["name"]), note(shell, "{} × {}".format(*region["size"]), lines=1),
            ft.Container(width=Space.XS)])

    parts: list[ft.Control] = [
        note(shell, tr("Click the model or its atlas; the other shows the same part.", "点击模型或图集，另一边会标出同一部件。",
                       "モデルかアトラスをクリックすると、もう一方に同じ部分が示されます。")),
        text_input(shell, tr("Search regions", "搜索图集部件", "領域を検索"), state.atlas_search, key="regions",
                   on_change=lambda t: setattr(state, "atlas_search", t), prefix_icon=AppIcon.SEARCH),
        _visibility(shell, state),
        _list(state, [row(r) for r in regions], _index([doc.region_key(r) for r in regions], state.name) if state.kind == REGION else None),
        ft.Divider(height=1)]
    if chosen is not None:
        parts += [
            ft.Container(height=130, alignment=ft.Alignment.CENTER, bgcolor=palette_for(shell.page).lowest, border_radius=Radius.CONTROL,
                         padding=Space.XS, content=ft.Image(src=_region_png(doc, state.name, doc.session._revision), fit=ft.BoxFit.CONTAIN)),
            ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
                ft.OutlinedButton(tr("Replace…", "替换图片…", "差し替え…"), icon=AppIcon.PICTURE, on_click=lambda _e: run(atlas.replace, chosen)),
                ft.OutlinedButton(tr("Save PNG…", "导出 PNG…", "PNG を保存…"), icon=AppIcon.SAVE, on_click=lambda _e: run(atlas.save, chosen))])]
    parts += [
        note(shell, tr("The whole atlas as a PSD with one layer group per region:", "整张图集往返 PSD，每个部件一个图层组：", "アトラス全体を PSD で編集：")),
        ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
            ft.OutlinedButton(tr("Export PSD…", "导出 PSD…", "PSD を書き出す…"), icon=AppIcon.LAYERS, disabled=busy, on_click=lambda _e: run(atlas.export_psd)),
            ft.OutlinedButton(tr("Write PSD back…", "写回 PSD…", "PSD を読み込む…"), icon=AppIcon.WRITE_BACK, disabled=busy,
                              on_click=lambda _e: run(atlas.import_psd))])]
    return parts


# ── the panel ────────────────────────────────────────────────────────────────


@ft.component
def _Panel(doc):
    shell = use_shell()
    store = shell.editor
    state, _ = ft.use_state(doc.state)
    ft.use_state(store.state)
    if store.doc is not doc:  # just closed; the page is about to take this panel out
        return ft.Container()
    body = {MOTION: _structure, TEXTURES: _atlas, PARTS: _slots}[store.state.task](shell, state)
    parts: list[ft.Control] = [task_switch(shell)]
    if state.converted:
        parts.append(note(shell, tr(f"A copy converted from Spine {state.converted} to 3.8; check its motion.",
                                    f"由 Spine {state.converted} 转换为 3.8 的副本，请留意动作是否一致。",
                                    f"Spine {state.converted} から 3.8 に変換したコピーです。動きを確認してください。")))
    return ft.Column(expand=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[*parts, *body])


def spine_panel(shell) -> ft.Control:
    return _Panel(shell.editor.doc)
