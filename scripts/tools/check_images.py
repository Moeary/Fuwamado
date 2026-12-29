"""Use an independent WebCodecs decoder to check animated files from the app's own writer."""
from __future__ import annotations

import argparse
import base64
import sys
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.studio.animation_export import write_animation

# Include odd coordinates, a duplicate, a completely clear frame and an abrupt reset.
POSITIONS = (2, 5, 5, 9, 15, None, 1)
DECODE = """async ([type, base64]) => {
    const data = Uint8Array.from(atob(base64), c => c.charCodeAt(0));
    const decoder = new ImageDecoder({type: "image/" + type, data});
    await decoder.tracks.ready;
    const track = decoder.tracks.selectedTrack;
    const ctx = new OffscreenCanvas(50, 37).getContext("2d", {willReadFrequently: true});
    const samples = [];
    let duration = 0;
    for (let i=0; i<track.frameCount; i++) {
        const {image} = await decoder.decode({frameIndex:i});
        duration += image.duration;
        ctx.clearRect(0, 0, 50, 37);
        ctx.drawImage(image, 0, 0);
        image.close();
        const pixels = ctx.getImageData(0, 6, 50, 1).data;
        samples.push(Array.from({length:50}, (_, k) => k).filter(k => pixels[k * 4 + 3]));
    }
    const result = {repeats:String(track.repetitionCount), samples, ms:duration / 1000};
    decoder.close();
    return result;
}"""


def images():
    for left in POSITIONS:
        frame = Image.new("RGBA", (50, 37))
        if left:
            frame.paste((244, 89, 61, 255), (left, 4, left + 5, 13))
        yield frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chrome", help="An installed Chromium channel, e.g. msedge")
    args = parser.parse_args()
    with sync_playwright() as playwright, tempfile.TemporaryDirectory() as directory:
        browser = playwright.chromium.launch(channel=args.channel)
        page = browser.new_page()
        # Secure context without making any network request or serving files.
        page.route("http://localhost/", lambda r: r.fulfill(status=200, body="<title>Codec test</title>", content_type="text/html"))
        page.goto("http://localhost/")
        for fmt, lossless in (("gif", False), ("webp", False), ("webp", True), ("apng", True)):
            for plays in (0, 1, 3):
                path = write_animation(images(), Path(directory) / "test", fmt, 24, plays=plays, lossless=lossless)
                kind = "png" if fmt == "apng" else fmt
                result = page.evaluate(DECODE, [kind, base64.b64encode(path.read_bytes()).decode()])
                assert result["repeats"] == ("Infinity" if not plays else str(plays - 1)), result
                assert result["ms"] == (290 if fmt == "gif" else 292), result
                assert result["samples"] == [list(range(x, x + 5)) if x else [] for x in POSITIONS], result
            print(f"{fmt} (lossless={lossless}): 7 frames, exact alpha masks and timestamps, 0/1/3 plays")
        browser.close()


if __name__ == "__main__":
    main()
