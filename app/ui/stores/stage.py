"""What the preview and the editor share: a model in a stage that zooms and pans."""
from __future__ import annotations

import asyncio

import flet_anim as anim

from ... import edition
from ...config import app_config
from ...core.models import SPINE
from ...core.runtimes import LEFT_OUT, LICENSE_REQUIRED
from ...i18n import tr
from ...presentation.viewport import Stage, Viewport

STAGE_WAIT = 3.0  # seconds; the default size is used after it
STAGE_QUIET = 0.15  # seconds without a change
MAX_SIDE = 4096  # flet-anim's limit for a rendered side, in pixels


def runtime_message(kind: str, family: str | None, code: str, detail: str = "") -> str:
    """Why a model's runtime cannot be used."""
    if kind == SPINE:
        return tr(f"This model needs the Spine {family} runtime, which is not installed.",
                  f"此模型需要 Spine {family} 运行时，当前没有安装。",
                  f"このモデルには Spine {family} ランタイムが必要ですが、インストールされていません。")
    if edition.in_browser():
        if code == LEFT_OUT:
            return tr("This site was built without Live2D. Use the desktop app or the server edition.",
                      "此站点构建时未包含 Live2D，请使用桌面版或服务端版。",
                      "このサイトは Live2D を含まずに作られています。デスクトップ版またはサーバー版をお使いください。")
        return tr("Live2D needs the Cubism Core from the SDK for Web that you downloaded yourself.",
                  "播放 Live2D 需要你自行下载的 SDK for Web 中的 Cubism Core。",
                  "Live2D には、ご自身でダウンロードした SDK for Web の Cubism Core が必要です。")
    if edition.remote():
        return tr("Live2D is not set up on the server. Its owner can do that there: pixi run native-live2d",
                  "服务器尚未启用 Live2D，需由服务器的主人在服务器上执行 pixi run native-live2d。",
                  "サーバーで Live2D が有効になっていません。管理者がサーバー上で pixi run native-live2d を実行してください。")
    if code == LICENSE_REQUIRED:
        return tr("Live2D is off until you have read and accepted its license agreements.",
                  "Live2D 需要你本人阅读并接受许可协议后才能启用。",
                  "Live2D を使うには、ご自身で使用許諾契約を確認し同意する必要があります。")
    return tr("The Live2D runtime is not installed.", "Live2D 运行时尚未安装。",
              "Live2D ランタイムがインストールされていません。") + f"\n{detail}"


class StageStore:
    """A store with a player; its ``state`` has ``zoom`` (percent) and ``stretch``."""

    state: object
    player: anim.Spine | anim.Live2D | None = None

    def __init__(self):
        self.view = Viewport()
        self._stage_size: tuple[float, float] | None = None
        self._stage_known = asyncio.Event()

    async def _stage_settled(self) -> None:
        """Wait for the stage's size, which changes a few times while the page or window appears."""
        try:
            async with asyncio.timeout(STAGE_WAIT):
                await self._stage_known.wait()
                size = None
                while size != self._stage_size:
                    size = self._stage_size
                    await asyncio.sleep(STAGE_QUIET)
        except TimeoutError:
            pass

    def _picture_options(self) -> dict:
        """The player's size: a player cannot change it later."""
        width, height = self._stage_size or (900, 700)
        width, height = max(64, round(width)), max(64, round(height))
        packed = {"web_format": "webp"} if edition.current() == edition.SERVER else {}
        return {"width": width, "height": height, **packed,
                "pixel_ratio": min(app_config.get("render_scale"), MAX_SIDE / max(width, height))}

    def stage_resized(self, width: float, height: float) -> None:
        if width > 0 and height > 0:
            self._stage_size = (width, height)
            self._stage_known.set()
            self._stretch()

    def _stretch(self) -> None:
        stretch = round(self.stage.stretch, 2) if self.stage else 1.0
        if stretch != self.state.stretch:
            self.state.stretch = stretch

    def stretch_of(self, player) -> float:
        if player is None or self._stage_size is None:
            return 1.0
        return round(Stage(*self._stage_size, (player.width, player.height)).stretch, 2)

    @property
    def stage(self) -> Stage | None:
        if self.player is None or self._stage_size is None:
            return None
        return Stage(*self._stage_size, (self.player.width, self.player.height))

    def _show(self, view: Viewport) -> None:
        self.view = view
        if self.player is not None:
            self.player.set_view(view.zoom, view.x, view.y)
        if self.state.zoom != round(view.zoom * 100):
            self.state.zoom = round(view.zoom * 100)

    def pan(self, dx: float, dy: float) -> None:
        if stage := self.stage:
            self._show(self.view.moved(*stage.delta(dx, dy)))

    def zoom(self, factor: float, at: tuple[float, float] | None = None) -> None:
        if stage := self.stage:
            self._show(self.view.zoomed(factor, stage.point(*at) if at else (0.0, 0.0)))

    def fit(self) -> None:
        self._show(Viewport())
