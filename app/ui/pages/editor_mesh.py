"""Spine attachment deformation, shared by the hierarchy and slots panels."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..components.form import hint, note, number_input
from ..components.mesh_dialog import show_weights
from ..icons import AppIcon
from ..theme import text_style
from ..tokens import TYPE, Space


def selection_bar(shell, tool):
    state, surface = tool.state, tool.surface
    count = len(surface.vertices)
    return ft.Row(scroll=ft.ScrollMode.AUTO, spacing=0, controls=[
        ft.Chip(label=tr("Multi", "多选", "複数"), selected=state.multi, key="mesh-multi",
                on_select=lambda _e: setattr(state, "multi", not state.multi)),
        ft.IconButton(icon=AppIcon.BOX, tooltip=tr("Select all", "全选", "すべて選択"),
                      on_click=lambda _e: tool.select(range(count))),
        ft.IconButton(icon=AppIcon.MESH, tooltip=tr("Grow selection", "扩展到相邻顶点", "隣接頂点を追加"),
                      disabled=not state.vertices, on_click=lambda _e: tool.select(surface.adjacent(state.vertices))),
        ft.IconButton(icon=AppIcon.CLEAR, tooltip=tr("Deselect", "取消选择", "選択解除"),
                      disabled=not state.vertices, on_click=lambda _e: tool.select(())),
        note(shell, f"{len(state.vertices)} / {count}")])


def _keys(shell, tool):
    keys, current = tool.keys, tool.current
    chosen = bool(tool.state.vertices)
    now = tool.store.time
    actions = [
        ft.Row(spacing=0, controls=[
            ft.Text(tr("Deform", "变形帧", "変形") + f" · {now:.3f} s", style=text_style(TYPE.label), expand=True),
            ft.IconButton(icon=AppIcon.ADD_KEY, key="mesh-key", disabled=current is not None,
                          tooltip=hint(tr("Add deform key", "添加变形帧", "変形キーを追加"), "add_key"),
                          on_click=lambda _e: tool.key()),
            ft.IconButton(icon=AppIcon.DELETE_KEY, disabled=current is None,
                          tooltip=hint(tr("Delete deform key", "删除变形帧", "変形キーを削除"), "delete_key"),
                          on_click=lambda _e: tool.key(remove=True))]),
        ft.TextButton(tr("Reset selected offsets", "归零所选顶点的变形", "選択した頂点の変形を戻す"),
                      icon=AppIcon.REPLAY, disabled=not chosen, on_click=lambda _e: tool.key(reset=tool.state.vertices))]
    if current is not None and current + 1 < len(keys):
        curve = keys[current].get("curve")
        kind = "linear" if curve is None else "stepped" if curve == "stepped" else "smooth"
        actions.append(ft.Dropdown(
            key=f"mesh-curve:{current}:{kind}", value=kind,
            label=tr("To next key", "至下一帧的插值", "次のキーへの補間"), dense=True,
            options=[ft.DropdownOption(key="linear", text=tr("Linear", "线性", "リニア")),
                     ft.DropdownOption(key="stepped", text=tr("Hold", "保持", "ステップ")),
                     ft.DropdownOption(key="smooth", text=tr("Bézier", "贝塞尔缓动", "ベジェ"))],
            on_select=lambda e: tool.key(interpolation=e.control.value)))
    if keys:
        actions.append(ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=[
            ft.Chip(label=f"{t:.3f}", selected=i == current, show_checkmark=False,
                    on_select=lambda _e, v=t: tool.store.seek(v)) for i, t in enumerate(tool.times)]))
    return actions


def mesh_panel(shell, doc):
    tool, state = doc.mesh, doc.state
    surface = tool.surface
    header = ft.Row(spacing=0, controls=[
        ft.IconButton(icon=AppIcon.BACK, key="mesh-back", on_click=lambda _e: tool.close(),
                      tooltip=tr("Back to slots", "返回插槽", "スロットに戻る")),
        ft.Text(tr("Mesh", "网格", "メッシュ") + " · " + state.name, expand=True, max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.body))])
    if not surface:
        return [header, note(shell, tr("No mesh here. Check the time and the selected skin.",
                                      "此处没有网格，请检查当前时间和皮肤。", "時間やスキンを確認してください。"))]
    animated = bool(tool.store.state.animation)
    owner = surface.timeline if animated else surface.source
    weighted = tr("Weighted", "带权重", "ウェイトあり") if surface.weighted else tr("Rigid", "单骨骼", "単一ボーン")
    shared = tr("Linked", "链接至", "リンク先") + " · " if owner != surface.target else ""
    parts = [
        note(shell, f"{shared}{owner.skin} / {owner.slot} / {owner.name}   ·   {weighted}", lines=2),
        ft.TextButton(tr("Paint weights", "绘制骨骼权重", "ウェイトをペイント"), icon=AppIcon.PAINT, key="weights-open",
                      on_click=lambda _e: show_weights(shell)),
        ft.Dropdown(key=f"falloff:{state.radius}", label=tr("Soft radius", "柔和衰减半径", "影響半径"),
                    dense=True, value=str(state.radius), on_select=lambda e: setattr(state, "radius", int(e.control.value)),
                    options=[ft.DropdownOption(key="0", text=tr("Selection only", "仅所选顶点", "選択範囲のみ")),
                             *(ft.DropdownOption(key=str(r), text=f"{r} px") for r in (16, 32, 64, 128, 256))]),
        note(shell, tr("Drag a vertex or enter an offset. Rotation and scale use the selection center.",
                       "拖动顶点，或输入偏移量。旋转和缩放以所选顶点中心为基准。",
                       "頂点をドラッグするか、移動量を入力します。選択の中心で回転・拡縮します。")),
        ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
            number_input(shell, label, None, lambda v, f=field: tool.transform(f, v), width=100,
                         disabled=len(state.vertices) < (1 if field in ("x", "y") else 2))
            for field, label in (("x", "ΔX · px"), ("y", "ΔY · px"),
                                 ("angle", tr("Turn °", "旋转 °", "回転 °")), ("scale", tr("Scale %", "缩放 %", "拡縮 %")))]),
        ft.Divider(height=1)]
    if animated:
        if state.mixer:
            parts.insert(0, note(shell, tr("Soloing the base track here. Exports include overlays.",
                                           "此处单独预览主轨，导出保留混合轨道。",
                                           "主トラックを単独表示中。書き出しには合成を含めます。")))
        parts.extend(_keys(shell, tool))
    else:
        parts.append(note(shell, tr("Setup mesh edits affect all linked attachments and motions.",
                                    "当前修改初始网格，所有关联附件与动作都会随之改变。",
                                    "セットアップの編集はリンク先と全モーションに反映されます。")))
    parts.append(note(shell, tr("Clipped or hidden meshes may have no handles. UVs and weights stay fixed.",
                                "隐藏或被裁切的网格可能无法选点。UV 和骨骼权重保持不变。",
                                "非表示やクリッピング中は頂点を選べないことがあります。UV とウェイトを保持します。")))
    return [header, ft.ListView(expand=True, spacing=Space.SM, controls=parts)]
