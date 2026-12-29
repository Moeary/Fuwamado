"""Build a Spine rig or flipbook from artwork without touching an open document."""
from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft
import flet.canvas as cv

from ...core.animation_render import safe_name
from ...core.spine_create import EXTENSIONS, ORIGIN, VERSIONS, Board
from ...i18n import tr
from ...presentation.spine_create import Draft
from ..icons import AppIcon
from ..services import pickers, pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED, free_path
from ..theme import palette_for
from ..tokens import Space
from .form import choice, note, number_input, scroll_form, text_input
from .stage import backdrop


def title():
    return tr("New Spine from images", "从图片新建 Spine", "画像から Spine を作成")


class Project:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.goal = None
        self.closed = self.working = False

    def close(self, _e=None):
        self.closed = True

    def stopped(self):
        return self.closed


@ft.component
def Canvas(trial, draft, width, solo, picking, change, report):
    shell = use_shell()
    palette, board, index = palette_for(shell.page), draft.board, draft.focus
    image, display = ft.use_state(None)
    settings = draft.settings
    w, h = board.size
    ratio = min(width / w, (330 if width > 300 else 230) / h)
    a, b = max(1., w * ratio), max(1., h * ratio)
    size = max(1, round(a * 2)), max(1, round(b * 2))
    single = settings.frames or solo
    visible = (board.pieces[index],) if single else board.pieces
    key = (size, board.size, tuple((id(p.png), p.left, p.top, p.included) for p in visible))
    trial.goal = key

    def render():
        return pictures.export_preview(board.preview(index, size, solo=single), max(size))

    async def refresh():
        async with trial.lock:
            if trial.closed or key != trial.goal:
                return
            try:
                data = await asyncio.to_thread(render)
                if not trial.closed and key == trial.goal:
                    display((key, data))
            except REFUSED as exc:
                if not trial.closed and key == trial.goal:
                    report(str(exc))

    ft.use_effect(refresh, [key])
    art = draft.art

    def tap(e):
        x = round(e.local_position.x * w / a, 2)
        y = round(e.local_position.y * h / b, 2)
        if picking and not single:
            change(draft.pick, x, y)
        elif art.included and not settings.frames:
            change(draft.edit, pivot=(x, y))

    layers = []
    if image and image[0] == key:
        layers.append(ft.Image(key="create-image", src=image[1], fit=ft.BoxFit.FILL, width=a, height=b))
    else:
        layers.append(ft.Container(width=a, height=b, alignment=ft.Alignment.CENTER, content=ft.ProgressRing()))
    if art.included and not settings.frames:
        x, y = art.pivot[0] * a / w, art.pivot[1] * b / h
        point = (w / 2, h) if art.parent == ORIGIN else next(p.pivot for p in board.pieces if p.name == art.parent)
        shapes = [cv.Line(x, y, point[0] * a / w, point[1] * b / h, paint=ft.Paint(color=palette.primary, stroke_width=1.4))]
        for color, stroke in ((palette.surface, 3.4), (palette.primary, 1.5)):
            paint = ft.Paint(color=color, stroke_width=stroke, style=ft.PaintingStyle.STROKE)
            shapes.extend([cv.Rect(art.left * a / w, art.top * b / h, art.size[0] * a / w, art.size[1] * b / h, paint=paint),
                           cv.Circle(x, y, 6, paint=paint), cv.Line(x - 10, y, x + 10, y, paint=paint),
                           cv.Line(x, y - 10, x, y + 10, paint=paint)])
        layers.append(cv.Canvas(width=a, height=b, shapes=shapes))
    return ft.Container(width=width, alignment=ft.Alignment.CENTER, content=ft.GestureDetector(
        key="create-canvas", width=a, height=b, on_tap_down=tap,
        content=ft.Container(**backdrop(shell, "checker"), clip_behavior=ft.ClipBehavior.HARD_EDGE,
                             content=ft.Stack(controls=layers, width=a, height=b))))


@ft.component
def Configure(trial, draft, filename):
    shell = use_shell()
    layout = shell.state.layout
    width = layout.dialog_width(796)
    wide = width >= 630
    side = (width - Space.MD) / 2 if wide else width
    half = (side - Space.SM) / 2
    name, rename = ft.use_state(filename)
    _revision, refresh = ft.use_state(0)
    error, report = ft.use_state("")
    busy, working = ft.use_state(False)
    solo, isolate = ft.use_state(False)
    picking, pick = ft.use_state(False)
    auto, opening = ft.use_state(True)
    board, index, settings = draft.snapshot()
    art = draft.art
    frames = settings.frames
    total = len(board.pieces)
    selected = sum(p.included for p in board.pieces)

    def change(fn, *args, **fields):
        if trial.closed or trial.working:
            return
        try:
            fn(*args, **fields)
            report("")
        except REFUSED as exc:
            report(str(exc))
        refresh(_revision + 1)

    def close(_e):
        trial.close()
        shell.dismiss_dialog()

    async def save(_e):
        if trial.closed or trial.working:
            return
        trial.working = True
        working(True)
        report("")
        try:
            stem = safe_name(name)[:64].strip(" .")
            plan = draft.settings.plan(draft.board)
            folder = await pickers.pick_target(tr("Create project in", "选择新工程的存放目录", "作成先フォルダー"))
            if not folder or trial.closed:
                return
            target = free_path(Path(folder), stem)
            model = await asyncio.to_thread(plan.save, target, stem, cancelled=trial.stopped)
            if trial.closed:
                return
            close(None)
            if auto:
                await shell.editing.open(model)
            await shell.saved(tr("Spine project created", "Spine 工程已创建", "Spine プロジェクトを作成しました"), target)
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not trial.closed:
                report(str(exc))
            else:
                shell.failed(title(), exc)
        finally:
            trial.working = False
            if not trial.closed:
                working(False)

    def icon(symbol, tip, fn, *args, off=False):
        return ft.IconButton(icon=symbol, tooltip=tip, disabled=busy or off, on_click=lambda _e: change(fn, *args))

    def field(key, label, value, items, fn, size=side, *, search=False):
        return ft.Dropdown(key="create-" + key, width=size, dense=True, label=label, value=value, disabled=busy,
                           editable=search, enable_filter=search, menu_height=256,
                           options=[ft.DropdownOption(key=k, text=text) for k, text in items.items()],
                           on_select=lambda e: fn(e.control.value))

    def toggle(key, label, value, action):
        control = ft.Checkbox(key="create-" + key, value=value, label=label, disabled=busy, on_change=lambda e: action(e.control.value))
        if key == "canvas":
            return control
        size = {"solo": 100, "use": 118, "pick": 158, "timing": 210, "open": 212}.get(key, side)
        return ft.Container(width=min(side, size), content=control)

    def pair(x_label, x_value, y_label, y_value, action):
        return ft.Row(spacing=Space.SM, controls=[
            number_input(shell, x_label, x_value, lambda v: action(v, y_value), width=half, disabled=busy),
            number_input(shell, y_label, y_value, lambda v: action(x_value, v), width=half, disabled=busy)])

    left = [Canvas(trial, draft, side, solo, picking, change, report)]
    if not frames:
        left.extend([ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
            toggle("solo", tr("Solo", "独显", "単独表示"), solo, isolate),
            toggle("pick", tr("Tap to pick", "点击选层", "タップで選択"), picking, pick)]),
            note(shell, tr("Tap to set the pivot. The line points to the parent.", "点击画布设置枢轴，连线指向父骨骼。",
                           "タップで支点を設定。線は親ボーンを示します。") if not picking or solo else
                 tr("Tap again to cycle through layers.", "重复点击同一位置切换图层。", "同じ位置をタップしてレイヤーを切り替えます。"))])
    layers = {str(i): f"{i + 1}   {'· ' if not p.included else ''}{p.name}" for i, p in enumerate(board.pieces)}
    left.append(field("layer", tr("Frame", "帧", "フレーム") if frames else tr("Layer · back to front", "图层 · 由后到前", "レイヤー · 背面から前面"),
                      str(index), layers, lambda v: change(draft.select, int(v)), search=True))
    if total > 1:
        left.append(ft.Row(spacing=0, controls=[
            icon(AppIcon.PREVIOUS, tr("Previous", "上一项", "前へ"), draft.select, index - 1, off=index == 0),
            ft.Slider(key="create-scrub", expand=True, height=28, padding=0, value=index, min=0, max=total - 1, divisions=total - 1,
                      on_change=lambda e: change(draft.select, round(e.control.value))),
            icon(AppIcon.NEXT, tr("Next", "下一项", "次へ"), draft.select, index + 1, off=index == total - 1)]))
    left.append(ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
        toggle("use", tr("Include", "包含", "使用"), art.included, lambda value: change(draft.edit, included=value)),
        icon(AppIcon.UP, tr("Move up", "上移", "上へ"), draft.move, -1, off=index == 0),
        icon(AppIcon.DOWN, tr("Move down", "下移", "下へ"), draft.move, 1, off=index == total - 1),
        icon(AppIcon.MAPPING, tr("Reverse order", "反转顺序", "順序を反転"), draft.reverse, off=total < 2)]))
    right = [text_input(shell, tr("Project name", "工程名称", "プロジェクト名"), name,
                        key="create-name", width=side, disabled=busy, on_change=rename),
             ft.Row(wrap=True, spacing=Space.SM, controls=[
                 choice(frames, {False: tr("Layers", "分层", "レイヤー"), True: tr("Flipbook", "逐帧", "コマ送り")},
                        lambda value: change(draft.configure, frames=value), disabled=busy),
                 note(shell, f"{selected} / {total}")]),
             ft.Row(spacing=Space.SM, controls=[
                 field("version", "Spine", settings.version, {v: v[:3] for v in VERSIONS},
                       lambda v: change(draft.configure, version=v), half),
                 number_input(shell, "FPS", settings.fps, lambda v: change(draft.configure, fps=v), width=half, disabled=busy)]),
             pair(tr("Canvas W", "画布宽", "幅"), board.size[0], tr("Canvas H", "画布高", "高さ"), board.size[1],
                  lambda x, y: change(draft.resize, x, y)),
             pair(tr("Left", "左边距", "左"), art.left, tr("Top", "上边距", "上"), art.top,
                  lambda x, y: change(draft.position, x, y))]
    if frames:
        right.extend([toggle("timing", tr("Use source timing", "沿用原帧时长", "元のフレーム長"),
                             settings.delays, lambda v: change(draft.configure, delays=v)),
                      note(shell, tr("One slot switches images. Untimed frames follow FPS.",
                                     "用同一插槽切换画面，未标时长的帧按 FPS 播放。",
                                     "1 つのスロットで画像を切替。長さのないフレームは FPS に従います。"))])
    else:
        right.extend([field("parent", tr("Parent bone", "父骨骼", "親ボーン"), art.parent,
                            {ORIGIN: ORIGIN, **{p.name: p.name for p in board.pieces if p.included and p != art}},
                            lambda v: change(draft.edit, parent=v), search=True),
                      pair(tr("Pivot X", "枢轴 X", "支点 X"), art.pivot[0], tr("Pivot Y", "枢轴 Y", "支点 Y"), art.pivot[1],
                            lambda x, y: change(draft.edit, pivot=(x, y))),
                      ft.Row(wrap=True, spacing=0, controls=[
                          ft.TextButton(tr("Center pivot", "居中枢轴", "中心に戻す"), icon=AppIcon.FOCUS,
                                        on_click=lambda _: change(draft.edit, pivot=art.center)),
                          number_input(shell, tr("Length (s)", "时长 (秒)", "長さ (秒)"), settings.duration,
                                       lambda v: change(draft.configure, duration=v), width=106, disabled=busy)])])
    right.extend([
        text_input(shell, tr("Layer name", "图层名称", "レイヤー名"), art.name,
                   lambda text: change(draft.edit, name=text), key=f"art-name-{index}-{art.name}", width=side, disabled=busy),
        field("limit", tr("Atlas limit", "图集边长上限", "アトラスの上限"), str(settings.limit),
              {str(k): f"{k} px" for k in (512, 1024, 2048, 4096, 8192)}, lambda v: change(draft.configure, limit=int(v))),
        toggle("canvas", tr("Keep canvas using a transparent slot", "用透明插槽固定画布", "透明スロットで画面を固定"),
               settings.keep_canvas, lambda v: change(draft.configure, keep_canvas=v))])
    if board.layered:
        right.append(note(shell, tr("Check PSD blending against the original. Cross-layer effects may look different.",
                                    "请对照 PSD 检查效果，跨层混合可能有差异。", "レイヤー間の合成結果は元の PSD と異なる場合があります。")))
    if wide:
        fields = [ft.Row(spacing=Space.MD, vertical_alignment=ft.CrossAxisAlignment.START, controls=[
                  ft.Column(width=side, spacing=Space.SM, controls=parts) for parts in (left, right)])]
    else:
        fields = [*left, *right]
    if error:
        fields.append(ft.Text(error, color=palette_for(shell.page).danger.fg))
    open_choice = toggle("open", tr("Open after creation", "创建后打开", "作成後に開く"), auto, opening)
    if not wide:
        fields.insert(len(fields) - bool(error), open_choice)
    fields.append(ft.Row(wrap=True, spacing=0, run_spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        icon(AppIcon.UNDO, tr("Undo", "撤销", "元に戻す"), draft.undo, off=not draft.history),
        icon(AppIcon.REDO, tr("Redo", "重做", "やり直し"), draft.undo, True, off=not draft.future),
        *([open_choice] if wide else []),
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=close),
        ft.FilledButton(tr("Create", "创建", "作成"), key="create-save", disabled=busy or not name.strip(), on_click=save)]))
    return scroll_form(shell, width, fields, height=660, footer=2 if error else 1)


@ft.component
def Start(trial):
    shell = use_shell()
    draft, load = ft.use_state(None)
    split, choose = ft.use_state(False)
    busy, working = ft.use_state(False)
    error, report = ft.use_state("")
    if draft:
        return Configure(trial, *draft)
    width = shell.state.layout.dialog_width(430)

    async def read(_e):
        if trial.working or trial.closed:
            return
        trial.working = True
        working(True)
        report("")
        try:
            files = await pickers.pick_files(title(), list(EXTENSIONS))
            if files and not trial.closed:
                board = await asyncio.to_thread(Board.read, files, split=split, cancelled=trial.stopped)
                if not trial.closed:
                    load((Draft(board), Path(files[0]).stem if len(files) == 1 else "Model"))
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not trial.closed:
                report(str(exc))
        finally:
            trial.working = False
            if not trial.closed:
                working(False)

    def cancel(_e):
        trial.close()
        shell.dismiss_dialog()

    fields = [note(shell, tr("Choose a PSD, multiple images or an animated GIF, PNG or WebP. Files are sorted by number.",
                             "选择 PSD、多张图片或 GIF、APNG、动态 WebP。多个文件会按名称中的数字排序。",
                             "PSD、画像一式、GIF・APNG・アニメーション WebP に対応。ファイル名は番号順に並びます。")),
              ft.Checkbox(key="create-split", label=tr("Split visible PSD groups", "拆开 PSD 可见分组", "PSD の表示グループを分割"),
                          value=split, on_change=lambda e: choose(e.control.value), disabled=busy),
              note(shell, tr("Keep groups together to preserve masks and blending within each group.",
                             "保留分组可合并组内的蒙版与混合效果。", "グループのままで内部のマスクと合成を維持します。"))]
    if busy:
        fields.append(ft.ProgressBar())
    if error:
        fields.append(ft.Text(error, color=palette_for(shell.page).danger.fg))
    fields.append(ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=cancel),
        ft.FilledButton(tr("Choose artwork", "选择图片", "画像を選択"), key="create-art", icon=AppIcon.PICTURE, on_click=read, disabled=busy)]))
    return scroll_form(shell, width, fields, height=235 + (52 if error else 0))


def show_create(shell):
    if shell.editor.state.busy:
        return
    if shell.editor.doc:
        shell.editor.pause()
    trial = Project()
    shell.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title()), on_dismiss=trial.close,
                                           content=component_content(Start, trial)))
