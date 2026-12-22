"""Asking for files and folders; '' or nothing when cancelled.

On the desktop these are the system's dialogs.  In the other editions chosen
files are copied to the app first, and results are written into a folder that
``Shell.saved`` offers as a download.
"""
from __future__ import annotations

from pathlib import Path

import flet as ft

from ... import edition
from . import transfer


async def pick_folder(title: str, *, keep: bool = False) -> str:
    """A folder to read. ``keep`` is for one the app comes back to later, like the library's."""
    if edition.remote():
        from ..components.folder_dialog import ask_folder

        return str(await ask_folder(title, keep=keep) or "")
    return str(await ft.FilePicker().get_directory_path(dialog_title=title) or "")


async def pick_target(title: str) -> str:
    """A folder to write results into."""
    if edition.remote():
        return str(transfer.outgoing())
    return str(await ft.FilePicker().get_directory_path(dialog_title=title) or "")


async def pick_save(title: str, file_name: str, folder: str = "") -> str:
    if edition.remote():
        return str(transfer.outgoing() / file_name)
    extension = file_name.rsplit(".", 1)[-1]
    return str(await ft.FilePicker().save_file(
        dialog_title=title, file_name=file_name, initial_directory=folder or None,
        file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=[extension]) or "")


async def pick_source(title: str) -> str:
    """One thing to open. A browser hands over single files, so there the files of a model are picked together."""
    paths = await pick_files(title, multiple=edition.remote())
    if len(paths) > 1:
        return str(Path(paths[0]).parent)
    return paths[0] if paths else ""


async def pick_files(title: str, extensions: list[str] | None = None, *, multiple: bool = True) -> list[str]:
    """Unity files often have no extension, so any file can be chosen unless ``extensions`` is given."""
    if edition.remote():
        return [str(p) for p in await transfer.receive(title, extensions, multiple, transfer.incoming())]
    files = await ft.FilePicker().pick_files(
        dialog_title=title, allow_multiple=multiple, allowed_extensions=extensions,
        file_type=ft.FilePickerFileType.CUSTOM if extensions else ft.FilePickerFileType.ANY)
    return [str(f.path) for f in files or () if f.path]
