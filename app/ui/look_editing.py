"""What the buttons of the appearance tab do: skins, textures and PSDs."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from .. import edition
from ..core.animation_render import safe_name
from ..i18n import tr
from .components.psd_dialogs import show_comparison, show_match, show_psd_export, show_write_back
from .components.tool_dialogs import show_package
from .services import pickers
from .services.dialogs import confirm, prompt_text
from .stores.appearance import PsdExport
from .stores.jobs import free_path

PICTURES = ["png", "webp", "jpg", "jpeg", "bmp", "tga"]


class LookEditing:
    def __init__(self, editing):
        self.editing = editing
        self.shell = editing.shell

    @property
    def look(self):
        return self.shell.editor.doc.look

    async def _ask_name(self, title: str, label: str, value: str = "") -> str:
        text = await prompt_text(self.shell.page, title, tr("Name", "名称", "名前"), confirm_label=label, value=value)
        return (text or "").strip()

    async def _try(self, title: str, work):
        return await self.shell.attempt(title, work)

    # ── skins ────────────────────────────────────────────────────────────────

    async def capture_skin(self) -> None:
        name = await self._ask_name(tr("Keep the textures as a skin", "将当前贴图存为皮肤", "現在のテクスチャをスキンにする"), tr("Save", "保存", "保存"))
        if name:
            self.look.capture(name)

    async def rename_skin(self, skin: dict) -> None:
        name = await self._ask_name(tr("Rename the skin", "重命名皮肤", "スキンの名前を変更"), tr("Rename", "重命名", "変更"), skin["name"])
        if name and name != skin["name"]:
            self.look.rename(skin["id"], name)

    async def remove_skin(self, skin: dict) -> None:
        if await confirm(self.shell.page, tr("Delete the skin?", "删除此皮肤？", "スキンを削除しますか？"), skin["name"],
                         informative=tr("Undo brings it back.", "可以撤销。", "元に戻せます。"), confirm_label=tr("Delete", "删除", "削除"), danger=True):
            self.look.remove(skin["id"])

    async def import_skin(self, *, folder: bool = False) -> None:
        title = tr("Import a skin from a model, package or picture", "从模型、资源包或图片导入皮肤", "モデル・パッケージ・画像からスキンを読み込む")
        source = await (pickers.pick_folder(title) if folder else pickers.pick_source(title))
        if not source:
            return
        path = Path(source)
        found = await self._try(tr("Could not read the textures", "无法读取贴图", "テクスチャを読み込めません"), self.look.inspect(path))
        if found:
            show_match(self.shell, found, path.name.split(".")[0], self.look.session.texture_sizes,
                       lambda name, mapping: self.look.import_skin(path, name, mapping))

    async def export_skin(self, skin: dict) -> None:
        folder = await pickers.pick_target(tr("Export the model with this skin to", "将带此皮肤的模型导出到", "このスキンのモデルの書き出し先"))
        if folder:
            target = free_path(Path(folder), safe_name(f"{self.shell.editor.state.name} {skin['name']}"))
            if await self._try(tr("Export failed", "导出失败", "書き出しに失敗しました"), self.look.export_skin(skin["id"], target)):
                await self.shell.saved(tr("Model exported", "模型已导出", "モデルを書き出しました"), target)

    async def export_package(self) -> None:
        doc, look = self.shell.editor.doc, self.look
        areas = await asyncio.to_thread(look.triggers)
        chosen = doc.state.selection
        show_package(self.shell, look.skins(), look.session.skin_modified, areas, chosen[0] if len(chosen) == 1 else "",
                     lambda skins, trigger: self.shell.page.run_task(self._export_package, skins, trigger))

    async def _export_package(self, skins: tuple[str, ...], trigger: str | None) -> None:
        folder = await pickers.pick_target(tr("Export the package to", "将换装包导出到", "パッケージの書き出し先"))
        if not folder:
            return
        target = free_path(Path(folder), safe_name(f"{self.shell.editor.state.name} ViewerEX"))
        if await self._try(tr("Export failed", "导出失败", "書き出しに失敗しました"), self.look.export_package(skins, trigger, target)):
            await self.shell.saved(tr("Package exported", "换装包已导出", "パッケージを書き出しました"), target)

    # ── textures ─────────────────────────────────────────────────────────────

    async def replace_texture(self) -> None:
        paths = await pickers.pick_files(tr("Replace the texture with", "选择替换贴图", "差し替える画像"), PICTURES, multiple=False)
        if paths:
            self.look.replace_texture(Path(paths[0]))

    async def edit_texture(self) -> None:
        try:
            await self.look.edit_texture()
        except OSError as exc:
            self.editing.failed(tr("Could not open the picture", "无法打开图片", "画像を開けません"), exc)
            return
        self.shell.notify("info", tr("Opened the working texture", "已打开工作贴图", "作業用テクスチャを開きました"),
                          tr("Saving it in the other program updates the model here.", "在外部程序中保存后，此处会自动更新。", "保存すると自動的に反映されます。"))

    async def save_texture(self) -> None:
        target = await pickers.pick_save(tr("Save the texture", "保存贴图", "テクスチャを保存"), self.look.texture_path().with_suffix(".png").name)
        if target:
            path = Path(target).with_suffix(".png")
            await self._try(tr("Could not save", "保存失败", "保存できませんでした"), self.look.save_texture(path))
            if path.is_file():
                await self.shell.saved(tr("Texture saved", "贴图已保存", "テクスチャを保存しました"), path)

    # ── PSDs ─────────────────────────────────────────────────────────────────

    def export_psd(self, *, selected: bool = False) -> None:
        doc, run = self.shell.editor.doc, self.shell.page.run_task
        name = self.shell.editor.state.name
        number = len(self.look.psds()) + 1
        show_psd_export(self.shell, f"{name} {number}" if number > 1 else name, len(doc.state.selection), selected,
                        lambda wanted: run(self._export_psd, wanted))

    async def _export_psd(self, wanted: PsdExport) -> None:
        path = await self._try(tr("Could not export the PSD", "PSD 导出失败", "PSD を書き出せませんでした"), self.look.export_psd(wanted))
        if path is not None and edition.remote():
            await self.shell.saved(tr("PSD exported", "PSD 已导出", "PSD を書き出しました"), path,
                                   tr("Edit it, send it back here, then write it back.", "修改后在此上传替换，再点击回写。",
                                      "編集したらここで送り返し、書き戻してください。"))
        elif path is not None:
            self.shell.notify("success", tr("PSD exported", "PSD 已导出", "PSD を書き出しました"),
                              tr("Edit and save it, then write it back.", "编辑并保存后，点击回写。", "編集・保存してから書き戻してください。"),
                              tr("Edit", "编辑", "編集"), lambda: self.shell.page.run_task(self.edit_psd, path))

    async def edit_psd(self, path: Path) -> None:
        try:
            await self.look.edit_psd(path)
        except OSError as exc:
            self.editing.failed(tr("Could not open the PSD", "无法打开 PSD", "PSD を開けません"), exc)

    async def replace_psd(self, path: Path) -> None:
        """Take the edited PSD back where the page is on another computer."""
        paths = await pickers.pick_files(tr("Send the edited PSD", "上传编辑后的 PSD", "編集した PSD を送る"), ["psd"], multiple=False)
        if paths and await self._try(tr("This is not a PSD", "无法读取 PSD", "PSD を読み取れません"), self.look.replace_psd(path, Path(paths[0]))):
            self.shell.notify("success", tr("PSD replaced", "PSD 已更新", "PSD を更新しました"), path.name)

    def write_back(self, first: Path | None = None) -> None:
        show_write_back(self.shell, self.look.psds(), first,
                        lambda paths, name, shared: self.shell.page.run_task(self._write_back, paths, name, shared))

    async def _write_back(self, paths: tuple[Path, ...], name: str, shared: bool) -> None:
        outcome = await self._try(tr("Could not write the PSD back", "PSD 回写失败", "PSD を書き戻せませんでした"),
                                  self.look.write_back(paths, name, allow_shared=shared))
        if outcome is not None:
            comparable = len(paths) == 1
            self.shell.notify("success", tr("The new skin is on", "已生成并应用新皮肤", "新しいスキンを適用しました"),
                              tr("Also changed: ", "同时影响：", "同時に変更：") + ", ".join(outcome.affected) if outcome.affected else name,
                              tr("Compare", "对比", "比較") if comparable else "",
                              (lambda: self.shell.page.run_task(self.compare, outcome.token)) if comparable else None)

    async def use_version(self, version) -> None:
        await self._try(tr("Could not use this version", "无法使用此版本", "このバージョンを使用できません"), self.look.use_version(version.token, version.name))

    async def compare(self, token: str) -> None:
        report = await self._try(tr("Could not compare", "对比失败", "比較できませんでした"), self.look.compare(token))
        if report is not None:
            show_comparison(self.shell, report, lambda: self.shell.page.run_thread(shutil.rmtree, report["folder"], True))


__all__ = ["LookEditing"]
