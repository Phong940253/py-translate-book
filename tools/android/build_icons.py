"""Generate the Android launcher icons and splash screens from one master image.

The master is a 1024x1024 PNG/JPEG drawn with a flat background and a single
centred glyph. Android needs a lot of copies of it (`mipmap-*/ic_launcher.png`
for old launchers, `ic_launcher_round.png`, the adaptive foreground at 108 dp
per density, and a splash per orientation/density), and every one of them must
agree on the background colour — otherwise the adaptive icon shows a seam where
the launcher's mask cuts the art.

Usage:
    python tools/android/build_icons.py images/app-icon-book-translate-eac03e.jpg

The background colour is sampled from the master's border and written to
`res/values/ic_launcher_background.xml`, so the adaptive background layer and
the art always match exactly.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "frontend" / "android" / "app" / "src" / "main" / "res"

# Legacy launcher sizes (mdpi..xxxhdpi) for a 48 dp icon.
DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
# Adaptive foreground canvas: 108 dp, of which the inner 66 dp is the safe zone.
SAFE = 0.68
# Splash glyph size as a share of the shorter side.
SPLASH_GLYPH = 0.30


def background_colour(master: Image.Image) -> tuple[int, int, int]:
    """Median colour of the master's border: flat art keeps it uniform."""
    width, height = master.size
    edge = 2
    samples = []
    for x in range(0, width, max(1, width // 64)):
        for y in (edge, height - 1 - edge):
            samples.append(master.getpixel((x, y)))
    for y in range(0, height, max(1, height // 64)):
        for x in (edge, width - 1 - edge):
            samples.append(master.getpixel((x, y)))
    channels = list(zip(*samples))
    return tuple(sorted(channel)[len(channel) // 2] for channel in channels)


def square(art: Image.Image, size: int) -> Image.Image:
    return art.resize((size, size), Image.LANCZOS)


def rounded(art: Image.Image, size: int, background: tuple[int, int, int]) -> Image.Image:
    """Circular variant, used by launchers that ask for a round icon."""
    canvas = Image.new("RGB", (size, size), background)
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    canvas.paste(square(art, size), (0, 0), mask.resize((size, size), Image.LANCZOS))
    return canvas


def foreground(art: Image.Image, size: int, background: tuple[int, int, int]) -> Image.Image:
    """Adaptive foreground: the glyph inside the safe zone on the art's own colour.

    The padding colour is the master's background, so any launcher mask (circle,
    squircle, teardrop) cuts into the same flat colour instead of a visible edge.
    """
    inner = max(1, round(size * SAFE))
    canvas = Image.new("RGB", (size, size), background)
    canvas.paste(square(art, inner), ((size - inner) // 2, (size - inner) // 2))
    return canvas


def splash(art: Image.Image, size: tuple[int, int], background: tuple[int, int, int]) -> Image.Image:
    canvas = Image.new("RGB", size, background)
    glyph = round(min(size) * SPLASH_GLYPH)
    canvas.paste(square(art, glyph), ((size[0] - glyph) // 2, (size[1] - glyph) // 2))
    return canvas


def splash_sizes() -> dict[str, tuple[int, int]]:
    """Every splash Capacitor ships, read from the files that are already there."""
    sizes: dict[str, tuple[int, int]] = {}
    for path in sorted(RES.glob("drawable*/splash.png")):
        with Image.open(path) as current:
            sizes[path.parent.name] = current.size
    return sizes


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    source = Path(argv[1])
    if not source.is_absolute():
        source = ROOT / source
    with Image.open(source) as raw:
        art = raw.convert("RGB")
    background = background_colour(art)
    hexed = "#%02X%02X%02X" % background
    print(f"master {art.size} background {hexed}")

    for density, size in DENSITIES.items():
        folder = RES / f"mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        square(art, size).save(folder / "ic_launcher.png")
        rounded(art, size, background).save(folder / "ic_launcher_round.png")
        foreground(art, round(108 * size / 48), background).save(folder / "ic_launcher_foreground.png")
        print(f"  mipmap-{density}: {size}px legacy, {round(108 * size / 48)}px adaptive foreground")

    for folder, size in splash_sizes().items():
        # Flat art on a flat field: a small palette is lossless to the eye and
        # keeps the eleven splash copies from adding 700 kB to the APK.
        image = splash(art, size, background)
        image.quantize(colors=64, method=Image.MEDIANCUT).save(
            RES / folder / "splash.png", optimize=True,
        )
        print(f"  {folder}/splash.png: {size[0]}x{size[1]}")

    colour_xml = RES / "values" / "ic_launcher_background.xml"
    colour_xml.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        f'    <color name="ic_launcher_background">{hexed}</color>\n'
        "</resources>\n",
        encoding="utf-8",
    )
    print(f"wrote {colour_xml.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
