"""Files between the user's browser and the server or browser edition (see app/edition.py).

``receive`` lets the user pick files and copies them here, ``deliver`` gives a
file or folder back as a download.  Whole folders come through a page of their
own (app/server/send.html): Flet's file dialog cannot choose one in a browser.
"""
from __future__ import annotations

import asyncio
import secrets
import shutil
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import flet as ft

from ... import edition
from ...i18n import tr
from ...paths import temp_dir
from ..tokens import Size, Space
from .dialogs import dismiss_dialog

STALLED = 120  # seconds without progress after which an upload counts as failed
UPLOAD_VALID = 3600  # seconds
PAGE = "send.html"


class Links:
    """What the edition's entry point provides."""

    offer: Callable[[Path], str] | None = None  # server: a private address for one file
    open_ticket: Callable[[str, Path, asyncio.Future], None]  # files sent with this ticket go into the folder
    close_ticket: Callable[[str], None]
    send_page: str = PAGE  # address of the page that sends folders
    roots: tuple[Path, ...] = ()  # server: folders of its disk the user may open


def incoming() -> Path:
    """A new folder for files that are needed only for now."""
    folder = temp_dir() / "incoming" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    return folder


def outgoing() -> Path:
    """A new folder for a result that is about to be downloaded."""
    folder = temp_dir() / "outgoing" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    return folder


def inside(folder: Path, name: str) -> Path:
    """Where a sent file goes; the name comes from another computer and may not lead out of ``folder``."""
    parts = [p for p in PurePosixPath(name.replace("\\", "/")).parts if p not in ("/", ".")]
    if not parts or ".." in parts or any(":" in p or "\0" in p for p in parts):
        raise ValueError(f"Not a usable file name: {name!r}")
    target = folder.joinpath(*parts)
    if not target.resolve().is_relative_to(folder.resolve()):
        raise ValueError(f"Not a usable file name: {name!r}")
    return target


class _Waiting:
    """A dialog with the progress of an upload."""

    def __init__(self, page: ft.Page, title: str):
        self.page, self.bar = page, ft.ProgressBar(value=None)
        self.dialog = ft.AlertDialog(modal=True, title=ft.Text(title), content=ft.Container(
            width=Size.DIALOG_MAX_WIDTH, content=ft.Column(tight=True, spacing=Space.SM, controls=[self.bar])))

    def __enter__(self) -> _Waiting:
        self.page.show_dialog(self.dialog)
        return self

    def show(self, part: float) -> None:
        self.bar.value = part
        self.bar.update()

    def __exit__(self, *_exc) -> None:
        dismiss_dialog(self.page, self.dialog)


async def receive(title: str, extensions: list[str] | None, multiple: bool, folder: Path) -> list[Path]:
    """The files the user picked, copied into ``folder``; empty when cancelled."""
    page = ft.context.page
    here = edition.in_browser()
    reports: asyncio.Queue[ft.FilePickerUploadEvent] = asyncio.Queue()
    picker = ft.FilePicker(on_upload=reports.put_nowait)
    files = await picker.pick_files(
        dialog_title=title, allow_multiple=multiple, allowed_extensions=extensions, with_data=here, cancel_upload_on_window_blur=False,
        file_type=ft.FilePickerFileType.CUSTOM if extensions else ft.FilePickerFileType.ANY)
    if not files:
        return []
    targets = {f.name: inside(folder, Path(f.name).name) for f in files}
    if here:
        for file in files:
            targets[file.name].write_bytes(file.bytes or b"")
        return list(targets.values())
    batch = folder.relative_to(temp_dir()).as_posix()
    total, parts = max(1, sum(f.size for f in files)), dict.fromkeys(targets, 0.0)
    sizes = {f.name: f.size for f in files}
    with _Waiting(page, tr("Uploading", "正在上传", "アップロード中")) as waiting:
        await picker.upload([ft.FilePickerUploadFile(
            id=f.id, name=f.name, upload_url=page.get_upload_url(f"{batch}/{targets[f.name].name}", UPLOAD_VALID)) for f in files])
        while any(part < 1 for part in parts.values()):
            try:
                report = await asyncio.wait_for(reports.get(), STALLED)
            except TimeoutError:
                raise OSError(tr("The upload stopped.", "上传中断。", "アップロードが中断しました。")) from None
            if report.error:
                raise OSError(f"{report.file_name}: {report.error}")
            parts[report.file_name] = report.progress or 0.0
            waiting.show(sum(sizes[n] * p for n, p in parts.items()) / total)
    return list(targets.values())


class FolderTicket:
    """One folder the user is about to send from the page ``send.html``."""

    def __init__(self, folder: Path):
        self.key = secrets.token_urlsafe(24)
        self.arrived: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        Links.open_ticket(self.key, folder, self.arrived)

    @property
    def address(self) -> str:
        return f"{Links.send_page}#{self.key}"

    def close(self) -> None:
        Links.close_ticket(self.key)
        self.arrived.cancel()


def pack(folder: Path) -> Path:
    target = outgoing() / f"{folder.name}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file() and not path.is_symlink():
                archive.write(path, Path(folder.name) / path.relative_to(folder))
    return target


async def wallpaper(path: Path | None = None) -> bool:
    if not edition.android_wallpaper():
        raise OSError("This Android app does not include the wallpaper player")
    from ...wasm.android import preview

    return await preview(path)


async def deliver(path: Path) -> bool:
    """Start the download of a file; a folder becomes a ZIP."""
    if not path.exists():
        raise FileNotFoundError(f"{path.name} does not exist")
    if path.is_dir():
        path = await asyncio.to_thread(pack, path)
    if edition.android():
        from ...wasm.android import save

        try:
            return await save(path)
        finally:
            if path.is_relative_to(temp_dir() / "outgoing"):
                shutil.rmtree(path.parent, ignore_errors=True)
    if edition.in_browser():
        data = await asyncio.to_thread(path.read_bytes)
        if path.is_relative_to(temp_dir() / "outgoing"):
            shutil.rmtree(path.parent, ignore_errors=True)  # it would stay in memory
        await ft.FilePicker().save_file(file_name=path.name, src_bytes=data)
    else:
        await ft.UrlLauncher().launch_url(Links.offer(path), web_only_window_name="_self")
    return True
