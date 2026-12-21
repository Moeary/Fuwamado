"""The system's dialogs for files and folders; '' when cancelled."""
from __future__ import annotations

import flet as ft

MODEL_EXTENSIONS = ["json", "skel", "bytes"]


async def pick_folder(title: str) -> str:
    return str(await ft.FilePicker().get_directory_path(dialog_title=title) or "")


async def pick_model(title: str) -> str:
    files = await ft.FilePicker().pick_files(
        dialog_title=title, file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=MODEL_EXTENSIONS)
    return str(files[0].path or "") if files else ""


async def pick_save(title: str, file_name: str, folder: str = "") -> str:
    extension = file_name.rsplit(".", 1)[-1]
    return str(await ft.FilePicker().save_file(
        dialog_title=title, file_name=file_name, initial_directory=folder or None,
        file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=[extension]) or "")


async def pick_files(title: str, extensions: list[str] | None = None, *, multiple: bool = True) -> list[str]:
    """Unity files often have no extension, so any file can be chosen unless ``extensions`` is given."""
    files = await ft.FilePicker().pick_files(
        dialog_title=title, allow_multiple=multiple, allowed_extensions=extensions,
        file_type=ft.FilePickerFileType.CUSTOM if extensions else ft.FilePickerFileType.ANY)
    return [str(f.path) for f in files or () if f.path]
