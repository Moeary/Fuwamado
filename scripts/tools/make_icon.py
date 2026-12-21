"""Draw the placeholder icon, app/icon.png: a window with a drifting light behind it.

    python scripts/tools/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZE, SCALE = 1024, 2
TARGET = Path(__file__).resolve().parents[2] / "app" / "icon.png"


def main() -> None:
    n = SIZE * SCALE

    def box(*values):
        return [v * SCALE for v in values]

    ground = Image.linear_gradient("L").resize((n, n))
    picture = Image.composite(Image.new("RGB", (n, n), "#1E4E9C"), Image.new("RGB", (n, n), "#69B3F5"), ground)
    light = Image.new("L", (n, n), 0)
    ImageDraw.Draw(light).ellipse(box(420, 250, 780, 610), fill=235)
    picture.paste("#FFE7A3", mask=light.filter(ImageFilter.GaussianBlur(26 * SCALE)))
    draw = ImageDraw.Draw(picture)
    draw.ellipse(box(470, 300, 730, 560), fill="#FFD978")
    draw.rounded_rectangle(box(262, 232, 762, 792), 74 * SCALE, outline="#FFFFFF", width=44 * SCALE)
    draw.line(box(512, 250, 512, 774), fill="#FFFFFF", width=30 * SCALE)
    draw.line(box(280, 540, 744, 540), fill="#FFFFFF", width=30 * SCALE)
    shape = Image.new("L", (n, n), 0)
    ImageDraw.Draw(shape).rounded_rectangle(box(100, 100, 924, 924), 186 * SCALE, fill=255)
    picture.putalpha(shape)
    picture.resize((SIZE, SIZE), Image.Resampling.LANCZOS).save(TARGET, optimize=True)


if __name__ == "__main__":
    main()
