"""Root of the interface: the navigation beside the current page, or below it on a phone."""
from __future__ import annotations

import flet as ft

from .. import edition
from ..paths import is_packaged, windows_portable
from . import routes
from .components.navigation import build_bar, build_rail
from .pages.arrange import ArrangePage
from .pages.desktop import DesktopPage
from .pages.editor import EditorPage
from .pages.extract import ExtractPage
from .pages.library import LibraryPage
from .pages.settings import SettingsPage
from .pages.toolbox import ToolboxPage
from .pages.tools import ToolsPage
from .pages.viewer import ViewerPage
from .services import own_client
from .shell import Shell
from .stores.app_state import ShellContext, register_shell
from .theme import palette_for

PAGES = {routes.LIBRARY: LibraryPage, routes.VIEWER: ViewerPage, routes.EDITOR: EditorPage,
         routes.DESKTOP: DesktopPage, routes.TOOLS: ToolboxPage, routes.TOOL: ToolsPage,
         routes.EXTRACT: ExtractPage, routes.SETTINGS: SettingsPage}


def _page(shell, destination):
    """The arrangement page covers the same mounted stage, including across breakpoints."""
    arranging = destination == routes.ARRANGE
    host = shell.stage if arranging else destination
    body = PAGES[host]()
    if host in routes.STAGE:
        layers = [ft.Container(left=0, top=0, right=0, bottom=0, ignore_interactions=arranging,
                               content=ft.Semantics(hidden=arranging, exclude_semantics=arranging, content=body))]
        if arranging:
            layers.append(ft.Container(left=0, top=0, right=0, bottom=0, key="arrangement",
                                       bgcolor=palette_for(shell.page).surface, content=ArrangePage(host)))
        body = ft.Stack(expand=True, controls=layers)
    return ft.Container(expand=True, key=host, content=body)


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
                _page(shell, destination),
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

    own_client.use(packaged=is_packaged() and not windows_portable())

    async def on_window_event(event: ft.WindowEvent) -> None:
        if event.type == ft.WindowEventType.CLOSE:
            await shell.resident.request_close()
        elif event.type == ft.WindowEventType.RESTORE:
            await shell.resident.restored()

    page.window.prevent_close = True
    page.window.on_event = on_window_event
    page.update()
    return shell
