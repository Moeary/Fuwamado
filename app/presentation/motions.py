"""Readable names for motions, and which of them answers a click on the model; without a UI framework.

Live2D motions are a group and a number, "TapBody[0]", plus a file name.  Most
groups are made of a few common words, so those are translated; what is not
known stays as the author wrote it.  Spine's animation names are the author's
own and stay too.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from ..i18n import tr

TOUCH = frozenset({"tap", "touch", "click", "flick", "hit", "poke", "pat"})
PLACES = {"head": "head", "face": "head", "hair": "head", "body": "body", "chest": "chest", "bust": "chest", "special": "chest",
          "hand": "hand", "arm": "hand", "leg": "leg", "skirt": "leg"}


@dataclass(frozen=True, slots=True)
class Title:
    index: int
    text: str
    detail: str  # the original name


def _word(word: str) -> str | None:
    return {
        "idle": tr("Idle", "待机", "待機"), "tap": tr("Tap", "点击", "タップ"), "touch": tr("Touch", "触摸", "タッチ"),
        "click": tr("Click", "点击", "クリック"), "flick": tr("Flick", "轻扫", "フリック"), "shake": tr("Shake", "摇晃", "シェイク"),
        "pinch": tr("Pinch", "捏合", "ピンチ"), "head": tr("Head", "头部", "頭"), "body": tr("Body", "身体", "体"),
        "face": tr("Face", "脸部", "顔"), "hair": tr("Hair", "头发", "髪"), "chest": tr("Chest", "胸部", "胸"), "hand": tr("Hand", "手部", "手"),
        "leg": tr("Leg", "腿部", "脚"), "special": tr("Special", "特殊", "特殊"), "main": tr("Main", "主界面", "メイン"),
        "home": tr("Home", "回港", "帰還"), "login": tr("Login", "登录", "ログイン"), "mail": tr("Mail", "邮件", "メール"),
        "mission": tr("Mission", "任务", "任務"), "complete": tr("Complete", "完成", "完了"), "wedding": tr("Wedding", "誓约", "ケッコン"),
        "start": tr("Start", "登场", "登場"), "greeting": tr("Greeting", "问候", "挨拶"), "talk": tr("Talk", "说话", "会話"),
        "sleep": tr("Sleep", "睡眠", "睡眠"), "happy": tr("Happy", "开心", "喜び"), "angry": tr("Angry", "生气", "怒り"),
        "sad": tr("Sad", "难过", "悲しみ"), "shy": tr("Shy", "害羞", "照れ"), "surprise": tr("Surprise", "惊讶", "驚き"),
        "effect": tr("Effect", "特效", "エフェクト"), "extra": tr("Extra", "其他", "その他"), "motion": tr("Motion", "动作", "モーション"),
    }.get(word)


def words(name: str) -> list[str]:
    """``TapBody`` and ``tap_body2`` → tap, body (, 2)."""
    return [w.casefold() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\W\d_a-zA-Z]+", name)]


def readable(name: str) -> str:
    """The translation when every word is known, else the name itself."""
    parts = words(name)
    found = [p if p.isdecimal() else _word(p) for p in parts]
    if not parts or None in found or all(p.isdecimal() for p in parts):
        return name.replace("_", " ").strip() or name
    text = ""
    for part in found:
        # Chinese and Japanese words follow each other without a space, numbers and Latin ones do not.
        text += (" " if text and (part.isascii() or text[-1].isascii()) else "") + part
    return text


def _source(action) -> str:
    """The group, or the file name where the author left the group empty."""
    if action.group is None:
        return action.label
    title = action.label.partition(" · ")[2]
    return action.group if action.group.strip() else title or tr("Motion", "动作", "モーション")


def titles(actions: Sequence) -> tuple[Title, ...]:
    """For flet-anim's actions, in their order; equal ones are numbered."""
    texts = [a.label if a.group is None else readable(_source(a)) for a in actions]
    counts, seen, result = Counter(texts), Counter(), []
    for action, text in zip(actions, texts, strict=True):
        if counts[text] > 1:
            seen[text] += 1
            text = f"{text}{' ·' if text[-1:].isdecimal() else ''} {seen[text]}"
        result.append(Title(action.index, text, action.label))
    return tuple(result)


def matches(action, title: Title, query: str) -> bool:
    """Search both the translated title and the model's original label."""
    return action.matches(query, alias=title.text)


def answers(actions: Iterable, places: Iterable[str], current: int | None = None) -> tuple[int, ...]:
    """The motions that fit a click: those for the place that was hit, else any that is made for touching."""
    hit = {PLACES[w] for place in places for w in words(place) if w in PLACES}
    fitting: dict[int, set[str]] = {}
    for action in actions:
        found = words(_source(action))
        if TOUCH.intersection(found):
            fitting[action.index] = {PLACES[w] for w in found if w in PLACES}
    for group in ([i for i, p in fitting.items() if p & hit], [i for i, p in fitting.items() if not p or "body" in p], list(fitting)):
        if group:
            return tuple(i for i in group if i != current) or tuple(group)
    return ()
