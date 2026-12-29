"""What the preview and the editor share: a model in a stage that zooms and pans."""
from __future__ import annotations

import asyncio

import flet_anim as anim

from ... import edition
from ...config import app_config
from ...core.models import SPINE
from ...core.runtimes import LEFT_OUT, LICENSE_REQUIRED
from ...i18n import tr
from ...paths import is_packaged
from ...presentation.viewport import Stage, Viewport
from .guides import Guides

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
        return tr("Live2D is unavailable on this server. Check the runtime on the host computer.",
                  "服务器无法使用 Live2D，请在提供连接的电脑上检查运行时。",
                  "このサーバーでは Live2D を利用できません。接続先の PC でランタイムをご確認ください。")
    if is_packaged():
        return tr("Use the standard desktop package for Live2D. Check that its runtime files are intact.",
                  "播放 Live2D 请使用标准桌面版并确保运行时文件完整。精简版未内置此组件。",
                  "Live2D には通常のデスクトップ版をお使いください。ランタイムが揃っているかご確認ください。")
    if code == LICENSE_REQUIRED:
        return tr("Live2D is off until you have read and accepted its license agreements.",
                  "Live2D 需要你本人阅读并接受许可协议后才能启用。",
                  "Live2D を使うには、ご自身で使用許諾契約を確認し同意する必要があります。")
    return tr("The Live2D runtime is not installed.", "Live2D 运行时尚未安装。",
              "Live2D ランタイムがインストールされていません。") + f"\n{detail}"


class StageGesture:
    """One pointer edits or pans. Two take over the view until every pointer lifts."""

    def __init__(self, store):
        self.store = store
        self.multi = self.editing = False
        self.anchor = self.player = None

    def start(self, x, y, count):
        store = self.store
        self.player = store.player
        self.multi = self.multi or count > 1
        self.editing = bool(not self.multi and hasattr(store, "drag_start"))
        if self.editing:
            store.drag_start(x, y)
        self.anchor = store.view, x, y

    def move(self, x, y, count, scale):
        store = self.store
        if self.anchor is None or self.player is not store.player or not (stage := store.stage):
            return
        view, px, py = self.anchor
        if not self.multi and (count > 1 or abs(scale - 1.) > .00001):
            if self.editing:
                store.drag_cancel()
                self.editing = False
            self.multi = True
            self.anchor = view, px, py = store.view, x, y
        if self.multi:
            # Scale is cumulative. Derive from the initial view rather than
            # the last event, so a dropped update cannot shift the pivot.
            current = view.zoomed(scale, stage.point(px, py))
            store._adjust(current.moved(*stage.delta(x - px, y - py)))
        elif self.editing:
            store.drag_move(x, y, x - px, y - py)
            self.anchor = view, x, y
        else:
            store.pan(x - px, y - py)
            self.anchor = view, x, y

    def end(self, count):
        if self.editing and self.player is self.store.player:
            if count:
                self.store.drag_cancel()
            else:
                self.store.drag_end()
        self.editing = False
        self.multi = count > 0
        self.anchor = self.player = None


class StageStore:
    """A store with a player; its ``state`` has ``zoom`` (percent) and ``stretch``."""

    state: object
    player: anim.Spine | anim.Live2D | None = None

    def __init__(self):
        self.view = Viewport()
        self.reel_data: dict | None = None
        self.sequence_draft = None  # clips, draft (including history), cursor in seconds
        self.guides = Guides()
        self.gesture = StageGesture(self)
        self._stage_size: tuple[float, float] | None = None
        self._stage_known = asyncio.Event()

    def dynamics_reset(self):
        player = self.player
        if player is not None and hasattr(player, "reset_dynamics") and (player.info or {}).get("reset_dynamics"):
            return player.reset_dynamics
        return None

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
        # FletAnim validates the logical and rendered dimensions separately.
        # Fit a very wide/tall stage uniformly, then let Stage.stretch fill it.
        fit = min(1.0, MAX_SIDE / max(width, height))
        width, height = max(1, round(width * fit)), max(1, round(height * fit))
        packed = {"web_format": "webp"} if edition.current() == edition.SERVER else {}
        return {"width": width, "height": height, **packed,
                "pixel_ratio": min(app_config.get("render_scale") / fit, MAX_SIDE / max(width, height))}

    def stage_resized(self, width: float, height: float) -> None:
        if width > 0 and height > 0:
            self._stage_size = (width, height)
            self._stage_known.set()
            self._stretch()

    def _stretch(self) -> None:
        self.guides.stage = self.stage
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

    @property
    def view(self) -> Viewport:
        return self._view

    @view.setter
    def view(self, value: Viewport) -> None:
        self._view = value

    def _show(self, view: Viewport, *, moving=False) -> None:
        self.view = view
        if not moving or self.guides.visible:
            self.guides.view = view
        if self.player is not None:
            self.player.set_view(view.zoom, view.x, view.y)
        if not moving and self.state.zoom != round(view.zoom * 100):
            self.state.zoom = round(view.zoom * 100)

    def _adjust(self, view: Viewport) -> None:
        self._show(view)

    def pan(self, dx: float, dy: float) -> None:
        if stage := self.stage:
            self._adjust(self.view.moved(*stage.delta(dx, dy)))

    def zoom(self, factor: float, at: tuple[float, float] | None = None) -> None:
        if stage := self.stage:
            self._adjust(self.view.zoomed(factor, stage.point(*at) if at else (0.0, 0.0)))

    def fit(self) -> None:
        self._adjust(Viewport())
