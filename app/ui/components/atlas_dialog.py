"""Review an atlas rebuild on a private copy, including replacements outside old trim boxes."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import flet as ft

from ...core.animation_render import safe_name
from ...core.spine_repack import Insert, Regions, Settings
from ...i18n import tr
from ..icons import AppIcon
from ..look_editing import PICTURES
from ..services import pickers, pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED, free_path
from ..theme import palette_for
from ..tokens import Space
from .form import note, scroll_form, text_input
from .stage import backdrop


class Trial:
    def __init__(self, store):
        self.store = store
        self.doc = store.doc
        self.revision = store.state.revision
        self.closed = self.working = False
        self.lock = asyncio.Lock()
        self.goal = None
        self.names = tuple(r["name"] for r in self.doc.session.atlas_regions())
        self.selected = (self.doc.region() or {}).get("name") or next(iter(self.names), "")

    def stale(self):
        return self.closed or self.doc is not self.store.doc or self.revision != self.store.state.revision

    def close(self, _e):
        self.closed = True

    def preview(self, changed, settings, page, cancelled):
        regions = Regions(self.doc.session, changed)
        layout = regions.plan(settings, cancelled=cancelled)
        index = min(page, len(layout.pages) - 1)
        atlas = layout.pages[index]
        total = sum(len(p.entries) for p in layout.pages)
        return (pictures.export_preview(regions.preview(layout, settings, index), 840), total,
                len(layout.pages), index, atlas.width, atlas.height)

    async def work(self, fn, *args, **kwargs):
        lease = self.doc.session._asset_lifetime.acquire()

        def run():
            try:
                return fn(*args, **kwargs)
            finally:
                lease.close()

        return await asyncio.to_thread(run)


def _read(paths, name, changed, names):
    rows = {item.name: item for item in changed}
    for file in paths:
        path = Path(file)
        key = name or path.stem
        if not name and (key in rows or key in names):
            raise ValueError(tr(f"{key} already exists. Choose Replace.", f"{key} 已存在，请用替换功能。",
                                f"{key} は既にあります。差し替えを使ってください。"))
        rows[key] = Insert.read(key, path)
        if sum(len(row.png) for row in rows.values()) > 160 * 1024 * 1024:
            raise ValueError(tr("Over 160 MiB of new images.", "新图片超过 160 MiB。", "追加画像が 160 MiB を超えます。"))
    return tuple(rows.values())


@ft.component
def PackPanel(trial):
    shell = use_shell()
    changed, replace_all = ft.use_state(())
    settings, configure = ft.use_state(Settings())
    selected, select = ft.use_state(trial.selected)
    result, display = ft.use_state(None)
    page, goto = ft.use_state(0)
    error, report = ft.use_state("")
    busy, working = ft.use_state(False)
    target_name, rename = ft.use_state("")
    palette = palette_for(shell.page)
    width = shell.state.layout.dialog_width(558)
    target = settings, changed, page
    trial.goal = target

    def cancelled():
        return trial.stale() or target != trial.goal

    async def render():
        await asyncio.sleep(.12)
        async with trial.lock:
            if cancelled():
                return
            try:
                value = await trial.work(trial.preview, changed, settings, page, cancelled)
                if not cancelled():
                    display((target, value))
                    report("")
            except InterruptedError:
                pass
            except REFUSED as exc:
                if not cancelled():
                    report(str(exc))
                    display((target, None))

    ft.use_effect(render, [target])
    ready = result and result[0] == target
    image = result[1] if ready else None

    def close(_e):
        trial.close(None)
        shell.dismiss_dialog()

    def change(**fields):
        goto(0)
        configure(replace(settings, **fields))

    def stage(updates):
        goto(0)
        replace_all(updates)
        report("")

    async def pick(_e, *, new=False):
        if trial.working or trial.stale():
            return
        trial.working = True
        working(True)
        try:
            paths = await pickers.pick_files(tr("Choose artwork", "选择图片", "画像を選択"), PICTURES, multiple=new and not target_name.strip())
            if paths and not trial.stale():
                name = target_name.strip() if new else selected
                if new and name and (name in trial.names or any(row.name == name for row in changed)):
                    raise ValueError(tr("This name is in use.", "此名称已被使用。", "使用中の名前です。"))
                updates = await asyncio.to_thread(_read, paths, name, changed, trial.names)
                if not trial.stale():
                    stage(updates)
                    rename("")
        except REFUSED as exc:
            report(str(exc))
        finally:
            trial.working = False
            working(False)

    async def add(event):
        await pick(event, new=True)

    async def save(_e):
        if not image or trial.working or cancelled():
            return
        working(True)
        trial.working = True
        try:
            folder = await pickers.pick_target(tr("Save the new copy in", "选择新副本的存放目录", "コピー先を選択"))
            if not folder or cancelled():
                return
            destination = free_path(Path(folder), safe_name(trial.store.state.name) + " packed")
            current = Regions(trial.doc.session, changed)
            await trial.work(current.save, destination, settings, timeline=trial.doc.timeline_state(), cancelled=cancelled)
            if not trial.stale():
                close(None)
            await shell.saved(tr("Saved the repacked model", "已保存重排后的模型", "再配置したモデルを保存しました"), destination)
        except InterruptedError:
            pass
        except REFUSED as exc:
            report(str(exc))
        finally:
            trial.working = False
            if not trial.stale():
                working(False)

    def field(name, label, choices, size):
        return ft.Dropdown(key="pack-" + name, label=label, value=str(getattr(settings, name)), dense=True, menu_height=228,
               width=min(size, width - 12), disabled=busy, options=[ft.DropdownOption(key=str(k), text=v) for k, v in choices.items()],
               on_select=lambda e: change(**{name: next(k for k in choices if str(k) == e.control.value)}))

    def update_row(item):
        tag = tr("Replace", "替换", "差し替え") if item.name in trial.names else tr("New", "新增", "追加")
        return ft.Row(spacing=Space.SM, controls=[
            ft.Image(src=item.png, fit=ft.BoxFit.CONTAIN, width=40, height=40),
            ft.Text(f"{tag} · {item.name}  {item.size[0]} × {item.size[1]}", expand=True, max_lines=2),
            ft.IconButton(icon=AppIcon.REMOVE, disabled=busy, tooltip=tr("Remove", "移除", "取り消す"),
                          on_click=lambda _e: stage(tuple(other for other in changed if other.name != item.name)))])

    parts = []
    if image:
        data, count, pages, index, w, h = image
        parts.extend([ft.Container(width=width - 12, height=min(220, width * .63), **backdrop(shell, "checker"), content=
                      ft.Image(key="pack-image", src=data, fit=ft.BoxFit.CONTAIN)),
                      ft.Row(spacing=0, controls=[
                        ft.IconButton(icon=AppIcon.PREVIOUS, on_click=lambda _e: goto(index - 1), disabled=not index or busy),
                        ft.Text(f"{index + 1}/{pages} · {w}×{h} · {count}" + tr(" regions", " 件", " 件"),
                                expand=True, text_align=ft.TextAlign.CENTER),
                        ft.IconButton(icon=AppIcon.NEXT, on_click=lambda _e: goto(index + 1), disabled=index + 1 == pages or busy)])])
    elif not ready:
        parts.append(ft.Container(height=120, alignment=ft.Alignment.CENTER, content=ft.ProgressRing()))
    parts.extend([
        ft.Row(wrap=True, spacing=Space.XS, controls=[
            field("limit", tr("Page limit", "单页上限", "ページ上限"), {n: str(n) for n in (256, 512, 1024, 2048, 4096, 8192)}, 126),
            field("padding", tr("Extrude", "扩边 (px)", "縁 (px)"), {n: str(n) for n in (0, 1, 2, 4, 8, 16)}, 116),
            field("trim", tr("Trim", "裁切", "トリミング"), {
                "keep": tr("Keep existing bounds", "保留原裁切框", "現在の範囲"),
                "tight": tr("Trim transparency", "裁去透明边缘", "透明部分を除去"),
                "full": tr("Keep full artboard", "保留完整画框", "全体を維持")}, 182)]),
        ft.Checkbox(label=tr("Skip unused regions", "移除未引用的旧部件", "未使用の領域を除外"), value=settings.used, disabled=busy, on_change=lambda e: change(used=e.control.value)),
        note(shell, tr("Replacements may extend beyond old trim bounds. The original artboard size stays fixed.",
                       "替换图可以超出旧裁切框，仍按原画框尺寸对齐。", "以前の切り抜き範囲を超えても、元の寸法に合わせます。")),
        ft.Row(wrap=True, spacing=Space.XS, controls=[
            ft.Dropdown(value=selected or None, editable=True, enable_filter=True, dense=True, menu_height=205,
                        width=min(width - 14, 278), disabled=not trial.names or busy, key="pack-region",
                        options=[ft.DropdownOption(key=k, text=k) for k in trial.names], on_select=lambda e: select(e.control.value)),
            field("fit", tr("Fit", "缩放方式", "サイズ"), {
                "exact": tr("Exact size", "原尺寸", "同一サイズ"), "contain": tr("Contain", "等比放入", "全体を表示"),
                "cover": tr("Cover", "等比填充", "中央でカット"), "stretch": tr("Stretch", "拉伸", "引き伸ばす")}, 138),
            ft.TextButton(tr("Replace", "替换", "差し替え"), key="pack-replace", on_click=pick, disabled=not selected or busy)]),
        ft.Row(controls=[
            text_input(shell, tr("New name (blank for file names)", "新部件名，留空按文件名批量添加",
                       "新規名（空欄で一括追加）"), target_name, on_change=rename, expand=True, disabled=busy, key="pack-name"),
            ft.TextButton(tr("Add…", "添加…", "追加…"), key="pack-add", on_click=add, disabled=busy)]),
        *([ft.Container(height=min(144, 56 * len(changed)), content=ft.ListView(controls=[update_row(v) for v in changed]))] if changed else []),
        note(shell, tr("Saves an independent model with linear filtering and straight alpha. Attach new regions in the copy.",
                       "另存为独立模型，使用线性过滤、非预乘透明度。打开副本后可绑定新部件。",
                       "リニア補間とストレートアルファで別のモデルに保存。追加領域はコピーで割り当てます。"))])
    if error:
        parts.append(ft.Text(error, color=palette.danger.fg, selectable=True))
    parts.append(ft.Row(wrap=True, spacing=Space.SM, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=close),
        ft.FilledButton(tr("Save copy", "另存副本", "コピーを保存"), key="pack-save", on_click=save, disabled=busy or not image)]))
    return scroll_form(shell, width, parts, height=730, gutter=6)


def show_pack(shell):
    store = shell.editor
    if not store.doc or store.state.busy:
        return
    store.pause()
    trial = Trial(store)
    shell.page.show_dialog(ft.AlertDialog(modal=True, on_dismiss=trial.close,
             title=ft.Text(tr("Repack atlas", "重排图集", "アトラス再配置")), content=component_content(PackPanel, trial)))
