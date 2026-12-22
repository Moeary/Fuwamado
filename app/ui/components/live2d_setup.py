"""Live2D in the browser edition: the user agrees to Live2D's terms and hands over their own Cubism Core."""
from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft
from flet_anim.live2d import license

from ...i18n import tr
from ..icons import AppIcon
from ..services import pickers
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..tokens import Size, Space
from .form import note

SDK_PAGE = "https://www.live2d.com/en/sdk/download/web/"
CORE_FILE = "live2dcubismcore.min.js"


def _link(text: str, url: str) -> ft.Control:
    return ft.TextButton(text, icon=AppIcon.REVEAL, url=ft.Url(url, target=ft.UrlTarget.BLANK))


@ft.component
def _SetupForm(on_choose):
    shell = use_shell()
    agreed, set_agreed = ft.use_state(False)
    return ft.Column(tight=True, width=Size.DIALOG_MAX_WIDTH, spacing=Space.MD, controls=[
        note(shell, tr(f"Live2D's Cubism Core is not part of Fuwamado. Download the Cubism SDK for Web from Live2D yourself, unpack it, and choose Core/{CORE_FILE}. "
                       "The file stays in this browser.",
                       f"Fuwamado 不含 Live2D 的 Cubism Core。请自行从 Live2D 官网下载 Cubism SDK for Web，解压后选择其中的 Core/{CORE_FILE}。文件只保存在本浏览器中。",
                       f"Live2D の Cubism Core は Fuwamado に含まれません。公式サイトから Cubism SDK for Web をダウンロードして展開し、Core/{CORE_FILE} を選んでください。"
                       "ファイルはこのブラウザーにのみ保存されます。")),
        ft.Column(tight=True, spacing=0, controls=[
            _link("Cubism SDK for Web", SDK_PAGE), *(_link(name.split(" (")[0], url) for name, url in license.AGREEMENTS.items())]),
        ft.Checkbox(value=agreed, on_change=lambda e: set_agreed(e.control.value), label=tr(
            "I have read both agreements and accept them", "我已阅读并接受以上两份协议", "両方の契約を読み、同意します")),
        ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.page.pop_dialog()),
            ft.FilledButton(tr("Choose the file…", "选择文件…", "ファイルを選択…"), icon=AppIcon.OPEN_FILE, disabled=not agreed,
                            on_click=lambda _e: on_choose())]),
    ])


async def set_up(page: ft.Page) -> bool:
    """True once a Core is stored. ValueError when the chosen file is something else."""
    from ...wasm import live2d  # only importable in a browser

    answer: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

    def choose() -> None:
        if not answer.done():
            answer.set_result(True)
            page.pop_dialog()

    title = tr("Set up Live2D", "启用 Live2D", "Live2D を有効化")
    page.show_dialog(ft.AlertDialog(scrollable=True, title=ft.Text(title), on_dismiss=lambda _e: answer.done() or answer.set_result(False),
                                    content=component_content(_SetupForm, choose)))
    if not await answer or not (files := await pickers.pick_files(title, ["js"], multiple=False)):
        return False
    await live2d.set_up(Path(files[0]).read_bytes())
    return True
