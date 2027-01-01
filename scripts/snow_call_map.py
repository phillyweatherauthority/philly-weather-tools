#!/usr/bin/env python3
"""
snow_call_map.py - Philadelphia Weather Authority snow-call map (first or final call).

Draws a 1080x1350 PNG (Facebook, X, Reddit, email, the storm page) from a short
JSON spec of town snowfall numbers. The forecaster's numbers are the call; the
map just shades smooth bands between them. No animation.

Usage:
  python3 snow_call_map.py spec.json out.png

spec.json:
{
  "call": "first",                       # "first" or "final"
  "when": "Tuesday night into Wednesday morning",
  "made": "Made Sunday 4 PM. Final call Monday evening.",
  "bands": [1, 3, 6, 10],                # band edges in inches
  "low_label": "Mostly rain",            # legend text below the first edge
  "towns": {                             # inches; or [inches, "label shown"]
    "Philadelphia": [3, "2-4\""],
    "Atlantic City": [0, "Rain"],
    "Allentown": 8
  }
}
Towns not listed are left out of the shading and unlabeled. At least 6 towns,
spread across the region, are needed for a sensible map.

Needs Pillow and numpy; uses scipy when present for smoother shading.
Data files (towns, county lines) are read from ../data next to this script, or
downloaded from GitHub when the script is run on its own.
"""
import io
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/main/data/"
W, H = 1080, 1350
MX, MY, MW, MH = 50, 262, 980, 870                     # map panel
LAT0, LAT1 = 39.05, 40.85
COS = math.cos(math.radians(40))
_half = (MW / MH) * (LAT1 - LAT0) / COS / 2
LON0, LON1 = -75.195 - _half, -75.195 + _half

NAVY, SNOW, ACCENT, GOLD, MUTED = (13, 27, 48), (240, 246, 252), (96, 176, 255), (255, 196, 84), (150, 168, 190)
BAND_COLORS = [(223, 232, 241), (169, 203, 239), (95, 151, 224), (125, 91, 208), (201, 74, 163), (150, 40, 120)]
BAND_TEXT = [NAVY, NAVY, NAVY, (255, 255, 255), (255, 255, 255), (255, 255, 255)]
FONT_DIR = "/usr/share/fonts/truetype/dejavu/"


def font(name, size):
    return ImageFont.truetype(FONT_DIR + name, size)


def load_data(name):
    local = Path(__file__).resolve().parent.parent / "data" / name
    if local.exists():
        return json.loads(local.read_text())
    import urllib.request
    with urllib.request.urlopen(RAW + name, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def to_xy(lat, lon, scale=1.0):
    return ((lon - LON0) / (LON1 - LON0) * MW * scale, (LAT1 - lat) / (LAT1 - LAT0) * MH * scale)


def field(points, nx, ny):
    """Smooth snowfall surface over the map panel from (lat, lon, inches)."""
    lats = LAT1 - (np.arange(ny) + 0.5) / ny * (LAT1 - LAT0)
    lons = LON0 + (np.arange(nx) + 0.5) / nx * (LON1 - LON0)
    gl, gn = np.meshgrid(lats, lons, indexing="ij")
    P = np.array([[p[0], p[1] * COS] for p in points])
    v = np.array([p[2] for p in points], float)
    Q = np.column_stack([gl.ravel(), gn.ravel() * COS])
    try:
        from scipy.interpolate import RBFInterpolator
        f = RBFInterpolator(P, v, kernel="thin_plate_spline", smoothing=0.02)(Q)
    except Exception:  # noqa: BLE001 - inverse distance fallback without scipy
        d = np.sqrt(((Q[:, None, :] - P[None, :, :]) ** 2).sum(-1)) + 1e-6
        w = 1 / d ** 2
        f = (w * v).sum(1) / w.sum(1)
    f = np.clip(f, 0, v.max() * 1.05).reshape(ny, nx)
    return f


def band_of(f, edges):
    b = np.zeros(f.shape, np.uint8)
    for k, e in enumerate(edges):
        b[f >= e] = k + 1
    return b


def legend_labels(edges, low_label):
    labs = [low_label]
    for k, e in enumerate(edges):
        labs.append(f'{e:g}-{edges[k + 1]:g}"' if k + 1 < len(edges) else f'{e:g}"+')
    return labs


def render(spec, out_path):
    towns = {t["name"]: t for t in load_data("philly_towns.json")["towns"]}
    lines = load_data("philly_outlines.json")
    edges = [float(e) for e in spec.get("bands", [1, 3, 6, 10])]
    if len(edges) + 1 > len(BAND_COLORS):
        raise SystemExit(f"At most {len(BAND_COLORS) - 1} band edges.")
    pts, labels = [], {}
    for name, val in spec["towns"].items():
        if name not in towns:
            raise SystemExit(f"Unknown town {name!r}; use names from data/philly_towns.json")
        num, lab = (val[0], val[1] if len(val) > 1 else None) if isinstance(val, list) else (val, None)
        num = float(num)
        pts.append((towns[name]["lat"], towns[name]["lon"], num))
        labels[name] = lab if lab else (spec.get("zero_label", "Rain") if num <= 0 else f'{num:g}"')
    if len(pts) < 6:
        raise SystemExit("Give at least 6 towns spread across the region.")

    # shaded bands, supersampled for clean edges
    ss = 2
    f = field(pts, MW // 2, MH // 2)
    f = np.array(Image.fromarray(f.astype(np.float32), mode="F").resize((MW * ss, MH * ss), Image.BILINEAR))
    b = band_of(f, edges)
    rgb = np.array(BAND_COLORS[:len(edges) + 1], np.uint8)[b]
    panel = Image.fromarray(rgb, "RGB")
    d = ImageDraw.Draw(panel)
    for key, col, wd in (("county", (13, 27, 48, 70), 2), ("state", (13, 27, 48, 220), 5)):
        for ln in lines[key]:
            d.line([to_xy(q[1], q[0], ss) for q in ln], fill=col[:3], width=wd, joint="curve")
    panel = panel.resize((MW, MH), Image.LANCZOS)

    card = Image.new("RGB", (W, H), NAVY)
    mask = Image.new("L", (MW, MH), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, MW - 1, MH - 1], radius=18, fill=255)
    card.paste(panel, (MX, MY), mask)
    d = ImageDraw.Draw(card)

    # the site's name in a band across the top
    d.rectangle([0, 0, W, 92], fill=ACCENT)
    d.text((W / 2, 46), "Philadelphia Weather Authority", font=font("DejaVuSansCondensed-Bold.ttf", 56), fill=NAVY, anchor="mm")
    title = ("FINAL" if spec.get("call") == "final" else "FIRST") + " CALL: SNOW"
    tf = font("DejaVuSansCondensed-Bold.ttf", 92)
    d.text((W / 2, 150), title, font=tf, fill=SNOW, anchor="mm")
    sf = font("DejaVuSans-Bold.ttf", 34)
    d.text((W / 2, 218), spec.get("when", ""), font=sf, fill=GOLD, anchor="mm")

    # town labels: biggest towns first; try right, left, below, above; skip a label that would collide
    nf, bf = font("DejaVuSans-Bold.ttf", 25), font("DejaVuSans-Bold.ttf", 31)
    mark, mf, mx, my = "phillyweatherauthority.com", font("DejaVuSans-Bold.ttf", 28), MX + MW - 18, MY + MH - 30
    taken = [(mx - d.textlength(mark, font=mf) - 8, my - 20, mx + 8, my + 20)]          # watermark: town labels keep clear of it
    order = sorted(labels, key=lambda n: (not towns[n].get("major"), list(towns).index(n)))
    for name in order:
        t, lab = towns[name], labels[name]
        if t.get("anchor") == "x":
            continue
        x, y = to_xy(t["lat"], t["lon"])
        x, y = x + MX, y + MY
        if not (MX + 4 < x < MX + MW - 4 and MY + 4 < y < MY + MH - 4):
            continue
        big = t.get("major")
        fnt = bf if big else nf
        s_ = f"{name}  {lab}"
        sw, sh = d.textlength(s_, font=fnt), (36 if big else 30)
        r = 8 if big else 5
        pref = t.get("anchor", "r")
        tries = [pref] + [a for a in ("r", "l", "b", "t") if a != pref]
        spot = None
        for a in tries:
            tx, ty = {"r": (x + 12, y), "l": (x - 12 - sw, y), "b": (x - sw / 2, y + 28), "t": (x - sw / 2, y - 28)}[a]
            if tx < MX + 6 or tx + sw > MX + MW - 6:
                continue
            box = (tx - 4, ty - sh / 2, tx + sw + 4, ty + sh / 2)
            if any(not (box[2] < b[0] or box[0] > b[2] or box[3] < b[1] or box[1] > b[3]) for b in taken):
                continue
            spot = (tx, ty, box)
            break
        d.ellipse([x - r, y - r, x + r, y + r], fill=NAVY)
        taken.append((x - r - 2, y - r - 2, x + r + 2, y + r + 2))
        if spot is None:
            continue
        tx, ty, box = spot
        taken.append(box)
        d.text((tx, ty), s_, font=fnt, fill=NAVY, anchor="lm", stroke_width=4, stroke_fill=(255, 255, 255))

    d.text((mx, my), mark, font=mf, fill=(63, 73, 90), anchor="rm", stroke_width=3, stroke_fill=(255, 255, 255))

    # legend
    labs = legend_labels(edges, spec.get("low_label", "Mostly rain"))
    n, gap, y0 = len(labs), 10, 1150
    bw = (W - 2 * MX - gap * (n - 1)) / n
    lf = font("DejaVuSans-Bold.ttf", 28 if n <= 5 else 24)
    for k, lab in enumerate(labs):
        x0 = MX + k * (bw + gap)
        d.rounded_rectangle([x0, y0, x0 + bw, y0 + 56], radius=10, fill=BAND_COLORS[k])
        d.text((x0 + bw / 2, y0 + 28), lab, font=lf, fill=BAND_TEXT[k], anchor="mm")

    d.text((W / 2, 1240), spec.get("made", ""), font=font("DejaVuSans.ttf", 24), fill=MUTED, anchor="mm")
    d.rounded_rectangle([MX, 1268, W - MX, 1326], radius=16, fill=ACCENT)
    cta = "Live storm updates: PhillyWeatherAuthority.com/storm"
    d.text((W / 2, 1297), cta, font=font("DejaVuSans-Bold.ttf", 30), fill=NAVY, anchor="mm")
    card.save(out_path, optimize=True)
    return out_path


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    spec = json.loads(Path(sys.argv[1]).read_text())
    print("saved", render(spec, sys.argv[2]))
