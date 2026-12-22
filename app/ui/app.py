"""Root of the interface: the navigation beside the current page, or below it on a phone."""
from __future__ import annotations

import flet as ft

from .. import edition
from ..paths import is_packaged
from . import routes
from .components.navigation import build_bar, build_rail
from .pages.editor import EditorPage
from .pages.extract import ExtractPage
from .pages.library import LibraryPage
from .pages.settings import SettingsPage
from .pages.tools import ToolsPage
from .pages.viewer import ViewerPage
from .services import own_client
from .shell import Shell
from .stores.app_state import ShellContext, register_shell

PAGES = {routes.LIBRARY: LibraryPage, routes.VIEWER: ViewerPage, routes.EDITOR: EditorPage,
         routes.EXTRACT: ExtractPage, routes.TOOLS: ToolsPage, routes.SETTINGS: SettingsPage}


@ft.component
def App(shell: Shell):
    ft.use_state(shell.state)
    destination = shell.state.destination

    def body() -> ft.Control:
        beside = not shell.state.immersive and not shell.state.layout.compact
        return ft.Column(expand=True, spacing=0, controls=[
            ft.Row(expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                build_rail(shell, visible=beside),
                ft.VerticalDivider(width=1, visible=beside),
                ft.Container(expand=True, key=destination, content=PAGES[destination]()),
            ]),
            build_bar(shell, visible=not shell.state.immersive and shell.state.layout.compact)])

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

    if is_packaged():
        own_client.use()

    async def on_window_event(event: ft.WindowEvent) -> None:
        if event.type == ft.WindowEventType.CLOSE:
            await shell.close()

    page.window.prevent_close = True
    page.window.on_event = on_window_event
    page.update()
    return shell
