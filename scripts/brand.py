"""The site's name on every map and video we make: a watermark on the map, and a banner across the top of videos.
Same look as the any-date weather maps, so a copied picture or clip still says where it came from."""
from functools import lru_cache

SITE, URL, INK, PAPER = "Philadelphia Weather Authority", "phillyweatherauthority.com", "#1e302b", "#fdfbf4"


def mark(fig, x, y, size=18):
    """Watermark with its lower right corner at x, y (parts of the figure, 0 to 1)."""
    import matplotlib.patheffects as pe
    return fig.text(x, y, URL, fontsize=size, weight="bold", color=INK + "B8", ha="right", va="bottom", zorder=50,
                    path_effects=[pe.Stroke(linewidth=size * .28, foreground=PAPER + "99"), pe.Normal()])


@lru_cache
def font(px):
    from matplotlib import font_manager
    from PIL import ImageFont
    return ImageFont.truetype(font_manager.findfont(font_manager.FontProperties(family="DejaVu Sans", weight="bold")), px)


def banner(pics, width, top, text_y=None, size=None, height=None, down=False):
    """One video picture: the name in a dark band across the top, then the maps side by side (or stacked with down=True)."""
    from PIL import Image, ImageDraw
    h = height or (top + (sum(p.height for p in pics) if down else max(p.height for p in pics))) // 2 * 2
    im = Image.new("RGB", (width, h), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, width, top], fill=INK)
    px = size or int(top * .56)
    while d.textlength(SITE, font=font(px)) > width * .93:
        px -= 1
    d.text((width / 2, text_y or top * .52), SITE, font=font(px), fill=PAPER, anchor="mm")
    x, y = (0, top) if not down else (0, top + max(0, (h - top - sum(p.height for p in pics)) // 2))
    for p in pics:
        im.paste(p, ((width - p.width) // 2, y) if down else (x, y))
        x, y = x + p.width, y + (p.height if down else 0)
    return im
