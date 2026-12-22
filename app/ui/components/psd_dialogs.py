"""Dialogs of the appearance tab: PSD export, write-back, comparison and matching textures."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import flet as ft

from ...i18n import tr
from ...studio.psd_tasks import COMPONENTS, MESH, PsdFile, shared_ids
from ..icons import AppIcon
from ..services import pickers, pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.appearance import PsdExport
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .form import choice, note, row
from .stage import backdrop

LONGEST = (2048, 4096, 8192, 0)
SIDE, SLIDE, MARKED = "side", "slide", "marked"


def show_form(shell, title: str, content: ft.Control, *, width: float = Size.DIALOG_MAX_WIDTH, height: float | None = None) -> None:
    """A dialog whose own content has the buttons, as they depend on what was entered."""
    shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title), content=ft.Container(width=width, height=height, content=content)))


def form_buttons(shell, label: str, action, *, disabled: bool = False) -> ft.Control:
    def go(_event) -> None:
        shell.page.pop_dialog()
        action()

    return ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.page.pop_dialog()),
        ft.FilledButton(label, disabled=disabled, on_click=go)])


# ── export ───────────────────────────────────────────────────────────────────


@ft.component
def _ExportForm(name: str, count: int, selected: bool, on_export):
    shell = use_shell()
    wanted, set_wanted = ft.use_state(PsdExport(name, selected=selected and count > 0, longest=2048))
    pose = wanted.mode == MESH

    def change(**changes) -> None:
        set_wanted(replace(wanted, **changes))

    rows: list[ft.Control] = [
        ft.TextField(label=tr("Name", "名称", "名前"), value=wanted.name, dense=True, autofocus=True, on_change=lambda e: change(name=e.control.value or "")),
        row(shell, tr("Layers", "图层排列", "レイヤー"), choice(wanted.mode, {
            MESH: tr("As posed", "人物姿态", "ポーズ"), COMPONENTS: tr("As in the texture", "图集拆层", "テクスチャ")}, lambda v: change(mode=v)),
            hint=tr("Parts lie where the model shows them; paint what you see.", "部件保持人物上的位置，直观易画；画面为当前姿态。",
                    "見た目どおりの位置で描けます。") if pose else
            tr("The texture's own pixels, exact and independent of the pose.", "直接使用贴图原像素，最精确，与姿态无关。",
               "テクスチャの画素そのもの。ポーズに依存しません。")),
        row(shell, tr("Content", "范围", "範囲"), choice(wanted.selected, {
            False: tr("Whole model", "整个模型", "モデル全体"), True: tr(f"Selected ({count})", f"所选部件 ({count})", f"選択 ({count})")},
            lambda v: change(selected=v), disabled=not count))]
    if pose:
        rows.append(row(shell, tr("Longest side", "画布最大边长", "最大辺"), choice(
            wanted.longest, {n: str(n) if n else tr("Original", "原尺寸", "原寸") for n in LONGEST}, lambda v: change(longest=v))))
    elif wanted.selected:
        rows += [row(shell, tr("Pack the parts closely", "紧凑重排所选部件", "選択をまとめて配置"),
                     ft.Switch(value=wanted.packed, on_change=lambda e: change(packed=e.control.value)),
                     hint=tr("Off keeps their places in the texture.", "关闭则保留原贴图位置。", "オフで元の位置を保ちます。")),
                 row(shell, tr("One layer for all", "合并为单个图层", "1 レイヤーにまとめる"),
                     ft.Switch(value=wanted.single_layer, on_change=lambda e: change(single_layer=e.control.value)),
                     hint=tr("To paint or erase them together; writing back still tells them apart.",
                             "可整体绘制或擦除；回写时仍按部件拆分。", "まとめて描けます。書き戻しは部品ごとに行われます。"))]
    return ft.Column(tight=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        *rows, form_buttons(shell, tr("Export", "导出", "書き出し"), lambda: on_export(replace(wanted, name=wanted.name.strip())),
                        disabled=not wanted.name.strip())])


def show_psd_export(shell, name: str, count: int, selected: bool, on_export) -> None:
    """``on_export(PsdExport)``"""
    show_form(shell, tr("Export a PSD", "导出 PSD", "PSD を書き出す"), component_content(_ExportForm, name, count, selected, on_export))


# ── write-back ───────────────────────────────────────────────────────────────


@ft.component
def _WriteBackForm(files: list[PsdFile], first: Path | None, on_write):
    shell = use_shell()
    chosen, set_chosen = ft.use_state((first,) if first else ())
    name, set_name = ft.use_state(next((f.name for f in files if f.path == first), ""))
    shared, set_shared = ft.use_state(False)
    palette = palette_for(shell.page)
    labels = {f.path: f.name for f in files}
    others = [f for f in files if f.path not in chosen]
    several = len(chosen) > 1
    also = shared_ids(chosen[0]) if len(chosen) == 1 else []

    def add(path: Path) -> None:
        if path not in chosen:
            set_chosen((*chosen, path))
            if not name.strip():
                set_name(labels.get(path, path.stem))

    async def browse(_event=None) -> None:
        for path in await pickers.pick_files(tr("Add PSD files", "添加 PSD 文件", "PSD を追加"), ["psd"]):
            add(Path(path))

    def shift(index: int, by: int) -> None:
        order = list(chosen)
        order.insert(index + by, order.pop(index))
        set_chosen(tuple(order))

    def line(index: int, path: Path) -> ft.Control:
        return ft.Container(key=str(path), bgcolor=palette.container, border_radius=Radius.CONTROL, padding=ft.Padding.only(left=Space.MD), content=ft.Row(
            spacing=0, controls=[
                ft.Text(labels.get(path, path.name), expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=str(path),
                        style=text_style(TYPE.body)),
                ft.IconButton(icon=AppIcon.UP, tooltip=tr("Earlier", "上移", "上へ"), disabled=not index, on_click=lambda _e: shift(index, -1)),
                ft.IconButton(icon=AppIcon.DOWN, tooltip=tr("Later", "下移", "下へ"), disabled=index == len(chosen) - 1, on_click=lambda _e: shift(index, 1)),
                ft.IconButton(icon=AppIcon.REMOVE, tooltip=tr("Remove", "移除", "外す"),
                              on_click=lambda _e: set_chosen(tuple(p for p in chosen if p != path)))]))

    parts: list[ft.Control] = [
        note(shell, tr("Where PSDs overlap, the upper one wins.", "多个 PSD 重叠处以靠上的为准。", "重なる部分は上の PSD が優先されます。")),
        *(line(i, p) for i, p in enumerate(chosen)),
        ft.Row(wrap=True, controls=[
            ft.PopupMenuButton(items=[ft.PopupMenuItem(content=f"{f.name}  ·  {f.created[5:16].replace('T', ' ')}", on_click=lambda _e, f=f: add(f.path))
                                      for f in others], disabled=not others, content=ft.Container(padding=Space.SM, content=ft.Row(
                                          tight=True, spacing=Space.XS, controls=[ft.Icon(AppIcon.ADD, size=Size.ICON_SM), ft.Text(
                                              tr("Exported PSD", "添加已导出的 PSD", "書き出した PSD"), style=text_style(TYPE.label))]))),
            ft.TextButton(tr("File…", "其他文件…", "ファイル…"), icon=AppIcon.OPEN_FILE, on_click=browse)]),
        ft.TextField(key=f"name:{chosen[0] if chosen else ''}", label=tr("Name of the new skin", "新皮肤名称", "新しいスキンの名前"), value=name, dense=True,
                     on_change=lambda e: set_name(e.control.value or ""))]
    if also:
        parts.append(ft.Checkbox(
            value=shared, on_change=lambda e: set_shared(bool(e.control.value)), tooltip=", ".join(also),
            label=tr(f"Also change the {len(also)} ArtMeshes that share these pixels", f"同步修改共用这些像素的 {len(also)} 个部件",
                     f"同じ画素を使う {len(also)} 個のメッシュも変更")))
    parts.append(form_buttons(shell, tr("Write back", "回写", "書き戻す"), lambda: on_write(chosen, name.strip(), shared and not several),
                          disabled=not chosen or not name.strip()))
    return ft.Column(tight=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=parts)


def show_write_back(shell, files: list[PsdFile], first: Path | None, on_write) -> None:
    """``on_write(paths, name, allow_shared)``"""
    show_form(shell, tr("Write PSDs back", "回写 PSD", "PSD を書き戻す"), component_content(_WriteBackForm, files, first, on_write))


# ── comparison ───────────────────────────────────────────────────────────────


@ft.component
def _Comparison(report: dict):
    shell = use_shell()
    views = report["views"]
    # The pose says the most; it is last when it could be drawn.
    index, set_index = ft.use_state(len(views) - 1 if views and views[-1]["label"] == "pose" else 0)
    mode, set_mode = ft.use_state(SLIDE)
    cut, set_cut = ft.use_state(0.5)
    size, set_size = ft.use_state((0.0, 0.0))
    if not views:
        return note(shell, tr("Nothing to compare.", "没有可对比的内容。", "比較対象がありません。"))
    view = views[index]
    palette = palette_for(shell.page)

    def picture(name: str) -> ft.Control:
        return ft.Image(src=pictures.source(view[name]), fit=ft.BoxFit.CONTAIN, left=0, top=0, right=0, bottom=0, gapless_playback=True)

    def pane(label: str, layers: list[ft.Control], still: bool = False, **more) -> ft.Control:
        inside: ft.Control = ft.Stack(expand=True, controls=layers, **more)
        return ft.Column(expand=True, spacing=Space.XS, controls=[
            note(shell, label),
            ft.Container(expand=True, border_radius=Radius.CONTROL, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, "checker"), content=inside if still else ft.InteractiveViewer(
                expand=True, max_scale=16, content=inside))])

    before, after = tr("Before", "改前", "変更前"), tr("After", "改后", "変更後")
    if mode == SIDE:
        body = [pane(before, [picture("before")]), pane(after, [picture("after")])]
    elif mode == MARKED:
        body = [pane(tr("Changed pixels are marked", "变化像素以高亮标出", "変更された画素"), [picture("after"), picture("highlight")])]
    else:
        width = size[0]
        def cut_at(event) -> None:
            if width:
                set_cut(max(0.0, min(1.0, event.local_position.x / width)))

        body = [pane(tr("Drag across the picture: before on the left, after on the right", "在画面上拖动分割线：左为改前，右为改后",
                        "ドラッグで境界を移動（左：変更前、右：変更後）"), [picture("after"), ft.Container(
            left=0, top=0, bottom=0, width=max(1.0, width * cut), clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, "checker"),
            border=ft.Border.only(right=ft.BorderSide(2, palette.primary)),
            content=ft.Stack(controls=[ft.Image(src=pictures.source(view["before"]), fit=ft.BoxFit.CONTAIN, left=0, top=0, width=width, height=size[1])])),
            ft.GestureDetector(left=0, top=0, right=0, bottom=0, mouse_cursor=ft.MouseCursor.RESIZE_LEFT_RIGHT, drag_interval=16,
                               on_pan_start=cut_at, on_pan_update=cut_at, on_tap_down=cut_at)], still=True,
            on_size_change=lambda e: set_size((e.width, e.height)))]
    names = {i: tr("Pose", "人物姿态", "ポーズ") if v["label"] == "pose" else v["label"] for i, v in enumerate(views)}
    changed = view["changed_pixels"]
    parts: list[ft.Control] = [
        ft.Row(wrap=True, controls=[
            choice(mode, {SLIDE: tr("Slide", "拖动对比", "スライド"), SIDE: tr("Side by side", "左右对比", "並べる"),
                          MARKED: tr("Changes", "差异高亮", "差分")}, set_mode),
            ft.Dropdown(value=str(index), dense=True, options=[ft.DropdownOption(key=str(i), text=n) for i, n in names.items()],
                        on_select=lambda e: set_index(int(e.control.value)))]),
        ft.Row(expand=True, spacing=Space.SM, controls=body)]
    text = tr(f"{changed} of {view['total_pixels']} pixels changed ({changed / view['total_pixels']:.2%})",
              f"变化 {changed} / {view['total_pixels']} 像素（{changed / view['total_pixels']:.2%}）",
              f"{view['total_pixels']} 画素中 {changed} 画素が変更（{changed / view['total_pixels']:.2%}）")
    if view["affected_ids"]:
        text += tr(" · affects ", " · 涉及部件：", " · 対象：") + ", ".join(view["affected_ids"])
    parts.append(note(shell, text, lines=2, selectable=True))
    parts += [note(shell, warning, lines=2) for warning in report["warnings"]]
    parts.append(ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Close", "关闭", "閉じる"), on_click=lambda _e: shell.page.pop_dialog())]))
    return ft.Column(expand=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=parts)


def show_comparison(shell, report: dict, on_close) -> None:
    layout = shell.state.layout
    shell.page.show_dialog(ft.AlertDialog(
        title=ft.Text(tr("Before and after", "改前 / 改后对比", "変更の比較")), on_dismiss=lambda _e: on_close(),
        content=ft.Container(width=min(1200, layout.width - 120), height=layout.height - 180, content=component_content(_Comparison, report))))


# ── matching the textures of another source ──────────────────────────────────


@ft.component
def _MatchForm(name: str, sizes: list[tuple[int, int]], textures: list[dict], automatic: bool, on_import):
    shell = use_shell()
    title, set_title = ft.use_state(name)
    fitting = {i: [t for t in textures if tuple(t["size"]) == tuple(size)] for i, size in enumerate(sizes)}
    chosen, set_chosen = ft.use_state(lambda: {
        i: options[min(i, len(options) - 1)]["path"] if (options := fitting[i]) and len(textures) == len(sizes) else "" for i in fitting})

    def picked(index: int, path: str) -> None:
        set_chosen({**chosen, index: path})

    rows: list[ft.Control] = [ft.TextField(label=tr("Name of the new skin", "新皮肤名称", "新しいスキンの名前"), value=title, dense=True, autofocus=True,
                                           on_change=lambda e: set_title(e.control.value or ""))]
    if automatic:
        rows.append(note(shell, tr("These textures belong to the same model and fit as they are.", "贴图来自同一模型，可直接匹配。",
                                   "同じモデルのテクスチャなので、そのまま使えます。")))
    else:
        rows.append(note(shell, tr("It is not certain that these pictures fit this model. Choose which one replaces which texture; the sizes must match.",
                                   "无法确认图片与此模型的贴图布局一致，请手动指定替换关系；尺寸须相同。",
                                   "このモデルに合うか確認できません。置き換えるテクスチャを選んでください（サイズは同じ必要があります）。")))
        rows += [row(shell, f"#{i}  {size[0]} × {size[1]}", ft.Dropdown(
            width=260, dense=True, value=chosen[i], on_select=lambda e, i=i: picked(i, e.control.value or ""),
            options=[ft.DropdownOption(key="", text=tr("Keep", "保持不变", "そのまま")),
                     *(ft.DropdownOption(key=t["path"], text=Path(t["path"]).name) for t in fitting[i])]))
            for i, size in enumerate(sizes)]
    mapping = None if automatic else {i: Path(p) for i, p in chosen.items() if p}
    rows.append(form_buttons(shell, tr("Import", "导入", "読み込む"), lambda: on_import(title.strip(), mapping),
                         disabled=not title.strip() or mapping == {}))
    return ft.Column(tight=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=rows)


def show_match(shell, found: dict, name: str, sizes: list[tuple[int, int]], on_import) -> None:
    """``on_import(name, mapping)``; the mapping is None for textures that fit on their own."""
    show_form(shell, tr("Import a skin", "导入皮肤", "スキンを読み込む"),
          component_content(_MatchForm, name, sizes, found["textures"], found["automatic_mapping"], on_import))
