"""Layer choices and bounded undo history for a new Spine project."""
from __future__ import annotations

from dataclasses import replace

from ..core.spine_create import Settings


class Draft:
    def __init__(self, board):
        self.board = board
        self.focus = 0
        self.settings = Settings(frames=board.animated, fps=12. if board.animated else 30.)
        self.history, self.future = [], []

    def snapshot(self):
        return self.board, self.focus, self.settings

    @property
    def art(self):
        return self.board.pieces[self.focus]

    def select(self, index):
        if 0 <= index < len(self.board.pieces):
            self.focus = index

    def update(self, board=None, focus=None, settings=None):
        current = self.snapshot()
        self.board = board or self.board
        self.settings = settings or self.settings
        if focus is not None:
            self.select(focus)
        if current != self.snapshot():
            self.history = [*self.history[-59:], current]
            self.future.clear()

    def undo(self, redo=False):
        past, future = (self.future, self.history) if redo else (self.history, self.future)
        if past:
            future.append(self.snapshot())
            self.board, self.focus, self.settings = past.pop()

    def edit(self, **fields):
        self.update(self.board.change(self.focus, **fields))

    def resize(self, w, h):
        self.update(self.board.resize(round(w), round(h)))

    def position(self, x, y):
        self.update(self.board.position(self.focus, x, y))

    def configure(self, **fields):
        incoming = replace(self.settings, **fields)
        incoming.plan(self.board)
        self.update(settings=incoming)

    def move(self, step):
        other = self.focus + step
        if 0 <= other < len(self.board.pieces):
            self.update(self.board.move(self.focus, other), other)

    def reverse(self):
        count = len(self.board.pieces)
        self.update(replace(self.board, pieces=self.board.pieces[::-1]), count - self.focus - 1)

    def pick(self, x, y):
        """Select a visibly hit layer. Repeated taps cycle through overlapping artwork."""
        choices = []
        for i, piece in enumerate(self.board.pieces):
            dx, dy = int(x - piece.left), int(y - piece.top)
            if (piece.included and piece.left <= x and piece.top <= y and dx < piece.size[0] and dy < piece.size[1]
                    and piece.image().getpixel((dx, dy))[3]):
                choices.append(i)
        if choices:
            self.select(choices[choices.index(self.focus) - 1] if self.focus in choices else choices[-1])
