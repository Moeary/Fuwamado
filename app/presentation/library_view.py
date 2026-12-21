"""Filter, sort and describe library entries, without a UI framework."""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from ..core.models import IMAGE, LIVE2D, LibraryEntry
from ..i18n import tr

ALL = "all"
SORTS = ("name", "recent", "added")


@dataclass(frozen=True, slots=True)
class Query:
    text: str = ""
    kind: str = ALL
    favorites: bool = False
    sort: str = "name"


def fold(text: str) -> str:
    """Case and full-width forms do not matter in a search."""
    return unicodedata.normalize("NFKC", text).casefold()


def apply(entries: Iterable[LibraryEntry], query: Query) -> tuple[LibraryEntry, ...]:
    words = fold(query.text).split()

    def matches(entry: LibraryEntry) -> bool:
        if query.kind != ALL and entry.kind != query.kind:
            return False
        if query.favorites and not entry.favorite:
            return False
        haystack = fold(entry.path + "\n" + entry.name) if words else ""
        return all(word in haystack for word in words)

    found = [e for e in entries if matches(e)]
    found.sort(key=lambda e: (fold(e.name), e.path))
    if query.sort == "recent":
        found.sort(key=lambda e: e.opened_at, reverse=True)
    elif query.sort == "added":
        found.sort(key=lambda e: e.added_at, reverse=True)
    return tuple(found)


def sort_label(sort: str) -> str:
    return {
        "name": tr("Name", "名称", "名前"),
        "recent": tr("Last opened", "最近打开", "最近開いた順"),
        "added": tr("Date added", "添加时间", "追加日"),
    }[sort]


def kind_label(kind: str) -> str:
    if kind == ALL:
        return tr("All", "全部", "すべて")
    return {LIVE2D: "Live2D", IMAGE: tr("Picture", "图片", "画像")}.get(kind, "Spine")
