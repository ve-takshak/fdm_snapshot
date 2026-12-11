"""The light-green bar with the page's address across the top of a screenshot."""

BAR_HEIGHT = 22
_FONT = None


def _font(size=16):
    """A monospace font (Windows / Mac / Linux), with fallbacks."""
    global _FONT
    if _FONT is None:
        from PIL import ImageFont
        for name in ("consola.ttf", "cour.ttf", "Courier New.ttf", "Menlo.ttc",
                     "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf"):
            try:
                _FONT = ImageFont.truetype(name, size)
                break
            except OSError:
                continue
        if _FONT is None:
            try:
                _FONT = ImageFont.load_default(size=size)
            except TypeError:  # older Pillow
                _FONT = ImageFont.load_default()
    return _FONT


def add_url_bar(path, url, log):
    """Add the bar to the image file. A screenshot without the bar is better than none, so never raises."""
    try:
        from PIL import Image, ImageDraw

        img = Image.open(path).convert("RGB")
        stamped = Image.new("RGB", (img.width, img.height + BAR_HEIGHT), "white")
        stamped.paste(img, (0, BAR_HEIGHT))

        draw = ImageDraw.Draw(stamped)
        draw.rectangle([0, 0, img.width - 1, BAR_HEIGHT - 1], fill=(232, 246, 225))     # light green
        draw.line([0, BAR_HEIGHT - 1, img.width, BAR_HEIGHT - 1], fill=(150, 150, 150))  # bottom border
        draw.text((4, 2), url, fill=(0, 0, 0), font=_font())
        stamped.save(path)
    except ImportError:
        log("URL bar skipped - install Pillow:  pip install pillow")
    except Exception as exc:
        log(f"URL bar could not be added: {exc}")
