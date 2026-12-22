"""Make every icon from docs/fuwamado_icon.png, a full square without rounded corners.

    pixi run python scripts/tools/make_icon.py

app/icon.png is for the desktop builds; app/server/web replaces the icons of
Flet's web client in the server and browser editions.
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "fuwamado_icon.png"
WEB = ROOT / "app" / "server" / "web"
SCALE = 4  # the corners are drawn larger and reduced


def rounded(picture: Image.Image, size: int, margin: float = 0.0) -> Image.Image:
    """With transparent corners; the margin is a part of the whole side."""
    inner = round(size * (1 - 2 * margin))
    mask = Image.new("L", (inner * SCALE, inner * SCALE), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, inner * SCALE - 1, inner * SCALE - 1), inner * SCALE * 0.225, fill=255)
    tile = picture.resize((inner, inner), Image.Resampling.LANCZOS).convert("RGBA")
    tile.putalpha(mask.resize((inner, inner), Image.Resampling.LANCZOS))
    result = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    result.paste(tile, ((size - inner) // 2, (size - inner) // 2))
    return result


def main() -> None:
    picture = Image.open(SOURCE).convert("RGB")
    icons = WEB / "icons"
    icons.mkdir(parents=True, exist_ok=True)

    def save(image: Image.Image, target: Path) -> None:
        image.save(target, optimize=True)
        print(target.relative_to(ROOT), image.size, f"{target.stat().st_size / 1000:.0f} kB")

    save(rounded(picture, 1024, 100 / 1024), ROOT / "app" / "icon.png")  # macOS leaves this much room
    save(rounded(picture, 32), WEB / "favicon.png")
    save(rounded(picture, 192), icons / "icon-192.png")
    save(rounded(picture, 512), icons / "icon-512.png")
    save(rounded(picture, 512), icons / "loading-animation.png")
    for size, name in ((192, "apple-touch-icon-192"), (192, "icon-maskable-192"), (512, "icon-maskable-512")):
        save(picture.resize((size, size), Image.Resampling.LANCZOS), icons / f"{name}.png")  # the system cuts these itself


if __name__ == "__main__":
    main()
