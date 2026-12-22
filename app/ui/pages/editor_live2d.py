"""The editor's side panel and stage tools for Live2D."""
from __future__ import annotations

import io
from dataclasses import replace

import flet as ft

from ...i18n import tr
from ..components.form import hint as _hint
from ..components.form import note, number_input, text_input
from ..components.stage_bar import task_switch
from ..icons import AppIcon, StateIcon
from ..stores.app_state import use_shell
from ..stores.editor_live2d import BOX, MOVE, PICK
from ..stores.tasks import MOTION, PARTS, TEXTURES
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .editor_look import look_tab


def _button(shell, icon, tip: str, action, *, on: bool = False, disabled: bool = False) -> ft.IconButton:
    return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action(),
                         icon_color=palette_for(shell.page).primary if on and not disabled else None)


# ── below the stage ──────────────────────────────────────────────────────────


@ft.component
def _Tools(doc):
    shell = use_shell()
    state, _ = ft.use_state(doc.state)
    ft.use_state(shell.editor.state)
    dynamics = state.dynamics

    def flip(name: str) -> None:
        doc.set_dynamics(replace(dynamics, **{name: not getattr(dynamics, name)}))

    effects = [
        ft.PopupMenuItem(content=tr("Physics", "物理（头发、衣物摆动）", "物理演算"), checked=dynamics.physics, on_click=lambda _e: flip("physics")),
        ft.PopupMenuItem(content=tr("Blinking", "自动眨眼", "まばたき"), checked=dynamics.blink, on_click=lambda _e: flip("blink")),
        ft.PopupMenuItem(content=tr("Breathing", "呼吸", "呼吸"), checked=dynamics.breath, on_click=lambda _e: flip("breath"))]
    if state.expressions:
        effects += [ft.PopupMenuItem(), ft.PopupMenuItem(
            content=tr("No expression", "无表情", "表情なし"), checked=not dynamics.expression,
            on_click=lambda _e: doc.set_dynamics(replace(dynamics, expression="")))]
        effects += [ft.PopupMenuItem(content=e, checked=e == dynamics.expression,
                                     on_click=lambda _e, e=e: doc.set_dynamics(replace(dynamics, expression=e))) for e in state.expressions]
    picking = shell.editor.state.task != MOTION
    return ft.Row(tight=True, spacing=0, controls=[
        _button(shell, AppIcon.MOVE, _hint(tr("Move the view", "移动画面", "表示を移動"), "tool_move"), lambda: doc.set_tool(MOVE), on=state.tool == MOVE),
        _button(shell, AppIcon.PICK, _hint(tr("Select by clicking", "点选部件", "クリックで選択"), "tool_pick"), lambda: doc.set_tool(PICK), on=state.tool == PICK),
        _button(shell, AppIcon.BOX, _hint(tr("Select with a box", "框选部件", "矩形で選択"), "tool_box"), lambda: doc.set_tool(BOX), on=state.tool == BOX),
        _button(shell, StateIcon.ADDING.pick(state.adding), tr("Add to the selection", "累加选择", "選択に追加"), doc.toggle_adding,
                on=state.adding, disabled=not picking),
        ft.PopupMenuButton(icon=StateIcon.EFFECTS.pick(dynamics.active), items=effects,
                           icon_color=palette_for(shell.page).primary if dynamics.active else None,
                           tooltip=tr("Effects, not saved into the animation", "动态效果（只影响预览与导出）", "エフェクト（保存されません）")),
    ])


def live2d_tools(shell) -> list[ft.Control]:
    return [_Tools(shell.editor.doc)]


# ── parameters ───────────────────────────────────────────────────────────────


def _parameters(shell, state) -> list[ft.Control]:
    store = shell.editor
    doc = store.doc
    identifier = state.parameter
    value = doc.pose(store.state.animation, store.time).get(identifier)
    low, high = doc.limits.get(identifier, (0, 0))
    chips = [ft.Chip(label=tr("Keyed", "已打关键帧", "キーあり"), selected=state.only_keyed, show_checkmark=False,
                     on_select=lambda _e: doc.toggle_filter("only_keyed"))]
    if state.related:
        chips.append(ft.Chip(label=tr(f"Moves {state.picked}", f"影响 {state.picked}", f"{state.picked} を動かす"), selected=state.only_related,
                             show_checkmark=False, on_select=lambda _e: doc.toggle_filter("only_related")))
    return [
        text_input(shell, tr("Search parameters", "搜索参数", "パラメータを検索"), state.search, on_change=doc.search_parameters,
                   prefix_icon=AppIcon.SEARCH, key="parameters"),
        ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.XS, controls=chips),
        ft.Row(expand=True, controls=[doc.parameters]),
        ft.Divider(height=1),
        ft.Row(spacing=Space.SM, controls=[
            ft.Column(expand=True, tight=True, spacing=0, controls=[
                ft.Text(doc.names.get(identifier, ""), style=text_style(TYPE.body), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                note(shell, f"{identifier}  {low:g} … {high:g}", lines=1)]),
            number_input(shell, tr("Value", "数值", "値"), value, lambda v: doc.set_parameter(identifier, v), width=88),
            _button(shell, AppIcon.REPLAY, tr("Forget the values set by hand", "清除手动调节的数值", "手動の値を消す"), doc.reset_parameters,
                    disabled=not doc.session.parameter_overrides)]),
        note(shell, tr("Click the model to find what moves a part of it.", "点击模型可定位驱动该部件的参数。",
                       "モデルをクリックすると、その部分を動かすパラメータが見つかります。")),
    ]


# ── ArtMeshes ────────────────────────────────────────────────────────────────


def _named(shell, doc) -> ft.Control:
    editing, run = shell.editing, shell.page.run_task
    sets = doc.session.named_selections()
    known = {d["id"] for d in doc.drawables}

    def load(name: str) -> None:
        missing = [i for i in sets[name] if i not in known]
        doc.select(i for i in sets[name] if i in known)
        if missing:
            shell.notify("warning", tr("Some ArtMeshes are missing", "部分部件不存在", "一部のメッシュがありません"), ", ".join(missing[:8]))

    items = [ft.PopupMenuItem(content=f"{name}  ({len(ids)})", on_click=lambda _e, n=name: load(n)) for name, ids in sets.items()]
    items += [ft.PopupMenuItem()] if items else []
    items.append(ft.PopupMenuItem(content=_hint(tr("Save the selection…", "保存当前选区…", "選択を保存…"), "save_selection"),
                                  disabled=not doc.state.selection, on_click=lambda _e: run(editing.name_selection)))
    current = next((n for n, ids in sets.items() if set(ids) == set(doc.state.selection)), "")
    for name in sets:
        if name == current:
            items += [ft.PopupMenuItem(content=tr(f"Rename “{name}”…", f"重命名「{name}」…", f"「{name}」の名前を変更…"),
                                       on_click=lambda _e, n=name: run(editing.rename_selection, n)),
                      ft.PopupMenuItem(content=tr(f"Delete “{name}”", f"删除「{name}」", f"「{name}」を削除"),
                                       on_click=lambda _e, n=name: shell.editor.edit(doc.session.delete_named_selection, n))]
        elif doc.state.selection:
            items.append(ft.PopupMenuItem(content=tr(f"Replace “{name}”", f"用当前选区更新「{name}」", f"「{name}」を更新"),
                                          on_click=lambda _e, n=name: shell.editor.edit(
                                              doc.session.save_named_selection, n, doc.state.selection, replace=True)))
    return ft.PopupMenuButton(tooltip=tr("Saved selections", "命名选区", "保存した選択"), items=items, content=ft.Container(
        padding=Space.SM, content=ft.Row(tight=True, spacing=Space.XS, controls=[
            ft.Text(current or tr("Selections", "命名选区", "選択"), style=text_style(TYPE.label))])))


def _mesh_row(shell, doc, drawable: dict, hidden: set[str], chosen: set[str], sharing: set[str]) -> ft.Control:
    identifier = drawable["id"]
    palette = palette_for(shell.page)
    on, off = identifier in chosen, identifier in hidden
    color = palette.on_primary_container if on else palette.disabled if off else palette.on_surface
    opacity = doc.opacity(identifier)
    return ft.Container(
        key=f"mesh:{identifier}", height=32, border_radius=Radius.CONTROL, padding=ft.Padding.only(left=Space.XS),
        bgcolor=palette.primary_container if on else palette.warning.bg if identifier in sharing else None,
        on_click=lambda _e: doc.toggle_selected(identifier) if doc.state.adding else doc.select([identifier]),
        content=ft.Row(spacing=Space.XS, controls=[
            ft.Checkbox(value=on, on_change=lambda _e: doc.toggle_selected(identifier), visual_density=ft.VisualDensity.COMPACT),
            ft.Text(identifier, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.meta, color=color),
                    tooltip=f"{drawable.get('parent_part_id') or ''}  ·  #{drawable['texture_index']}"),
            ft.Text(f"{opacity:.0%}" if opacity != 1 else "", style=text_style(TYPE.badge, color=palette.on_surface_variant)),
            ft.IconButton(icon=StateIcon.VISIBLE.pick(not off), icon_size=Size.ICON_SM, visual_density=ft.VisualDensity.COMPACT,
                          tooltip=tr("Show or hide", "显示 / 隐藏", "表示 / 非表示"), on_click=lambda _e: doc.toggle_visible([identifier]))]))


def _texture_piece(doc) -> bytes | None:
    """The first selected ArtMesh's part of its texture."""
    drawable = next((d for d in doc.drawables if doc.state.selection and d["id"] == doc.state.selection[0]), None)
    image = doc.session.local_artmesh_image(drawable, max_size=(480, 240)) if drawable else None
    if image is None:
        return None
    data = io.BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def _group_opacity(shell, doc) -> ft.Control:
    """The Parts the model's author made, which hold several ArtMeshes."""
    def row(part: dict) -> ft.Control:
        identifier = part["id"]
        value = float(doc.session.part_overrides.get(identifier, part.get("opacity", 1)))
        members = [d["id"] for d in doc.drawables if d.get("parent_part_id") == identifier]
        return ft.Row(key=f"part:{identifier}:{value:.2f}", spacing=Space.XS, height=34, controls=[
            ft.TextButton(content=ft.Text(identifier, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.meta)),
                          width=130, tooltip=tr(f"Select its {len(members)} ArtMeshes", f"选中其中 {len(members)} 个部件",
                                                f"{len(members)} 個のメッシュを選択"), on_click=lambda _e: doc.select(members)),
            ft.Slider(min=0, max=1, value=value, expand=True, padding=0, height=22,
                      on_change_end=lambda e: doc.set_part_opacity(identifier, round(e.control.value, 2))),
            ft.Text(f"{value:.0%}", width=36, text_align=ft.TextAlign.RIGHT, style=text_style(TYPE.meta))])

    return ft.ExpansionTile(title=ft.Text(tr("Part groups", "部件组（Part）", "パーツ"), style=text_style(TYPE.label)), dense=True,
                            tile_padding=0, controls=[ft.Container(height=170, content=ft.ListView([row(p) for p in doc.parts], expand=True))])


def sharing_notes(shell, doc, state) -> list[ft.Control]:
    """What painting the selected ArtMeshes would change as well."""
    if not state.shared or not state.selection:
        return []
    if state.sharing is None:
        return [note(shell, tr("Checking the texture…", "正在检查共享 UV…", "テクスチャを確認中…"))]
    if not state.sharing:
        return [note(shell, tr("No other ArtMesh uses these pixels.", "没有与未选部件共享的贴图像素。", "他のメッシュとの共有はありません。"))]
    return [ft.Row(controls=[
        ft.Container(expand=True, content=note(shell, tr(
            f"{len(state.sharing)} others use the same pixels (dashed)", f"另有 {len(state.sharing)} 个部件共享像素（橙色）",
            f"他に {len(state.sharing)} 個が同じ画素を使用（橙色）"))),
        ft.TextButton(tr("Add them", "加入选区", "選択に追加"), on_click=lambda _e: doc.include_shared())])]


def _texture_task(shell, state) -> list[ft.Control]:
    doc = shell.editor.doc
    count = len(state.selection)
    head = ft.Row(spacing=0, controls=[
        ft.Container(expand=True, content=note(shell, tr(f"{count} parts selected", f"已选 {count} 个部件", f"{count} 個を選択中") if count else tr(
            "Click the model or its texture; the other shows the same part.", "点击模型或贴图，另一边会标出同一部件。",
            "モデルかテクスチャをクリックすると、もう一方に同じ部分が示されます。"))),
        _button(shell, AppIcon.SHARED, _hint(tr("Find ArtMeshes on the same texture pixels", "共享 UV 检查", "同じ画素を使うメッシュ"), "shared"),
                doc.toggle_shared, on=state.shared),
        ft.TextButton(tr("Clear", "清空", "解除"), disabled=not count, on_click=lambda _e: doc.select(()))])
    return [head, *sharing_notes(shell, doc, state), *look_tab(shell, state)]


def _parts(shell, state) -> list[ft.Control]:
    doc = shell.editor.doc
    hidden, chosen, sharing = set(doc.hidden()), set(state.selection), set(state.sharing or ())
    words = state.part_search.casefold().split()
    shown = [d for d in doc.drawables if all(w in f"{d['id']} {d.get('parent_part_id') or ''}".casefold() for w in words)]
    nothing = not state.selection
    tools = ft.Row(spacing=0, wrap=True, run_spacing=0, controls=[
        _button(shell, StateIcon.VISIBLE.pick(bool(nothing) or not hidden.issuperset(chosen)),
                _hint(tr("Hide or show the selected", "隐藏 / 显示所选", "選択を隠す / 表示"), "hide"),
                lambda: doc.toggle_visible(state.selection), disabled=nothing),
        _button(shell, StateIcon.ISOLATE.pick(state.isolated), _hint(tr("Show only the selected", "只看所选", "選択のみ表示"), "isolate"),
                doc.toggle_isolated, on=state.isolated),
        ft.TextButton(tr(f"Show all ({len(hidden)})", f"显示全部 ({len(hidden)})", f"すべて表示 ({len(hidden)})"),
                      disabled=not hidden and not doc._hidden_before, on_click=lambda _e: doc.toggle_all_visible()),
        _button(shell, AppIcon.UNDO, _hint(tr("Undo the selection", "撤销选择", "選択を戻す"), "undo_selection"), doc.undo_selection,
                disabled=not doc.selections.past),
        _button(shell, AppIcon.REDO, _hint(tr("Redo the selection", "重做选择", "選択をやり直す"), "redo_selection"), doc.redo_selection,
                disabled=not doc.selections.future),
        _button(shell, AppIcon.SHARED, _hint(tr("Find ArtMeshes on the same texture pixels", "共享 UV 检查", "同じ画素を使うメッシュ"), "shared"),
                doc.toggle_shared, on=state.shared),
        _named(shell, doc)])
    count = len(state.selection)
    parts: list[ft.Control] = [
        text_input(shell, tr("Search ArtMeshes", "搜索部件", "メッシュを検索"), state.part_search, key="meshes",
                   on_change=lambda t: setattr(state, "part_search", t), prefix_icon=AppIcon.SEARCH),
        tools,
        ft.Row(controls=[
            ft.Container(expand=True, content=note(shell, tr(f"{count} of {len(doc.drawables)} selected", f"已选 {count} / {len(doc.drawables)}",
                                                             f"{count} / {len(doc.drawables)} 選択中"))),
            ft.TextButton(tr("Select these", "全选列表", "一覧を選択"), on_click=lambda _e: doc.select(d["id"] for d in shown)),
            _button(shell, AppIcon.LAYERS, tr("Export the selected as a PSD", "将所选导出为 PSD", "選択を PSD に書き出す"),
                    lambda: shell.editing.look.export_psd(selected=True), disabled=nothing),
            ft.TextButton(tr("Clear", "清空", "解除"), disabled=nothing, on_click=lambda _e: doc.select(()))]),
    ]
    parts += sharing_notes(shell, doc, state)
    parts.append(ft.ListView(expand=True, spacing=1, item_extent=33, controls=[_mesh_row(shell, doc, d, hidden, chosen, sharing) for d in shown]))
    if not nothing:
        opacity = doc.opacity(state.selection[0])
        parts.append(ft.Row(key=f"opacity:{state.selection[0]}:{opacity:.2f}", controls=[
            ft.Text(tr("Opacity", "不透明度", "不透明度"), style=text_style(TYPE.meta)),
            ft.Slider(min=0, max=1, value=opacity, expand=True, padding=0, height=24,
                      on_change_end=lambda e: doc.set_opacity(round(e.control.value, 2))),
            ft.Text(f"{opacity:.0%}", width=40, text_align=ft.TextAlign.RIGHT, style=text_style(TYPE.meta))]))
        if (piece := _texture_piece(doc)) is not None:
            parts.append(ft.Container(height=96, alignment=ft.Alignment.CENTER, bgcolor=palette_for(shell.page).lowest,
                                      border_radius=Radius.CONTROL, content=ft.Image(src=piece, fit=ft.BoxFit.CONTAIN)))
    parts.append(_group_opacity(shell, doc))
    return parts


# ── the panel ────────────────────────────────────────────────────────────────


@ft.component
def _Panel(doc):
    shell = use_shell()
    store = shell.editor
    state, _ = ft.use_state(doc.state)
    ft.use_state(store.state)
    ft.use_state(doc.look.state)
    if store.doc is not doc:  # just closed; the page is about to take this panel out
        return ft.Container()
    task = store.state.task
    body = {MOTION: _parameters, TEXTURES: _texture_task, PARTS: _parts}[task](shell, state)
    return ft.Column(expand=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[task_switch(shell), *body])


def live2d_panel(shell) -> ft.Control:
    return _Panel(shell.editor.doc)
