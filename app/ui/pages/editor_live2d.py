"""The editor's side panel and stage tools for Live2D."""
from __future__ import annotations

import asyncio
import io
from dataclasses import replace

import flet as ft

from ...i18n import tr
from ...studio.live2d_pose import MODEL_DEFAULTS
from ..components.bake_dialog import show_bake
from ..components.expression_dialog import show_expression
from ..components.form import hint as _hint
from ..components.form import note, number_input, text_input
from ..components.layer_dialog import show_layers
from ..components.live_colors import show_colors
from ..components.live_mix_dialog import show_live_mix
from ..components.live_setup_dialog import show_setup
from ..components.physics_dialog import show_physics
from ..components.stage_bar import inspector, task_switch
from ..icons import AppIcon, StateIcon
from ..stores.app_state import use_shell
from ..stores.editor_live2d import BOX, MOVE, PICK, POSE, VALUES_EVERY, model_label
from ..stores.tasks import MOTION, PARTS, TEXTURES
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .editor_look import look_tab


def _button(shell, icon, tip: str, action, *, on: bool = False, disabled: bool = False) -> ft.IconButton:
    return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action(),
                         icon_color=palette_for(shell.page).primary if on and not disabled else None)


# ── below the stage ──────────────────────────────────────────────────────────


@ft.component
def _Tools(doc, narrow):
    shell = use_shell()
    state, _ = ft.use_state(doc.state)
    ft.use_state(shell.editor.state)
    dynamics = state.dynamics

    def flip(name: str) -> None:
        doc.set_dynamics(replace(dynamics, **{name: not getattr(dynamics, name)}))

    effects = [
        ft.PopupMenuItem(icon=AppIcon.PAINT, content=tr("Live2D colors…", "Live2D 调色…", "Live2D の配色…"),
                         on_click=lambda _e: show_colors(shell, editor=True)),
        ft.PopupMenuItem(content=tr("Groups and interaction…", "模型联动与交互…", "連動と当たり判定…"), icon=AppIcon.CONSTRAINT,
                         on_click=lambda _e: show_setup(shell, "HitAreas" if shell.editor.state.task != MOTION else "EyeBlink")),
        ft.PopupMenuItem(content=tr("Expression editor…", "表情编辑器…", "表情エディター…"), icon=AppIcon.EDIT,
                         on_click=lambda _e: show_expression(shell)),
        ft.PopupMenuItem(content=tr("Mirror", "水平镜像", "左右反転"), checked=state.mirrored, on_click=lambda _e: doc.set_mirrored(not state.mirrored)),
        ft.PopupMenuItem(content=tr("Physics editor…", "物理编辑器…", "物理演算エディター…"), icon=AppIcon.MIXER,
                         disabled=not doc.limits, on_click=lambda _e: show_physics(shell)),
        ft.PopupMenuItem(content=tr("Physics", "物理（头发、衣物摆动）", "物理演算"), checked=dynamics.physics, on_click=lambda _e: flip("physics")),
        ft.PopupMenuItem(content=tr("Blinking", "自动眨眼", "まばたき"), checked=dynamics.blink, on_click=lambda _e: flip("blink")),
        ft.PopupMenuItem(content=tr("Breathing", "呼吸", "呼吸"), checked=dynamics.breath, on_click=lambda _e: flip("breath"))]
    if reset := shell.editor.dynamics_reset():
        effects.append(ft.PopupMenuItem(icon=AppIcon.REPLAY, key="reset-dynamics",
                                        content=tr("Reset physics and breath", "重置物理与呼吸", "物理と呼吸をリセット"),
                                        on_click=lambda _e: reset()))
    effects.append(ft.PopupMenuItem(icon=AppIcon.MIXER, disabled=not doc.limits, on_click=lambda _e: show_live_mix(shell),
                                    content=tr("Live2D motion mixer…", "Live2D 动作混合…", "Live2D モーション合成…")))
    effects.append(ft.PopupMenuItem(icon=AppIcon.COPY, content=tr("Bake effects…", "烘焙效果…", "効果をベイク…"),
                                    disabled=not shell.editor.duration, on_click=lambda _e: show_bake(shell)))
    effects.append(ft.PopupMenuItem(icon=AppIcon.TRACK, content=tr("Model tracks", "模型联动轨道", "モデルトラック"),
                                    on_click=lambda _e: doc.select_model_track()))
    if doc.parts:
        effects.append(ft.PopupMenuItem(icon=AppIcon.LAYERS, content=tr("Part opacity tracks", "部件透明度轨道", "パーツ不透明度トラック"),
                                        on_click=lambda _e: doc.select_part_track()))
    if state.expressions:
        effects += [ft.PopupMenuItem(), ft.PopupMenuItem(icon=AppIcon.LAYERS,
            content=tr("Layer expressions…", "组合表情…", "表情の合成…"), on_click=lambda _e: show_layers(shell, editor=True)),
            ft.PopupMenuItem(content=tr("No expression", "无表情", "表情なし"), checked=not dynamics.expression,
            on_click=lambda _e: doc.set_dynamics(replace(dynamics, expression="")))]
        effects += [ft.PopupMenuItem(content=e, checked=e == dynamics.expression,
                                     on_click=lambda _e, e=e: doc.set_dynamics(replace(dynamics, expression=e))) for e in state.expressions]
    picking = shell.editor.state.task != MOTION
    modes = {"local": tr("Prefer local movement", "优先局部动作", "局所変形を優先"),
             "wide": tr("Largest movement", "优先大幅动作", "大きな動きを優先"),
             "single": tr("Selected parameter only", "只调整所选参数", "選択パラメータのみ")}
    grip = tr("Pose by dragging the model", "直接拖动模型摆姿", "モデルをドラッグしてポーズ")
    controls = []
    if doc.session._core_model:
        controls.append(ft.IconButton(key="pose-grab", icon=AppIcon.POSE, tooltip=grip,
                        icon_color=palette_for(shell.page).primary if state.tool == POSE else None,
                        on_click=lambda _e: doc.set_tool(MOVE if state.tool == POSE else POSE)))
        if state.tool == POSE:
            controls.append(ft.PopupMenuButton(icon=AppIcon.MIXER, tooltip=tr("Pose options", "摆姿选项", "ポーズ設定"),
                items=[*(ft.PopupMenuItem(content=v, checked=state.pose_mode == k,
                                          on_click=lambda _e, mode=k: setattr(state, "pose_mode", mode)) for k, v in modes.items()),
                       ft.PopupMenuItem(), ft.PopupMenuItem(content=tr("Key on release", "松手时自动打帧", "放すとキーを追加"),
                           checked=state.auto_key, on_click=lambda _e: setattr(state, "auto_key", not state.auto_key))]))
    pointer = {
        MOVE: (AppIcon.MOVE, _hint(tr("Move the view", "移动画面", "表示を移動"), "tool_move")),
        PICK: (AppIcon.PICK, _hint(tr("Select by clicking", "点选部件", "クリックで選択"), "tool_pick")),
        BOX: (AppIcon.BOX, _hint(tr("Select with a box", "框选部件", "矩形で選択"), "tool_box"))}
    add = tr("Add to the selection", "累加选择", "選択に追加")
    if narrow:
        select = [ft.PopupMenuButton(icon=pointer.get(state.tool, pointer[MOVE])[0], tooltip=tr("Move or select", "移动与选择", "移動・選択"),
                     icon_color=palette_for(shell.page).primary if state.tool != POSE else None, items=[
            *(ft.PopupMenuItem(content=label, checked=state.tool == mode, icon=icon, on_click=lambda _e, m=mode: doc.set_tool(m))
              for mode, (icon, label) in pointer.items()),
            ft.PopupMenuItem(content=add, checked=state.adding, disabled=not picking, on_click=lambda _e: doc.toggle_adding())]),
            *controls]
    else:
        buttons = [_button(shell, icon, label, lambda m=mode: doc.set_tool(m), on=state.tool == mode)
                   for mode, (icon, label) in pointer.items()]
        select = [buttons[0], *controls, *buttons[1:], _button(shell, StateIcon.ADDING.pick(state.adding), add,
                    doc.toggle_adding, on=state.adding, disabled=not picking)]
    return ft.Row(tight=True, spacing=0, controls=[
        *select,
        ft.PopupMenuButton(icon=StateIcon.EFFECTS.pick(dynamics.active), items=effects,
                           icon_color=palette_for(shell.page).primary if dynamics.active else None,
                           tooltip=tr("Model settings and effects", "模型设置与动态效果", "モデル設定とエフェクト")),
    ])


def live2d_tools(shell, narrow=False) -> list[ft.Control]:
    return [_Tools(shell.editor.doc, narrow)]


# ── parameters ───────────────────────────────────────────────────────────────


@ft.component
def _RenderedValue(doc, identifier: str):
    """Show the result of the effects without rebuilding the field being edited."""
    shell = use_shell()
    reading, set_reading = ft.use_state(None)

    async def follow():
        last = None
        while shell.editor.doc is doc and doc.state.parameter == identifier:
            player = doc.player
            values = player.state.get("values") if player is not None else None
            number = (values or {}).get(identifier)
            text = f"{number:.2f}" if number is not None else ""
            if text != last:
                set_reading((identifier, text))
                last = text
            await asyncio.sleep(VALUES_EVERY)

    ft.use_effect(follow, [doc, identifier])
    if not reading or reading[0] != identifier or not reading[1]:
        return ft.Container()
    label = tr("Shown", "画面", "表示値")
    return ft.Text(f"{label} {reading[1]}", key=f"rendered:{identifier}", max_lines=1,
                   tooltip=tr("After expressions and effects. Keys store the base value.",
                              "这是叠加表情和动态效果后的数值。打帧保存基础值。",
                              "表情とエフェクト適用後の値です。キーには基本値を記録します。"),
                   style=text_style(TYPE.meta, color=palette_for(shell.page).primary))


@ft.component
def _Number(doc, identifier: str, playing: bool):
    shell = use_shell()
    readout, _ = ft.use_state(doc.readout)
    if shell.editor.doc is not doc:
        return ft.Container()
    def apply(value):
        low, high = doc.limits[identifier]
        if low <= value <= high:
            doc.set_parameter(identifier, value)
        else:
            shell.editor.refused(tr(f"Enter a value from {low:g} to {high:g}.", f"请输入 {low:g} 至 {high:g} 之间的数值。",
                                    f"{low:g} から {high:g} の値を入力してください。"))

    label = tr("Base", "基础值", "基本値") if doc.state.dynamics.active else tr("Value", "数值", "値")
    return number_input(shell, label, readout.value, apply, width=88, disabled=playing or not identifier)


@ft.component
def _TrackValue(doc, identifier, enabled, model):
    shell = use_shell()
    readout, _ = ft.use_state(doc.readout)
    if shell.editor.doc is not doc or (doc.state.model_track if model else doc.state.part_track) != identifier:
        return ft.Container()
    value = min(1., max(0., readout.value))
    write = doc.key_model if model else doc.key_part
    label = tr("Value", "数值", "値") if model else tr("Opacity", "不透明度", "不透明度")

    def preview(e):
        if shell.editor.doc is doc and (doc.state.model_track if model else doc.state.part_track) == identifier:
            shell.editor._preview_key({"time": shell.editor.time, "value": round(e.control.value, 2)})

    return ft.Row(spacing=Space.SM, controls=[
        ft.Slider(key="track-preview", min=0, max=1, value=value, divisions=100, expand=True, padding=0, disabled=not enabled,
                  on_change=preview, on_change_end=lambda e: write(round(e.control.value, 2))),
        number_input(shell, label, value, write, disabled=not enabled, width=92)])


def _effect_tracks(shell, doc, state):
    store = shell.editor
    animated = bool(store.state.animation)
    model = bool(state.model_track)
    selected = state.model_track or state.part_track
    model_keys = set(doc.keyed_models(store.state.animation))
    grouped = {name for group in doc._groups for name, _ in group}
    keyed = set(doc.keyed_parts(store.state.animation))
    words = state.track_search.casefold().split()
    palette = palette_for(shell.page)

    def line(identifier):
        return ft.Container(key=f"parttrack:{identifier}", border_radius=Radius.CONTROL,
                            bgcolor=palette.primary_container if identifier == state.part_track else None,
                            padding=Space.SM, on_click=lambda _e: doc.select_part_track(identifier), content=ft.Row(controls=[
            ft.Icon(AppIcon.TRACK if identifier in keyed else AppIcon.LAYERS, size=Size.ICON_SM,
                    color=palette.primary if identifier in keyed else palette.on_surface_variant),
            ft.Text(identifier, tooltip=identifier, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True,
                    style=text_style(TYPE.label)),
            *([note(shell, "Pose")] if identifier in grouped else [])]))

    def effect(identifier):
        return ft.Container(key=f"modeltrack:{identifier}", border_radius=Radius.CONTROL, padding=Space.SM,
                            bgcolor=palette.primary_container if identifier == state.model_track else None,
                            on_click=lambda _e: doc.select_model_track(identifier), content=ft.Row(controls=[
            ft.Icon(AppIcon.TRACK, size=Size.ICON_SM, color=palette.primary if identifier in model_keys else palette.on_surface_variant),
            ft.Text(model_label(identifier), expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label)),
            note(shell, identifier)]))

    guide = (tr("Switch the entire pose group at this frame.", "在这一帧同步切换姿势组里的所有成员。", "このフレームでポーズグループ全体を切り替えます。")
             if selected in grouped else tr("Moving the slider writes a key and releases the part override.",
                                            "调整滑杆会写入关键帧，并释放此部件的手动覆盖。", "スライダーでキーを追加し、手動設定を解除します。"))
    features = [effect(name) for name in MODEL_DEFAULTS if all(w in f"{name} {model_label(name)}".casefold() for w in words)]
    parts = [line(p["id"]) for p in doc.parts if all(w in p["id"].casefold() for w in words)]
    if model:
        members = doc.session.effect_groups.get(selected, ())
        guide = (tr("Fades the entire model. Drag to preview and release to key.", "整幅模型同时淡入淡出。拖动预览，松开打帧。",
                    "モデル全体をフェードします。ドラッグで確認し、離してキーを設定します。") if selected == "Opacity" else
                 tr("Drives ", "联动参数 ", "連動先 ") + " · ".join(members) if members else
                 tr("This model has no matching parameters.", "当前模型没有对应的联动参数。", "対応するパラメータがありません。"))
    return [
        ft.Row(controls=[_button(shell, AppIcon.BACK, tr("Parameter tracks", "返回参数轨道", "パラメータへ"),
                                 lambda: doc.select_parameter(state.parameter)),
                         text_input(shell, tr("Model and parts", "模型与部件", "モデルとパーツ"), state.track_search,
                                    key="part_tracks", expand=True, on_change=lambda text: setattr(state, "track_search", text))]),
        ft.ListView(expand=True, spacing=1, controls=[*features, *([ft.Divider(height=8)] if features and parts else []), *parts]),
        ft.Row(controls=[
            ft.Text(model_label(selected) if model else selected, expand=True, style=text_style(TYPE.label), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            *([ft.TextButton(tr("Switch to this", "切换到此部件", "ここに切り替える"), disabled=not animated,
                             on_click=lambda _e: doc.key_part(1., group=True))] if not model and selected in grouped else []),
            _button(shell, AppIcon.ADD_KEY, tr("Key this track", "为当前轨道打帧", "このトラックにキーを追加"),
                    store.add_key, disabled=not animated)]),
        _TrackValue(doc, selected, animated and not store.state.playing, model),
        note(shell, guide if animated else tr("Choose a motion first.", "请先选择动作。", "モーションを選んでください。"), lines=2)]


def _parameters(shell, state) -> list[ft.Control]:
    store = shell.editor
    doc = store.doc
    if state.part_track or state.model_track:
        return _effect_tracks(shell, doc, state)
    identifier = state.parameter
    low, high = doc.limits.get(identifier, (0, 0))
    view = shell.state.layout
    compact = view.small_inspector
    search = text_input(shell, tr("Search parameters", "搜索参数", "パラメータを検索"), state.search, on_change=doc.search_parameters,
                        prefix_icon=AppIcon.SEARCH, key="parameters")
    filters = {"only_keyed": tr("Keyed", "已打帧", "キーあり")}
    if state.manual_count:
        filters["only_manual"] = tr("Manual", "手调", "手動")
    if state.related:
        filters["only_related"] = tr(f"Moves {state.picked}", f"影响 {state.picked}", f"{state.picked} を動かす")
    if compact:
        active = any(getattr(state, key) for key in filters)
        chips = [ft.PopupMenuButton(
            icon=StateIcon.ISOLATE.pick(active), icon_color=palette_for(shell.page).primary if active else None,
            tooltip=tr("Filter parameters", "筛选参数", "パラメータの絞り込み"),
            items=[ft.PopupMenuItem(content=label, checked=getattr(state, key), on_click=lambda _e, key=key: doc.toggle_filter(key))
                   for key, label in filters.items()])]
    else:
        chips = [ft.Chip(label=label, selected=getattr(state, key), show_checkmark=False,
                         on_select=lambda _e, key=key: doc.toggle_filter(key)) for key, label in filters.items()]
    chips.append(_button(shell, AppIcon.LAYERS, tr("Model and part tracks", "模型与部件轨道", "モデルとパーツのトラック"), doc.select_model_track))
    if state.manual_count and store.state.animation:
        count = state.manual_count
        chips.append(ft.TextButton(
            tr(f"Key all ({count})", f"全部打帧（{count}）", f"すべてキーに（{count}）"), icon=AppIcon.ADD_KEY,
            tooltip=_hint(tr("Key all manual values here", "为当前全部手调参数添加关键帧", "手動の値をすべてキーにする"), "key_manual"),
            on_click=lambda _e: doc.key_manual()))
    hint = tr("Click the model to find what moves a part of it.", "点击模型可定位驱动该部件的参数。",
              "モデルをクリックすると、その部分を動かすパラメータが見つかります。")
    if state.tool == POSE:
        hint = tr("Drag a visible point. Only parameters that move it can be adjusted.",
                  "拖动画面上的可见部位，只会调整能移动它的参数。", "表示中の部位をドラッグし、動きに関係する値を調整します。")
        if state.auto_key and store.state.animation:
            hint = tr("Auto key is on. Releasing the pointer writes the changed parameters.",
                      "已启用自动打帧，松手后会为改动的参数写入关键帧。", "変更した値をドラッグ終了時にキーにします。")
    heading = [ft.Text(doc.names.get(identifier, ""), expand=True, style=text_style(TYPE.body),
                       max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]
    if identifier and state.dynamics.active and (view.side_panel or shell.state.panel_open):
        heading.append(_RenderedValue(doc, identifier))
    return [
        search,
        ft.Row(wrap=not compact, scroll=ft.ScrollMode.AUTO if compact else None, spacing=Space.SM, run_spacing=Space.XS, controls=chips),
        ft.Row(expand=True, controls=[doc.parameters]),
        ft.Divider(height=1),
        ft.Row(spacing=Space.SM, controls=[
            ft.Column(expand=True, tight=True, spacing=0, controls=[
                ft.Row(spacing=Space.XS, controls=heading),
                note(shell, f"{identifier}  {low:g} … {high:g}", lines=1)]),
            _Number(doc, identifier, store.state.playing),
            ft.PopupMenuButton(icon=AppIcon.REPLAY, tooltip=tr("Release manual values", "释放手调参数", "手動の値を解除"),
                               disabled=not (doc.session.parameter_overrides or state.manual_count), items=[
                ft.PopupMenuItem(content=tr("Release this parameter", "释放当前参数", "このパラメータを解除"),
                                 disabled=identifier not in doc.active_values(), on_click=lambda _e: doc.release_parameter(identifier)),
                ft.PopupMenuItem(content=tr("Clear all manual values", "清除全部手调参数", "手動の値をすべて消す"),
                                 on_click=lambda _e: doc.reset_parameters())])]),
        *([] if compact else [note(shell, hint)]),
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
            ft.Text(f"{value:.0%}", width=36, text_align=ft.TextAlign.RIGHT, style=text_style(TYPE.meta)),
            _button(shell, AppIcon.TRACK, tr("Animate part opacity", "编辑部件透明度轨道", "不透明度トラックを編集"),
                    lambda: doc.select_part_track(identifier))])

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
        _button(shell, AppIcon.PAINT, tr("Live2D colors", "Live2D 调色", "Live2D の配色"), lambda: show_colors(shell, editor=True)),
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
    return inspector(shell, [task_switch(shell), *body])


def live2d_panel(shell) -> ft.Control:
    return _Panel(shell.editor.doc)
