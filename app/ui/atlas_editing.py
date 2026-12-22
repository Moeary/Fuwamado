"""What the buttons of the Spine editor's atlas tab do."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from .. import edition
from ..core.animation_render import safe_name
from ..i18n import tr
from .look_editing import PICTURES
from .services import pickers
from .stores.jobs import REFUSED, free_path

SIDECAR = "spine_atlas.json"  # says where the layers belong


class AtlasEditing:
    def __init__(self, editing):
        self.editing = editing
        self.shell = editing.shell
        self._sent: Path | None = None  # the last exported folder, where it was downloaded

    async def replace(self, region: dict) -> None:
        width, height = region["size"]
        paths = await pickers.pick_files(tr(f"Replace the region with ({width} × {height})", f"选择替换图片（{width} × {height}）",
                                            f"差し替える画像（{width} × {height}）"), PICTURES, multiple=False)
        if paths and self.shell.editor.doc.replace_region(region, Path(paths[0])):
            self.shell.notify("success", tr("Region replaced", "已替换图集部件", "領域を差し替えました"), region["name"])

    async def save(self, region: dict) -> None:
        doc = self.shell.editor.doc
        target = await pickers.pick_save(tr("Save the region", "保存图集部件", "領域を保存"), f"{safe_name(region['name'])}.png")
        if not target:
            return
        try:
            image, path = doc.region_image(region), Path(target).with_suffix(".png")
            await asyncio.to_thread(image.save, path)
        except REFUSED as exc:
            self.editing.failed(tr("Could not save", "保存失败", "保存できませんでした"), exc)
            return
        await self.shell.saved(tr("Region saved", "图集部件已保存", "領域を保存しました"), path)

    async def export_psd(self) -> None:
        folder = await pickers.pick_target(tr("Export the PSD to", "将 PSD 导出到", "PSD の書き出し先"))
        if not folder:
            return
        target = free_path(Path(folder), f"{safe_name(self.shell.editor.state.name)} atlas")
        try:
            await self.shell.editor.doc.export_psd(target)
        except REFUSED as exc:
            self.editing.failed(tr("Export failed", "导出失败", "書き出しに失敗しました"), exc)
            return
        self._sent = target
        await self.shell.saved(tr("Atlas exported", "图集 PSD 已导出", "アトラスを書き出しました"), target,
                               tr("Paint in the PSD, then read it back here. Keep the files together.",
                                  "在 PSD 中绘制后回到此处写回；请保持文件夹内文件在一起。", "描いたあと、ここで読み込んでください。"))

    async def import_psd(self) -> None:
        paths = await pickers.pick_files(tr("Choose the edited PSD", "选择编辑后的 PSD", "編集した PSD を選択"), ["psd"], multiple=False)
        if not paths:
            return
        beside = Path(paths[0]).with_name(SIDECAR)
        if edition.remote() and self._sent is not None and (self._sent / SIDECAR).is_file():
            shutil.copyfile(self._sent / SIDECAR, beside)  # only the PSD came back
        try:
            names = await self.shell.editor.doc.import_psd(Path(paths[0]))
        except REFUSED as exc:
            self.editing.failed(tr("Could not read the PSD", "无法写回 PSD", "PSD を読み込めません"), exc)
            return
        if names:
            self.shell.notify("success", tr(f"{len(names)} regions changed", f"已写回 {len(names)} 个部件", f"{len(names)} 個の領域を更新しました"),
                              ", ".join(names[:12]))
        else:
            self.shell.notify("info", tr("Nothing was painted over", "PSD 中没有改动", "変更はありません"), Path(paths[0]).name)
