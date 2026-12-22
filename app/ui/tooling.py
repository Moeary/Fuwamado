"""What the buttons of the tools page do: ask for files and names, run the job, say how it went."""
from __future__ import annotations

import asyncio
import shutil
import uuid
from pathlib import Path

import flet as ft

from .. import edition
from ..bootstrap import temp_dir
from ..core import psd_moved
from ..i18n import tr
from ..studio.live2dviewer_mod_project import PROJECT_FILE_NAME
from . import routes
from .components.psd_dialogs import show_comparison
from .components.tool_dialogs import show_guide, show_mapping
from .services import pickers
from .services.dialogs import confirm, prompt_text
from .stores.mod import folder as mod_folder
from .stores.tools import MOD


class Tooling:
    def __init__(self, shell):
        self.shell = shell

    @property
    def tools(self):
        return self.shell.tools

    def _run(self, action, *args) -> None:
        self.shell.page.run_task(action, *args)

    async def copy(self, text: str) -> None:
        await ft.Clipboard().set(text)
        self.shell.notify("success", tr("Copied", "已复制", "コピーしました"))

    # ── Spine conversion ─────────────────────────────────────────────────────

    async def add_skeletons(self, *, folder: bool = False) -> None:
        title = tr("Add Spine skeletons", "添加 Spine 骨骼", "Spine スケルトンを追加")
        skeletons, beside = ("json", "skel", "bytes"), ("atlas", "png", "jpg", "jpeg", "webp")
        if folder:
            paths = [p for p in [await pickers.pick_folder(title)] if p]
        else:  # the desktop finds the atlas and pictures beside a skeleton; elsewhere they are sent with it
            kinds = [*skeletons, *beside] if edition.remote() else [*skeletons]
            paths = [p for p in await pickers.pick_files(title, kinds) if p.lower().rsplit(".", 1)[-1] in skeletons]
        if not paths:
            return
        added = await self.shell.attempt(tr("Could not read the files", "无法读取文件", "ファイルを読み取れません"), self.tools.convert.add(paths))
        if added == 0:
            self.shell.notify("info", tr("No new skeleton found", "没有找到新的骨骼文件", "新しいスケルトンはありません"), paths[0])

    async def pick_convert_output(self) -> None:
        if folder := await pickers.pick_folder(tr("Save conversions in", "转换结果保存到", "変換結果の保存先")):
            self.tools.convert.state.output = folder

    async def convert(self) -> None:
        done = await self.shell.attempt(tr("Conversion failed", "转换失败", "変換に失敗しました"), self.tools.convert.start())
        if done is not None and any(done):
            good, bad = done
            self.shell.notify("warning" if bad else "success", tr("Conversion finished", "转换完成", "変換が完了しました"),
                              tr(f"{good} converted, {bad} failed", f"成功 {good} 个，失败 {bad} 个", f"成功 {good} 件、失敗 {bad} 件"))

    # ── ViewerEX packages ────────────────────────────────────────────────────

    async def _mod(self, title: str, work):
        return await self.shell.attempt(title, work)

    async def create_mod(self) -> None:
        name = await prompt_text(self.shell.page, tr("New project", "新建工程", "新規プロジェクト"), tr("Name", "名称", "名前"),
                                 confirm_label=tr("Create", "创建", "作成"))
        if name and name.strip():
            await self._mod(tr("Could not create the project", "无法创建工程", "プロジェクトを作成できません"), self.tools.mod.create(name.strip()))

    async def open_mod(self, file: Path | None = None) -> None:
        if file is None:
            paths = await pickers.pick_files(tr(f"Open {PROJECT_FILE_NAME}", f"打开 {PROJECT_FILE_NAME}", f"{PROJECT_FILE_NAME} を開く"),
                                             ["json"], multiple=False)
            if not paths:
                return
            file = Path(paths[0])
        await self._mod(tr("Could not open the project", "无法打开工程", "プロジェクトを開けません"), self.tools.mod.open(file))

    async def rename_mod(self) -> None:
        mod = self.tools.mod
        name = await prompt_text(self.shell.page, tr("Rename the project", "重命名工程", "プロジェクト名を変更"), tr("Name", "名称", "名前"),
                                 confirm_label=tr("Rename", "重命名", "変更"), value=mod.project.project_name)
        if name and name.strip() and name.strip() != mod.project.project_name:
            self.shell.try_now(tr("Could not rename", "重命名失败", "名前を変更できません"), mod.rename, name.strip())

    async def delete_mod(self) -> None:
        mod = self.tools.mod
        if await confirm(self.shell.page, tr("Delete the project's files?", "删除工程文件？", "プロジェクトを削除しますか？"), str(mod.project.project_dir),
                         informative=tr("This cannot be undone. The original models and earlier exports elsewhere stay.",
                                        "无法撤销。原始模型与导出到别处的结果不受影响。", "元に戻せません。元のモデルと別の場所への書き出しは残ります。"),
                         confirm_label=tr("Delete", "删除", "削除"), danger=True):
            await self._mod(tr("Could not delete", "删除失败", "削除できません"), mod.delete())

    async def add_mod_models(self, *, folder: bool = False) -> None:
        title = tr("Add models, packages or pictures", "添加模型、资源包或图片", "モデル・パッケージ・画像を追加")
        paths = [await pickers.pick_folder(title)] if folder else await pickers.pick_files(title)
        if paths := [p for p in paths if p]:
            await self._mod(tr("Could not import", "导入失败", "読み込めませんでした"), self.tools.mod.add(paths))

    async def move_mod_model(self, model_id: str, index: int) -> None:
        await self._mod(tr("Could not change the order", "无法调整顺序", "順序を変更できません"), self.tools.mod.move(model_id, index))

    def remove_mod_model(self, model_id: str) -> None:
        self.shell.try_now(tr("Could not remove", "无法移除", "外せません"), self.tools.mod.remove, model_id)

    def map_mod_model(self, model: dict) -> None:
        mod = self.tools.mod
        show_mapping(self.shell, model["skin_name"], mod.textures(mod.models[0]), mod.textures(model), mod.mapping(model),
                     lambda mapping: self.shell.try_now(tr("Could not save", "保存失败", "保存できませんでした"), mod.map, model["id"], mapping))

    async def preview_mod(self, model_id: str) -> None:
        path = await self._mod(tr("Could not prepare the preview", "无法生成预览", "プレビューを準備できません"), self.tools.mod.preview(model_id))
        if path is not None:
            await self.shell.open_model(path)

    async def export_mod(self) -> None:
        mod = self.tools.mod
        target = await self._mod(tr("Export failed", "导出失败", "書き出しに失敗しました"), mod.export(mod_folder() / "exports"))
        if target is not None and edition.remote():
            await self.shell.saved(tr("Package exported", "换装包已导出", "パッケージを書き出しました"), target)
        elif target is not None:
            self.shell.notify("success", tr("Package exported", "换装包已导出", "パッケージを書き出しました"), str(target),
                              tr("Show", "打开", "表示"), lambda: self._run(self.shell.reveal, target))

    async def send_skin(self, skin: dict) -> None:
        """A skin of the editor goes into the open project, or into a new one."""
        mod, editor = self.tools.mod, self.shell.editor
        title = tr("Could not add the skin", "无法加入换装工程", "スキンを追加できません")
        work = temp_dir() / f"skin-{uuid.uuid4().hex}"
        work.parent.mkdir(parents=True, exist_ok=True)
        try:
            if await self.shell.attempt(title, editor.doc.look.export_skin(skin["id"], work)) is None:
                return
            if mod.project is None:
                await self._mod(title, mod.create(editor.state.name))
            if mod.project is None or await self._mod(title, mod.add([work], {work: skin["name"]})) is None:
                return
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self.shell.notify("success", tr("Added to the click-to-change project", "已加入换装工程", "着せ替えプロジェクトに追加しました"),
                          f"{mod.project.project_name} · {skin['name']}", tr("Open", "前往", "開く"), self.show_mod)

    def show_mod(self) -> None:
        self.tools.show(MOD)
        self.shell.select(routes.TOOLS)

    # ── PSDs ─────────────────────────────────────────────────────────────────

    async def add_psds(self) -> None:
        if edition.remote():
            await self._receive_psds()
        else:
            self.tools.psd.add(await pickers.pick_files(tr("Add PSD files", "添加 PSD 文件", "PSD を追加"), ["psd"]))

    async def _receive_psds(self) -> None:
        """A PSD needs the unchanged model of its project, so the whole project folder is sent."""
        folder = await pickers.pick_folder(tr("Add a PSD project folder", "添加 PSD 工程文件夹", "PSD プロジェクトのフォルダーを追加"))
        if not folder:
            return
        root = Path(folder).resolve()
        if root.is_relative_to(temp_dir().resolve()):
            good, bad = await asyncio.to_thread(psd_moved.receive, root)
        else:  # a shared folder of the server: nothing moved, and nothing in it is changed
            good, bad = sorted(root.rglob("*.psd")), []
        self.tools.psd.add(good)
        if bad or not good:
            self.shell.notify("warning", tr("Some PSDs cannot be used", "部分 PSD 无法使用", "使えない PSD があります") if good
                              else tr("No usable PSD found", "没有找到可用的 PSD", "使える PSD がありません"),
                              tr("Send the whole project folder, with its snapshots folder and the .lpkpsd.json files.",
                                 "请发送完整的工程文件夹，其中须有 snapshots 文件夹与 .lpkpsd.json。",
                                 "snapshots フォルダーと .lpkpsd.json を含むプロジェクト全体を送ってください。"))

    async def pick_metadata(self) -> None:
        paths = await pickers.pick_files(tr("Choose its .lpkpsd.json", "选择对应的 .lpkpsd.json", "対応する .lpkpsd.json を選択"), ["json"], multiple=False)
        if paths:
            self.tools.psd.state.metadata = Path(paths[0])

    async def pick_psd_output(self) -> None:
        if folder := await pickers.pick_folder(tr("Save the textures in", "贴图保存到", "テクスチャの保存先")):
            self.tools.psd.state.output = folder

    async def write_back(self) -> None:
        outcome = await self.shell.attempt(tr("Could not write the PSD back", "PSD 回写失败", "PSD を書き戻せませんでした"), self.tools.psd.write_back())
        if outcome is not None:
            await self.shell.saved(tr("Textures written", "贴图已生成", "テクスチャを書き出しました"), outcome.path)

    async def compare(self) -> None:
        report = await self.shell.attempt(tr("Could not compare", "对比失败", "比較できませんでした"), self.tools.psd.compare())
        if report is not None:
            show_comparison(self.shell, report, lambda: self.shell.page.run_thread(shutil.rmtree, report["folder"], True))

    # ── MCP ──────────────────────────────────────────────────────────────────

    async def pick_workspace(self) -> None:
        if folder := await pickers.pick_folder(tr("Folder for the assistant's results", "AI 输出工作区", "AI の出力フォルダー")):
            self.tools.mcp.set_workspace(folder)

    async def copy_config(self) -> None:
        if (text := self.shell.try_now(tr("Could not make the configuration", "无法生成配置", "設定を作成できません"), self.tools.mcp.config)) is not None:
            await self.copy(text)

    async def show_guide(self) -> None:
        text = await self.shell.attempt(tr("Could not make the guide", "无法生成指南", "ガイドを作成できません"), self.tools.mcp.guide())
        if text is not None:
            show_guide(self.shell, text, lambda: self._run(self.copy, text), lambda: self._run(self._save_guide, text))

    async def _save_guide(self, text: str) -> None:
        if target := await pickers.pick_save(tr("Save the guide", "保存指南", "ガイドを保存"), "animation-mcp-guide.md"):
            if self.shell.try_now(tr("Could not save", "保存失败", "保存できませんでした"), Path(target).write_text, text, "utf-8") is not None:
                self.shell.notify("success", tr("Saved", "已保存", "保存しました"), target)
