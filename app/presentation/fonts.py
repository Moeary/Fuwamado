"""Platform font stacks for the interface, without any UI framework.

Text is drawn from an ordered family list: the platform's Latin UI font, then
the Chinese and Japanese UI fonts in the order the interface language needs.
Flutter skips families it cannot find, so the whole list is handed over.

macOS: only families every Mac has.  Naming one the system offers for download
(Osaka, for example) stops the app at a question whether to fetch it.
"""

from __future__ import annotations

from collections.abc import Iterable

# Per platform: Latin UI font, then Simplified Chinese and Japanese UI fonts.
_PLATFORM_FONTS: dict[str, dict[str, tuple[str, ...]]] = {
    "windows": {
        "latin": ("Segoe UI",),
        "zh": ("Microsoft YaHei UI", "Microsoft YaHei", "SimHei"),
        "ja": ("Yu Gothic UI", "Meiryo UI", "Meiryo", "MS UI Gothic"),
    },
    "macos": {
        "latin": ("Helvetica Neue",),
        "zh": ("PingFang SC", "Hiragino Sans GB", "Heiti SC"),
        "ja": ("Hiragino Sans", "Hiragino Kaku Gothic ProN"),
    },
    "linux": {
        "latin": ("Noto Sans", "Cantarell", "Ubuntu", "DejaVu Sans"),
        "zh": ("Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei", "Droid Sans Fallback"),
        "ja": ("Noto Sans CJK JP", "Source Han Sans JP", "IPAPGothic", "TakaoPGothic"),
    },
}

_MONO_FONTS: dict[str, tuple[str, ...]] = {
    "windows": ("Cascadia Mono", "Consolas", "Courier New"),
    "macos": ("SF Mono", "Menlo", "Monaco", "Courier New"),
    "linux": ("DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono", "Monospace"),
}


def cjk_fallback(platform: str, language: str) -> list[str]:
    """Every CJK family for ``platform``, the interface language's script first.

    For toolkits that cannot ask which fonts are installed: the whole list is
    handed over and missing families are skipped while drawing.
    """

    fonts = _PLATFORM_FONTS.get(platform, _PLATFORM_FONTS["linux"])
    order = ("ja", "zh") if language == "ja" else ("zh", "ja")
    return _unique(name for key in order for name in fonts[key])


def monospace_families(platform: str) -> list[str]:
    return list(_MONO_FONTS.get(platform, _MONO_FONTS["linux"]))


def _unique(names: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result = []
    for name in names:
        key = name.casefold()
        if name and key not in seen:
            seen.add(key)
            result.append(name)
    return result
