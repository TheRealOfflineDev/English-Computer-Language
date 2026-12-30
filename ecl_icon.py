"""Generate ECL's small geometric application and tray icon."""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

SOURCE_ICON = "Glossy Green ECL Hexagon Logo.png"


def render_icon(size: int = 256) -> Image.Image:
    """Return a resized copy of the supplied ECL mark or its built-in fallback."""
    size = max(16, int(size))
    source_path = Path(__file__).resolve().with_name(SOURCE_ICON)
    if source_path.is_file():
        with Image.open(source_path) as source:
            return source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    scale = size / 256
    image = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    draw = ImageDraw.Draw(image)

    def point(x: float, y: float) -> tuple[int, int]:
        return round(x * scale), round(y * scale)

    hexagon = [point(128, 8), point(232, 68), point(232, 188),
               point(128, 248), point(24, 188), point(24, 68)]
    draw.polygon(hexagon, fill="#00d83a")
    # The darker right facet gives the mark its dimensional, folded-hex look.
    draw.polygon([point(128, 8), point(232, 68), point(232, 188),
                  point(128, 128)], fill="#009b2a")
    draw.polygon([point(232, 68), point(232, 188), point(128, 248),
                  point(128, 128)], fill="#006c20")
    draw.polygon([point(24, 68), point(128, 128), point(128, 248),
                  point(24, 188)], fill="#00b934")

    # A bold white lowercase e echoes the large mark in the supplied artwork.
    font_path = "C:/Windows/Fonts/arialbd.ttf"
    try:
        font = ImageFont.truetype(font_path, round(142 * scale))
    except OSError:
        font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), "e", font=font)
    text_width, text_height = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((round(108 * scale - text_width / 2), round(111 * scale - text_height / 2 - bbox[1])),
              "e", fill="white", font=font, stroke_width=max(0, round(scale)), stroke_fill="white")

    badge = [point(149, 124), point(230, 124), point(230, 165), point(149, 165)]
    draw.polygon(badge, fill="#07110a")
    try:
        badge_font = ImageFont.truetype(font_path, round(28 * scale))
    except OSError:
        badge_font = ImageFont.load_default()
    bb = draw.textbbox((0, 0), "ECL", font=badge_font)
    draw.text((round(155 * scale), round(143 * scale - (bb[3] - bb[1]) / 2 - bb[1])),
              "ECL", fill="white", font=badge_font)
    return image


def save_icon_files(folder: str) -> tuple[str, str]:
    """Write window/tray PNG and Windows shell ICO files into *folder*."""
    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)
    png_path = target / "ecl-logo.png"
    ico_path = target / "ecl.ico"
    image = render_icon(256)
    image.save(png_path, format="PNG")
    image.save(ico_path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return str(png_path), str(ico_path)
