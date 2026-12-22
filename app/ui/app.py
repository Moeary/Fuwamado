"""Root of the interface: the navigation rail beside the current page."""
from __future__ import annotations

import flet as ft

from .. import edition
from . import routes
from .components.navigation import build_rail
from .pages.editor import EditorPage
from .pages.extract import ExtractPage
from .pages.library import LibraryPage
from .pages.settings import SettingsPage
from .pages.tools import ToolsPage
from .pages.viewer import ViewerPage
from .shell import Shell
from .stores.app_state import ShellContext, register_shell

PAGES = {routes.LIBRARY: LibraryPage, routes.VIEWER: ViewerPage, routes.EDITOR: EditorPage,
         routes.EXTRACT: ExtractPage, routes.TOOLS: ToolsPage, routes.SETTINGS: SettingsPage}


@ft.component
def App(shell: Shell):
    ft.use_state(shell.state)
    destination = shell.state.destination

    def body() -> ft.Control:
        return ft.Row(expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            build_rail(shell),
            ft.VerticalDivider(width=1, visible=not shell.state.immersive),
            ft.Container(expand=True, key=destination, content=PAGES[destination]()),
        ])

    return ShellContext(shell, body)


def mount(page: ft.Page, *, size: tuple[float, float], theme_override: str = "",
          language_override: str = "") -> Shell:
    shell = Shell(page, size=size, theme_override=theme_override, language_override=language_override)
    register_shell(shell)
    page.on_resize = shell.on_resize
    page.on_platform_brightness_change = shell.sync_brightness
    page.on_keyboard_event = shell.on_key
    shell.apply_theme()
    page.render(App, shell)
    if edition.remote():
        page.update()
        return shell

    async def on_window_event(event: ft.WindowEvent) -> None:
        if event.type == ft.WindowEventType.CLOSE:
            await shell.close()

    page.window.prevent_close = True
    page.window.on_event = on_window_event
    page.update()
    return shell
