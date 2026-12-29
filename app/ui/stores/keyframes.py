"""The editor's private clipboard and operations on time selections."""
from __future__ import annotations

from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation import curves, keyblocks
from ...presentation.spine_constraints import Binding
from .jobs import REFUSED


def explanation(problem: str) -> str:
    return {
        "empty": tr("There are no keys in this selection.", "所选范围内没有关键帧。", "選択範囲にキーがありません。"),
        "outside": tr("A key would leave the motion. Extend the duration first.",
                      "关键帧将超出动作，请先延长时长或调整目标位置。", "キーが範囲外です。先に長さを調整してください。"),
        "collision": tr("Two keys would overlap. Move the playhead or paste with replacement.",
                        "关键帧将重叠。请调整位置，或选择覆盖粘贴。", "キーが重なります。位置を変えるか、上書き貼り付けを選んでください。"),
        "number": tr("Enter a finite number.", "请输入有限数值。", "有限の数値を入力してください。"),
        "positive": tr("Enter a positive scale.", "缩放倍数须大于零。", "正の倍率を入力してください。"),
        "step": tr("Spine cannot reverse a stepped segment exactly. Change its interpolation first.",
                   "Spine 无法精确反转阶梯段，请先更改插值。", "Spine のステップ区間は正確に反転できません。先に補間を変更してください。"),
        "incompatible": tr("Use a matching track and model format.", "请粘贴到同类型的轨道和模型格式。", "同じ種類と形式のトラックを選択してください。"),
    }.get(problem, problem)


class KeyTools:
    def __init__(self, store):
        self.store = store
        self.clipboard: keyblocks.Clipboard | None = None

    @property
    def family(self) -> str:
        if self.store.state.kind == LIVE2D:
            return LIVE2D
        return self.store.doc.session.project.version[:3]

    def commit(self, updates, *, at=None) -> bool:
        """Record even a multi-track edit as a single atomic session change."""
        store = self.store
        if not updates or store.state.busy:
            return False
        store.pause()
        try:
            store.doc.set_tracks(store.state.animation, updates)
        except REFUSED as exc:
            store.refused(str(exc))
            store.show_track()
            return False
        store.doc.released()
        if at is not None:
            store.time = min(max(0.0, at), store.duration)
        store.state.key = curves.index_at(store.frames(), store.time)
        store.changed()
        return True

    def copy(self, *, cut=False, region=False) -> bool:
        store, track = self.store, self.store.track
        if track is None or store.state.busy:
            return False
        span = store.state.play_range or (0.0, store.duration)
        if not region and store.state.key is not None:
            t = store.frames()[store.state.key]["time"]
            span = (t, t)
        return self.apply([track], span, "cut" if cut else "copy")

    def apply(self, tracks, span, operation: str, amount: float = 0.0, *, at=None) -> bool:
        store = self.store
        if not store.state.animation or store.state.busy:
            return False
        blocks, updates = [], []
        try:
            for track in tracks:
                frames = store.doc.frames(store.state.animation, track)
                if not keyblocks.indices(frames, span):
                    continue
                if operation in ("copy", "cut"):
                    blocks.append(keyblocks.capture(track.key, track.channels, frames, span))
                if operation != "copy":
                    new = keyblocks.transform(frames, span, "delete" if operation == "cut" else operation,
                                              channels=track.channels, duration=store.duration, fps=store.frame_rate,
                                              amount=amount, inverse=store.state.kind == LIVE2D)
                    updates.append((track, new))
            if not blocks and not updates:
                raise keyblocks.EditProblem("empty")
        except keyblocks.EditProblem as exc:
            store.refused(explanation(str(exc)))
            return False
        if updates and not self.commit(updates, at=at):
            return False
        if blocks:
            self.clipboard = keyblocks.Clipboard(self.family, tuple(blocks))
            count = store.state.copied = self.clipboard.count
            store.shell.notify("success", tr(f"Copied {count} keys", f"已复制 {count} 个关键帧", f"{count} 個のキーをコピーしました"))
        return True

    @staticmethod
    def accepts(block, track) -> bool:
        return bool(track and track.channels == block.channels and type(block.key) is type(track.key)
                    and (not isinstance(block.key, Binding) or (block.key.kind, block.key.property) == (track.key.kind, track.key.property))
                    and (not isinstance(block.key, tuple) or block.key[1] == track.key[1]))

    def paste(self, *, replace: bool = False) -> bool:
        store, clipboard = self.store, self.clipboard
        if not clipboard or not store.state.animation or store.state.busy:
            return False
        updates = []
        try:
            if clipboard.family != self.family:
                raise keyblocks.EditProblem("incompatible")
            for block in clipboard.blocks:
                track = store.track if len(clipboard.blocks) == 1 else store.doc.curve_track(block.key)
                if not self.accepts(block, track):
                    raise keyblocks.EditProblem("incompatible")
                frames = store.doc.frames(store.state.animation, track)
                updates.append((track, keyblocks.paste(frames, block, store.time, store.duration, replace=replace)))
        except keyblocks.EditProblem as exc:
            store.refused(explanation(str(exc)))
            return False
        except REFUSED as exc:
            store.refused(str(exc))
            return False
        return self.commit(updates)

    def nudge(self, steps: int) -> bool:
        store = self.store
        if store.track is None or store.state.key is None:
            return False
        t = store.frames()[store.state.key]["time"]
        return self.apply([store.track], (t, t), "shift", steps, at=t + steps / store.frame_rate)
