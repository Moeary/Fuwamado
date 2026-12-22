"""The extraction page: the queue of packages, the running batch, its log and Steam's Workshop folder."""
from __future__ import annotations

import asyncio
import logging
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path

import flet as ft

from ...config import app_config
from ...core.results import results_dir
from ...i18n import tr
from ...studio import tool_install, toolchain
from ...studio.assetstudio_cli import AssetStudioCLI
from ...studio.extract.batch import run_extraction_batch
from ...studio.extract.models import ExtractItemResult, ExtractMode, ExtractSourceType
from ...studio.extract.planner import ExtractTaskPlan, analyze_sources
from ...studio.spine_converter import SpineConversionOptions
from ...studio.steam_integration import SteamIntegration
from ..services.notify import notice

_log = logging.getLogger(__name__)

FILES, WORKSHOP = "files", "workshop"
READY, RUNNING, DONE, FAILED, SKIPPED = "ready", "running", "done", "failed", "skipped"
CHECKED_LIVE2D, CHECKED_NONE, CHECK_FAILED = "live2d", "none", "check-failed"  # results of a deep check
LOG_LINES = 400
LOG_INTERVAL = 0.2  # seconds; a big package logs hundreds of lines


@dataclass(frozen=True)
class Task:
    plan: ExtractTaskPlan
    enabled: bool = True
    status: str = READY
    message: str = ""
    output: Path | None = None
    checked: str = ""


@dataclass(frozen=True)
class WorkshopItem:
    id: str
    folder: Path
    title: str
    description: str
    packages: tuple[Path, ...]
    size: int
    picture: str


@ft.observable
@dataclass
class ExtractState:
    source: str = FILES
    tasks: tuple[Task, ...] = ()
    analyzing: bool = False
    running: bool = False
    stopping: bool = False
    checking: bool = False
    progress: float = 0.0
    summary: str = ""
    log: tuple[tuple[str, str], ...] = ()  # (level, line)
    textures_only: bool = False
    convert: bool = False
    output: str = ""
    installing: float | None = None  # AssetStudio's download, 0–1
    workshop: tuple[WorkshopItem, ...] | None = None  # None until scanned
    workshop_path: str = ""
    scanning: bool = False
    chosen: tuple[str, ...] = ()  # ids of the chosen Workshop items


def output_of(item: ExtractItemResult) -> Path | None:
    """The one folder a package's models are in, or their parent."""
    children = list(dict.fromkeys(c.output_dir for c in item.children if c.success and c.output_dir))
    return children[0] if len(children) == 1 else item.output_dir


def has_live2d(paths) -> bool:
    return any(p.suffix.lower() in (".moc", ".moc3") or p.name.lower().endswith(("model.json", ".model3.json"))
               for p in paths)


class ExtractStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = ExtractState(
            textures_only=app_config.get("textures_only"), convert=app_config.get("convert_after_extract"),
            output=results_dir("extracted"))
        self._configs: tuple[Path, ...] = ()
        self._stop = False
        self._lines: list[tuple[str, str]] = []
        self._logged = 0.0

    # ── the queue ────────────────────────────────────────────────────────────

    @property
    def busy(self) -> bool:
        state = self.state
        return state.running or state.analyzing or state.checking

    async def add(self, paths: list[str | Path]) -> int:
        """Look into packages and folders and queue what is new; returns how many."""
        if not paths or self.busy:
            return 0
        self.state.analyzing = True
        try:
            plans, configs = await asyncio.to_thread(analyze_sources, list(paths))
        except Exception as exc:
            _log.exception("Could not read %s", paths)
            notice(self.shell.page, "error", tr("Could not read the files", "无法读取文件", "ファイルを読み取れません"), str(exc))
            return 0
        finally:
            self.state.analyzing = False
        known = {task.plan.path for task in self.state.tasks}
        new = tuple(Task(plan, enabled=plan.runnable, status=READY if plan.runnable else SKIPPED) for plan in plans if plan.path not in known)
        self._configs = tuple(dict.fromkeys((*self._configs, *configs)))
        self.state.tasks += new
        return len(new)

    def toggle(self, path: Path, enabled: bool) -> None:
        self._update(path, enabled=enabled)

    def remove(self, path: Path) -> None:
        self.state.tasks = tuple(t for t in self.state.tasks if t.plan.path != path)

    def clear(self) -> None:
        self._configs = ()
        self.state.tasks = ()
        self.state.summary = ""
        self.state.progress = 0.0

    def _update(self, path: Path, **changes) -> None:
        self.state.tasks = tuple(replace(t, **changes) if t.plan.path == path else t for t in self.state.tasks)

    # ── options ──────────────────────────────────────────────────────────────

    def set_source(self, value: str) -> None:
        self.state.source = value

    def set_textures_only(self, value: bool) -> None:
        app_config.set("textures_only", value)
        self.state.textures_only = value

    def set_convert(self, value: bool) -> None:
        app_config.set("convert_after_extract", value)
        self.state.convert = value

    def set_output(self, folder: str) -> None:
        self.state.output = folder

    def conversion(self) -> SpineConversionOptions:
        return SpineConversionOptions(
            enabled=self.state.convert and not self.state.textures_only,
            target_version=app_config.get("convert_target"), output_format=app_config.get("convert_format"),
            converter_path=toolchain.spine_converter_library(), create_project=app_config.get("convert_project"),
            editor_path=toolchain.find_spine_editor())

    # ── the batch ────────────────────────────────────────────────────────────

    def wanted(self) -> tuple[Task, ...]:
        return tuple(t for t in self.state.tasks if t.enabled and t.plan.runnable)

    def has_unity(self) -> bool:
        return any(t.plan.source_type == ExtractSourceType.UNITY for t in self.wanted())

    def needs_tools(self) -> bool:
        """Unity files wait for a program that is not here."""
        return self.has_unity() and bool(tool_install.missing())

    async def start(self) -> None:
        tasks = self.wanted()
        if not tasks or self.busy:
            return
        state = self.state
        chosen = {t.plan.path for t in tasks}
        state.tasks = tuple(replace(t, status=RUNNING if t.plan.path in chosen else SKIPPED, message="", output=None)
                            for t in state.tasks)
        state.running, state.stopping, state.progress, state.summary, state.log = True, False, 0.0, "", ()
        self._stop, self._lines = False, []
        loop = asyncio.get_running_loop()
        options = self.conversion()
        mode = ExtractMode.TEXTURES if state.textures_only else ExtractMode.FULL
        output = Path(state.output).expanduser()

        def progress(done: int, total: int) -> None:
            loop.call_soon_threadsafe(self._progress, done / total)

        def log(level: str, message: str) -> None:
            loop.call_soon_threadsafe(self._append, level, message)

        try:
            result = await asyncio.to_thread(
                run_extraction_batch, [t.plan.path for t in tasks], output, mode, config_files=list(self._configs),
                progress=progress, log=log, should_continue=lambda: not self._stop, spine_conversion=options)
        except Exception as exc:
            _log.exception("The extraction failed")
            state.tasks = tuple(replace(t, status=FAILED, message=str(exc)) if t.status == RUNNING else t
                                for t in state.tasks)
            notice(self.shell.page, "error", tr("Extraction failed", "解包失败", "展開に失敗しました"), str(exc))
            return
        finally:
            state.running = state.stopping = False
            self._flush()
        found = {item.source.resolve(): item for item in result.items}
        updated = []
        for task in state.tasks:
            item = found.get(task.plan.path)
            if item is not None:
                task = replace(task, status=DONE if item.success else FAILED, output=output_of(item) if item.success else None,
                               message=(item.message if item.success else item.error or item.message) or "")
            elif task.status == RUNNING:
                task = replace(task, status=SKIPPED)
            updated.append(task)
        state.tasks = tuple(updated)
        state.summary = tr(
            f"{result.success_count} of {result.total_count} extracted, {result.exported_count} result(s)",
            f"成功 {result.success_count} / {result.total_count}，共 {result.exported_count} 个结果",
            f"{result.success_count} / {result.total_count} 件成功、結果 {result.exported_count} 件")
        notice(self.shell.page, "warning" if result.has_failures else "success",
               tr("Extraction finished", "解包完成", "展開が完了しました"), state.summary)

    def stop(self) -> None:
        """After the package in work."""
        self._stop = True
        self.state.stopping = True

    def _progress(self, part: float) -> None:
        self.state.progress = part

    def _append(self, level: str, message: str) -> None:
        self._lines.extend((level, line) for line in str(message).splitlines() or [""])
        if time.monotonic() - self._logged >= LOG_INTERVAL:
            self._flush()

    def _flush(self) -> None:
        self._logged = time.monotonic()
        self.state.log = tuple(self._lines[-LOG_LINES:])

    # ── Unity ────────────────────────────────────────────────────────────────

    async def deep_check(self) -> None:
        """Export the queued Unity files to a temporary folder to see whether a Live2D model is inside."""
        tasks = [t for t in self.state.tasks if t.plan.source_type == ExtractSourceType.UNITY]
        if not tasks or self.busy:
            return

        def check(path: Path) -> tuple[str, str]:
            with tempfile.TemporaryDirectory(prefix="unity-check-", ignore_cleanup_errors=True) as folder:
                try:
                    exported = AssetStudioCLI().export_live2d(path, folder).exported_files
                except Exception as exc:
                    return CHECK_FAILED, str(exc)
                return (CHECKED_LIVE2D, "") if has_live2d(exported) else (CHECKED_NONE, "")

        self.state.checking = True
        try:
            for task in tasks:
                checked, message = await asyncio.to_thread(check, task.plan.path)
                changes = {} if checked == CHECK_FAILED else {"enabled": checked == CHECKED_LIVE2D}
                self._update(task.plan.path, checked=checked, message=message, **changes)
        finally:
            self.state.checking = False

    async def install_tools(self) -> None:
        if self.state.installing is not None:
            return
        self.state.installing = 0.0
        loop = asyncio.get_running_loop()
        shown = 0.0

        def progress(part: float) -> None:
            nonlocal shown
            if part - shown >= 0.01 or part == 1.0:
                shown = part
                loop.call_soon_threadsafe(self._installing, part)

        try:
            await asyncio.to_thread(tool_install.install, progress)
        except Exception as exc:
            _log.exception("Could not install AssetStudio")
            notice(self.shell.page, "error", tr("Download failed", "下载失败", "ダウンロードに失敗しました"), str(exc))
        else:
            notice(self.shell.page, "success", tr("AssetStudio is ready", "AssetStudio 已就绪", "AssetStudio の準備完了"))
        finally:
            self.state.installing = None

    def _installing(self, part: float) -> None:
        if self.state.installing is not None:
            self.state.installing = part

    # ── results ──────────────────────────────────────────────────────────────

    async def show_in_library(self, folder: Path) -> None:
        await self.shell.library.add_folder(str(folder))
        self.shell.select("library")

    # ── Steam Workshop ───────────────────────────────────────────────────────

    async def scan_workshop(self, folder: str = "") -> None:
        """``folder`` is Steam's folder, the Workshop folder or empty to look for Steam."""
        if self.state.scanning:
            return
        self.state.scanning = True

        def scan() -> tuple[str, tuple[WorkshopItem, ...]]:
            steam = SteamIntegration()
            path = None
            if chosen := folder or app_config.get("steam_path"):
                steam.steam_path = chosen
                path = steam.get_workshop_path(chosen) or chosen
            elif steam.find_steam_installation():
                path = steam.get_workshop_path()
            if not path:
                return "", ()
            return str(path), tuple(WorkshopItem(
                i["item_id"], Path(i["item_path"]), i["title"], i["description"], tuple(map(Path, i["lpk_files"])),
                i["size"], i["preview_image"] or "") for i in steam.scan_workshop_items(path))

        try:
            path, items = await asyncio.to_thread(scan)
            if folder:
                app_config.set("steam_path", folder)
            self.state.workshop_path, self.state.workshop, self.state.chosen = path, items, ()
        except Exception as exc:
            _log.exception("Could not scan the Workshop")
            self.state.workshop = ()
            notice(self.shell.page, "error", tr("Scan failed", "扫描失败", "スキャンに失敗しました"), str(exc))
        finally:
            self.state.scanning = False

    def choose(self, ids: tuple[str, ...]) -> None:
        self.state.chosen = ids

    async def queue_chosen(self) -> int:
        chosen = set(self.state.chosen)
        packages = [p for item in self.state.workshop or () if item.id in chosen for p in item.packages]
        added = await self.add(packages)
        self.state.chosen = ()
        return added

