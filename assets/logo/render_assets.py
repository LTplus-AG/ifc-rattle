"""Render the SVG masters with GdkPixbuf (librsvg), using PyGObject."""
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

ROOT = Path(__file__).resolve().parent


def render(name, size=None):
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    if size:
        loader.set_size(*size)
    loader.write((ROOT / f"{name}.svg").read_bytes())
    loader.close()
    return loader.get_pixbuf()


def save(pixbuf, name):
    pixbuf.savev(str(ROOT / f"{name}.png"), "png", [], [])


def canvas(width, height, color):
    image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    image.fill(color)
    return image


def place(target, source, x, y):
    source.composite(target, x, y, source.get_width(), source.get_height(), x, y,
                     1, 1, GdkPixbuf.InterpType.NEAREST, 255)


if __name__ == "__main__":
    save(render("ifc-rattle-mark", (1024, 1024)), "preview-mark")
    for theme in ["light", "dark"]:
        save(render("ifc-rattle-banner-" + theme), "preview-banner-" + theme)
    save(render("ifc-rattle-badge", (520, 96)), "preview-badge")
    save(render("ifc-rattle-social-preview"), "ifc-rattle-social-preview")

    for base, preview, width, height in [
        ("ifc-rattle-lockup", "lockups", 960, 260),
        ("architecture-pipeline", "architecture", 1120, 340),
    ]:
        pair = canvas(width, 2 * height, 0x00000000)
        for row, theme in enumerate(["light", "dark"]):
            place(pair, render(f"{base}-{theme}"), 0, height * row)
        save(pair, f"preview-{preview}")

    sheet = canvas(1200, 720, 0x00000000)
    for row, (theme, color) in enumerate([("light", 0xffffffff), ("dark", 0x0d1117ff)]):
        strip = canvas(1200, 360, color)
        place(strip, render("ifc-rattle-mark", (312, 312)), 24, 24)
        place(strip, render("ifc-rattle-lockup-" + theme, (768, 208)), 380, 32)
        place(strip, render("ifc-rattle-badge"), 411, 270)
        for x, size in [(892, 16), (970, 32), (1064, 64)]:
            place(strip, render("ifc-rattle-mark", (size, size)), x, 294 - size // 2)
        place(sheet, strip, 0, row * 360)
    save(sheet, "preview-sheet")
