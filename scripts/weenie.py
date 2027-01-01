#!/usr/bin/env python3
"""The Weenie Model - phillyweatherauthority.com.

Each run selects the ensemble member with the greatest 15-day snowfall in
Philadelphia. The card shows its initialization and valid times in UTC and
maps that member's snowfall totals across the region, with a "NOT A FORECAST" box on the
map. A companion chart (weenie_plume.png) shows every member's Philadelphia snow over time.

From April 1 through October 31 it switches to heat: the member with the highest temperature in
Philadelphia, a map of that member's highest temperature at each place, and every member's daily
high. The dates are HEAT_FROM and SNOW_FROM below. Set WEENIE_MODE=heat or snow to force one.

Snow is 10:1 from model snowfall water (AIFS "sf") or precipitation falling while the
model says snow (GEFS CSNOW). Temperatures are the 2 m values every 6 hours (2 and 8 AM and PM in
summer) from both models, so neither has an edge. The true afternoon high can be a little higher.

Outputs (out/weenie/, charts-data branch): weenie.png (1080x1350 share card),
summary.json. Set WEENIE_LAYOUT=landscape for 2048x1280 instead.
"""
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from brand import mark  # noqa: E402
from grib_units import water_mm  # noqa: E402
from pattern_drivers import idx_range  # noqa: E402
from snow_rule import snow_part  # noqa: E402
from wind200_map import ECMWF, exists, get, log  # noqa: E402

OUT = Path("out/weenie")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/weenie/"
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
DAYS = 15
HEAT_FROM = (4, 1)                          # month, day: first day of heat mode (Philadelphia date)
SNOW_FROM = (11, 1)                         # month, day: first day back to snow
EASTERN = ZoneInfo("America/New_York")
BOX = (37.9, 42.2, -80.2, -70.9)            # lat0, lat1, lon0, lon1 of the map (matches the card's shape)
PHL = (39.95, -75.17)
TOWNS = [("Philadelphia", 39.95, -75.17), ("Allentown", 40.60, -75.47), ("Reading", 40.34, -75.93),
         ("Lancaster", 40.04, -76.31), ("Trenton", 40.22, -74.76), ("Wilmington", 39.74, -75.55),
         ("Atlantic City", 39.36, -74.42), ("Dover", 39.16, -75.52), ("Cape May", 38.94, -74.91),
         ("Harrisburg", 40.27, -76.88), ("New York", 40.71, -74.01), ("Baltimore", 39.29, -76.61)]
CREDIT = ("Philadelphia Weather Authority  |  NOAA GEFS and ECMWF AIFS ensemble open data (CC BY 4.0). "
          "Snow at 10:1.")


def season(now=None):
    """"heat" from HEAT_FROM until SNOW_FROM by the Philadelphia calendar, "snow" the rest of the year."""
    forced = os.environ.get("WEENIE_MODE", "").strip().lower()
    if forced in ("heat", "snow"):
        return forced
    d = (now or datetime.now(timezone.utc)).astimezone(EASTERN)
    return "heat" if HEAT_FROM <= (d.month, d.day) < SNOW_FROM else "snow"


def heat_member(by, steps):
    """(lats, lons, highest temperature at each point, Philadelphia's temperature at each step), in F."""
    la, lo, _ = next(iter(by.values()))
    top = np.max([by[s][2] for s in steps if s in by], axis=0)
    series = np.array([at(*by[s], *PHL) if s in by else np.nan for s in steps])
    return la, lo, to_f(top), to_f(series)


def to_f(kelvin):
    return (kelvin - 273.15) * 1.8 + 32


def heat_colors(cuts):
    """One color per 5-degree bin, plus one below the first cut and one above the last."""
    from matplotlib.colors import LinearSegmentedColormap, to_hex
    stops = [(0, "#4B2E83"), (20, "#3F5FB5"), (35, "#5FA8D8"), (50, "#A9DCDD"), (62, "#E3F0C4"), (72, "#FCE48A"),
             (82, "#F9B04E"), (90, "#EC7031"), (97, "#C9312C"), (105, "#861A3F"), (115, "#4A0F3A")]
    cm = LinearSegmentedColormap.from_list("heat", [(t / 115, c) for t, c in stops])
    return [to_hex(cm((c + 2.5) / 115)) for c in [cuts[0] - 5, *cuts]]


# ── reading GRIB ─────────────────────────────────────────────────────────────
def decode_box(blob):
    """(lats, lons, field) cropped to the map box from a global regular lat/lon message."""
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        la0 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
        la1 = eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees")
        lo0 = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees")
        v = water_mm(h, eccodes.codes_get_values(h)).reshape(ny, nx)
    finally:
        eccodes.codes_release(h)
    lats = np.linspace(la0, la1, ny)
    lons = (lo0 + np.arange(nx) * 360.0 / nx + 180) % 360 - 180
    j = (lats >= BOX[0] - 1) & (lats <= BOX[1] + 1)
    i = (lons >= BOX[2] - 1) & (lons <= BOX[3] + 1)
    la, lo, f = lats[j], lons[i], v[np.ix_(j, i)]
    o = np.argsort(lo)
    la_o = np.argsort(la)
    return la[la_o], lo[o], f[np.ix_(la_o, o)]


def at(la, lo, f, plat, plon):
    """Value at a town, blended from the four grid points around it - the same way the map is shaded.
    The closest single point can be miles away, even out in the ocean, and then number and color disagree."""
    def spot(g, x):
        i = np.interp(x, g, np.arange(len(g))) if g[0] < g[-1] else np.interp(-x, -g, np.arange(len(g)))
        k = min(int(i), len(g) - 2)
        return k, i - k
    (j, b), (i, a) = spot(la, plat), spot(lo, plon)
    return float((f[j, i] * (1 - a) + f[j, i + 1] * a) * (1 - b) + (f[j + 1, i] * (1 - a) + f[j + 1, i + 1] * a) * b)


# ── AIFS ensemble: accumulated snowfall water, so daily steps are enough. Heat needs every step ──
def aifs(mode="snow"):
    now = datetime.now(timezone.utc)
    init = None
    for back in range(0, 48, 12):
        t = (now - timedelta(hours=back)).replace(minute=0, second=0, microsecond=0)
        t = t.replace(hour=0 if t.hour < 12 else 12)
        if exists(f"{ECMWF}/{t:%Y%m%d}/{t:%H}z/aifs-ens/0p25/enfo/{t:%Y%m%d}{t:%H}0000-360h-enfo-pf.index"):
            init = t
            break
    if init is None:
        log("AIFS: no complete run")
        return None
    param, every = ("2t", 6) if mode == "heat" else ("sf", 24)
    steps = list(range(every, 24 * DAYS + 1, every))
    recs = []
    for s in steps:
        for kind in ("cf", "pf"):
            base = f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/aifs-ens/0p25/enfo/{init:%Y%m%d}{init:%H}0000-{s}h-enfo-{kind}"
            for line in get(base + ".index", tries=3).text.splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                if r.get("param") == param and r.get("levtype") == "sfc":
                    n = int(r.get("number", 0)) if kind == "pf" else 0
                    recs.append((s, n, base + ".grib2", r))

    def one(it):
        s, n, url, r = it
        try:
            b = get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}, tries=3).content
            return s, n, decode_box(b)
        except Exception:  # noqa: BLE001
            return s, n, None
    with ThreadPoolExecutor(16) as ex:
        res = list(ex.map(one, recs))
    mem = {}
    for s, n, d in res:
        if d is not None:
            mem.setdefault(n, {})[s] = d
    members = {}
    for n, by in mem.items():
        name = f"European AI member #{n}" if n else "European AI control run"
        if mode == "heat":
            if len(by) >= len(steps) * 0.95:
                members[name] = heat_member(by, steps)
            continue
        if len(by) < len(steps):
            continue
        la, lo, last = by[steps[-1]]
        snow = last / 25.4 * 10
        daily = [at(*by[s], *PHL) / 25.4 * 10 for s in steps]
        members[name] = (la, lo, snow, np.diff([0.0] + daily))
    log(f"AIFS {init:%Y-%m-%d %HZ}: {len(members)} members")
    return init, members


# ── GEFS: 6-hour precipitation while the model says snow ─────────────────────
def gefs(mode="snow"):
    now = datetime.now(timezone.utc)
    init = None
    for back in range(0, 36, 6):
        t = (now - timedelta(hours=back)).replace(minute=0, second=0, microsecond=0)
        t = t.replace(hour=(t.hour // 6) * 6)
        if exists(f"{GEFS}/gefs.{t:%Y%m%d}/{t:%H}/atmos/pgrb2ap5/gep30.t{t:%H}z.pgrb2a.0p50.f{24 * DAYS:03d}.idx"):
            init = t
            break
    if init is None:
        log("GEFS: no complete run")
        return None
    names = ["gec00"] + [f"gep{n:02d}" for n in range(1, 31)]
    steps = list(range(6, 24 * DAYS + 1, 6))

    def one(it):
        m, s = it
        base = f"{GEFS}/gefs.{init:%Y%m%d}/{init:%H}/atmos/pgrb2ap5/{m}.t{init:%H}z.pgrb2a.0p50.f{s:03d}"
        try:
            idx = get(base + ".idx", tries=3).text
            rt = idx_range(idx, ":TMP:2 m above ground:")
            if mode == "heat":
                return m, s, decode_box(get(base, {"Range": rt}, tries=3).content) if rt else None
            line = next((ln for ln in idx.splitlines() if ":APCP:surface:" in ln), "")
            mt = re.search(r"(\d+)-(\d+) hour acc", line)
            start = int(mt.group(1)) if mt else s - 6
            ra, rc = idx_range(idx, ":APCP:surface:"), idx_range(idx, ":CSNOW:surface:")
            if not ra or not rc or not rt:
                return m, s, None
            la, lo, ap = decode_box(get(base, {"Range": ra}, tries=3).content)
            _, _, cs = decode_box(get(base, {"Range": rc}, tries=3).content)
            _, _, t2 = decode_box(get(base, {"Range": rt}, tries=3).content)
            return m, s, (start, la, lo, ap, cs, t2)
        except Exception:  # noqa: BLE001
            return m, s, None
    with ThreadPoolExecutor(24) as ex:
        res = list(ex.map(one, [(m, s) for m in names for s in steps]))
    by = {}
    for m, s, d in res:
        if d is not None:
            by.setdefault(m, {})[s] = d
    members = {}
    for m, dd in by.items():
        if len(dd) < len(steps) * 0.95:
            continue
        label = "American GEFS control run" if m == "gec00" else f"American GEFS member #{int(m[3:])}"
        if mode == "heat":
            members[label] = heat_member(dd, steps)
            continue
        la, lo = dd[steps[0]][1], dd[steps[0]][2]
        snow = np.zeros_like(dd[steps[0]][3])
        prev_total = np.zeros_like(snow)
        daily = np.zeros(DAYS)
        prev = (None, None)
        for s in steps:
            if s not in dd:
                prev = (None, None)
                continue
            start, _, _, ap, cs, t2 = dd[s]
            bucket = ap if start == s - 6 else np.clip(ap - prev_total, 0, None)
            prev_total = ap if start == 0 else prev_total + bucket
            sn = snow_part(bucket, cs, t2, *prev) / 25.4 * 10
            prev = (cs, t2)
            snow += sn
            daily[min(DAYS - 1, (s - 1) // 24)] += at(la, lo, sn, *PHL)
        members[label] = (la, lo, snow, daily)
    log(f"GEFS {init:%Y-%m-%d %HZ}: {len(members)} members")
    return init, members


# ── the card ─────────────────────────────────────────────────────────────────
def draw(card, path, *, landscape=None):
    """Render one image. Set WEENIE_LAYOUT=landscape for the wide map."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    from matplotlib.colors import ListedColormap
    from matplotlib.transforms import Bbox
    import cartopy.crs as crs
    import cartopy.feature as feature
    from shapely.geometry import box
    from shapely.ops import unary_union
    from scipy.interpolate import RegularGridInterpolator

    heat = card.get("mode") == "heat"
    if landscape is None:
        landscape = os.getenv("WEENIE_LAYOUT", "").lower() == "landscape"
    w, h = (2048, 1280) if landscape else (1080, 1350)
    header, footer = (124, 164) if landscape else (124, 188)
    mw, mh = w, h-header-footer
    ink, gray, brand = "#112F40", "#445F6F", "#056F73"
    fig = plt.figure(figsize=(w/100, h/100), dpi=100, facecolor="white")
    renderer = fig.canvas.get_renderer()

    def label(x, y, text, size, color=ink, align="left", limit=None, **kwargs):
        t = fig.text(x/w, 1-y/h, text, va="center", ha=align, color=color,
                     fontsize=.72*size, family="DejaVu Sans", **kwargs)
        if limit:
            width = t.get_window_extent(renderer).width
            if width > limit:
                t.set_fontsize(.72*size*limit/width)
        return t

    init = card.get("init_utc")
    if init is not None:
        init = init.astimezone(timezone.utc)
        stamp = "%H%M UTC %a %d %b %Y"
    else:
        # The original preview fixture omits the year.
        init = datetime.strptime(card["model_run"]+" 2000", "%HZ %a %b %d run %Y")
        stamp = "%H%M UTC %d %b"
    hour = DAYS * 24
    valid = init + timedelta(hours=hour)
    member = (card["member"].replace("European AI", "ECMWF AIFS")
              .replace("American GEFS", "NOAA GEFS"))
    inset = 36 if landscape else 26
    label(inset, 40, "The Weenie Model", 47 if landscape else 40, weight="bold")
    label(w-inset, 41, member, 30 if landscape else 25, brand, "right", weight="bold")
    init_txt = "Init  " + init.strftime(stamp)
    valid_txt = "Valid  " + valid.strftime(stamp)
    time_size = 27 if landscape else 22
    label(inset, 92, init_txt, time_size, gray, limit=.39*w)
    label(w/2, 92, f"Hour {hour}", time_size, gray, "center")
    label(w-inset, 92, valid_txt, time_size, gray, "right", limit=.39*w)

    # Increasing snowfall shifts from pale ice to teal and indigo. Reserve
    # berry and coral for the highest totals. The same bins drive the key.
    cuts = [.1, 1, 2, 3, 4, 6, 8, 12, 18, 24, 30, 36, 48, 60]
    colors = ["#DDF2F1", "#B3E5DE", "#7AD3CD", "#42B8C1", "#238EAE",
              "#2468A1", "#394694", "#6B3991", "#A33D85", "#D14C79",
              "#EA766F", "#F8A56A", "#FFCF7B", "#FFF1A4"]
    if heat:
        cuts = list(range(50, 111, 5))
        below, *colors = heat_colors(cuts)
    cmap = ListedColormap(colors)
    geo = crs.PlateCarree()
    proj = crs.LambertConformal(-75.4, 40.05)
    scale = 320 if landscape else 387
    half_w, half_h = mw*scale/2, mh*scale/2
    ax = fig.add_axes([0, footer/h, mw/w, mh/h], projection=proj)
    ax.set_xlim(-half_w, half_w)
    ax.set_ylim(-half_h, half_h)
    ax.set_facecolor("#FAFAF8")
    ax.spines["geo"].set_edgecolor("#B0C3CC")
    ax.spines["geo"].set_linewidth(.8)

    la, lo, snow = card["grid"]
    # Sample the original grid on a much finer projected mesh. No smoothing
    # or re-scaling of totals. Only color breaks change between thresholds.
    xs = np.linspace(-half_w, half_w, mw//3+1)
    ys = np.linspace(-half_h, half_h, mh//3+1)
    xy = geo.transform_points(proj, *np.meshgrid(xs, ys))
    field = RegularGridInterpolator((la, lo), snow, bounds_error=False)(
        (xy[:,:,1], xy[:,:,0]))
    if heat:
        ax.contourf(xs, ys, field, levels=np.nextafter(cuts, -np.inf), colors=[below, *colors],
                    extend="both", antialiased=False, zorder=1)
    elif np.any(field >= cuts[0]):
        # Half-open bins [low, high) match the printed legend even on plateaus.
        ax.contourf(xs, ys, field, levels=np.nextafter(cuts, -np.inf),
                    colors=colors, extend="max", antialiased=False, zorder=1)

    bounds = (-79.8, -71.0, 37.55, 42.5)
    region = box(bounds[0], bounds[2], bounds[1], bounds[3])
    def shapes(layer):
        return [g.intersection(region) for g in layer.intersecting_geometries(bounds)]
    states = shapes(feature.STATES.with_scale("10m"))
    water = region.difference(unary_union(states))
    # County lines are optional if Natural Earth is offline on the first run.
    try:
        counties = shapes(feature.NaturalEarthFeature("cultural", "admin_2_counties", "10m"))
    except OSError:
        counties = []
    if counties:
        ax.add_geometries(counties, geo, facecolor="none", edgecolor="#24334045",
                          linewidth=.45, zorder=2)
    ax.add_geometries(states, geo, facecolor="none", edgecolor="#233A4BB0",
                      linewidth=.85, zorder=3)
    ax.add_geometries([water], geo, facecolor="#DCE7EF", edgecolor="#496779",
                      linewidth=.85, zorder=4)
    mark(fig, .985, (footer + 12) / h, 20)
    ax.text(0.025, 0.045, "NOT A FORECAST", transform=ax.transAxes, ha="left", va="bottom",
            fontsize=14, weight="bold", color="white", zorder=8,
            bbox=dict(boxstyle="square,pad=0.45", facecolor="#E8702A", edgecolor="none"))

    # City centers (GeoNames). Keep the production list and JSON unchanged.
    extra = [
        ("Scranton",41.409,-75.665), ("Toms River",39.954,-74.198),
        ("Washington",38.895,-77.036), ("Vineland",39.486,-75.026),
        ("Stroudsburg",40.987,-75.195), ("Pottsville",40.686,-76.195),
        ("Williamsport",41.241,-77.001), ("York",39.963,-76.728),
        ("Annapolis",38.979,-76.492), ("Salisbury",38.361,-75.599),
        ("Long Branch",40.304,-73.992), ("Morristown",40.797,-74.482),
        ("Stamford",41.053,-73.539), ("Port Jervis",41.375,-74.693),
        ("Poughkeepsie",41.7,-73.921), ("Hazleton",40.958,-75.975),
        ("Bel Air",39.536,-76.348), ("Georgetown",38.69,-75.385),
        ("Easton",38.774,-76.076), ("Bloomsburg",41.004,-76.455),
        ("Lebanon",40.341,-76.411), ("Elkton",39.607,-75.833),
        ("Monticello",41.656,-74.689), ("Lewisburg",40.965,-76.884),
        ("Frederick",39.414,-77.411), ("State College",40.793,-77.86),
        ("Hagerstown",39.642,-77.72), ("Chambersburg",39.938,-77.661),
        ("Gettysburg",39.831,-77.231), ("Altoona",40.519,-78.395),
        ("Bridgeport",41.179,-73.189), ("Doylestown",40.31,-75.13),
        ("New Brunswick",40.486,-74.452), ("New City",41.148,-73.989),
        ("Binghamton",42.099,-75.918), ("Ocean City",38.337,-75.085),
        ("New Haven",41.308,-72.928), ("Islip",40.73,-73.21),
        ("Southampton",40.884,-72.39), ("New London",41.356,-72.1),
        ("Cumberland",39.653,-78.763), ("Winchester",39.186,-78.163),
        ("Manassas",38.751,-77.475), ("Newburgh",41.503,-74.01),
        ("Waterbury",41.558,-73.052)]
    sampling = RegularGridInterpolator((la, lo), snow, bounds_error=False)
    # Each town gets a dot on its exact spot, and its name goes wherever it covers the most of its own state
    # (not the ocean or the state across the river) without touching another label.
    from shapely import contains_xy
    from shapely.geometry import Point
    land_all = unary_union(states)
    badge = ax.texts[0].get_window_extent(renderer).padded(14)
    occupied = [badge]
    # side, horizontal shift, name height, number height (pixels from the dot), and a small nudge toward the plain sides
    SIDES = [("left", 12, -15, 15, 0), ("right", -12, -15, 15, .03), ("center", 0, -53, -23, .05), ("center", 0, 22, 52, .08),
             ("center", -20, -53, -23, .06), ("center", 20, -53, -23, .06), ("center", -20, 22, 52, .09), ("center", 20, 22, 52, .09),
             ("left", 5, -50, -20, .1), ("right", -5, -50, -20, .1), ("left", 5, 20, 50, .12), ("right", -5, 20, 50, .12)]

    for name, lat, lon in TOWNS+extra:
        px, py = proj.transform_point(lon, lat, geo)
        x, y = mw/2+px/scale, header+mh/2-py/scale
        if not (12 < x < mw-12 and header+12 < y < h-footer-12):
            continue
        phl = name == "Philadelphia"
        v = card["phl"] if phl else at(la, lo, snow, lat, lon)
        dot = Bbox.from_bounds(x-7, h-y-7, 14, 14)
        if not np.isfinite(v) or any(dot.overlaps(r) for r in occupied):
            continue
        home = min(states, key=lambda g: g.distance(Point(lon, lat)))
        if home.area < .05:                                  # Washington: its name is wider than the District
            home = land_all
        size = (29 if landscape else 27) + (4 if phl else 0)
        words = (name, f"{v:.0f}°" if heat else f"{v:.1f}″")
        bold = ("bold" if phl else "normal", "bold")
        best = None
        # Delaware is narrower than the word Wilmington: keep it on the land side of the river.
        for ha, dx, y1, y2, nudge in ([("center", -34, 22, 52, 0)] if name == "Wilmington" else SIDES):
            texts = [label(x+dx, y+y1, words[0], size-7, ink, ha, weight=bold[0]),
                     label(x+dx, y+y2, words[1], size, ink, ha, weight=bold[1])]
            rect = Bbox.union([t.get_window_extent(renderer) for t in texts])
            for t in texts:
                t.remove()
            if (rect.x0 < 8 or rect.x1 > mw-8 or rect.y0 < footer+8 or rect.y1 > h-header-8
                    or any(rect.padded(6).overlaps(r) for r in occupied)):
                continue
            gx, gy = np.meshgrid(np.linspace(rect.x0, rect.x1, 15), np.linspace(rect.y0, rect.y1, 7))
            ll = geo.transform_points(proj, (gx-mw/2)*scale, (gy-footer-mh/2)*scale)
            inside = contains_xy(home, ll[:,:,0], ll[:,:,1]).mean()
            if best is None or inside-nudge > best[0]:
                best = (inside-nudge, inside, rect, ha, dx, y1, y2, ll)
        # The main towns always show; an extra one is skipped if it would sit mostly outside its state.
        if best is None or (best[1] < .6 and (name, lat, lon) not in TOWNS):
            continue
        _, _, rect, ha, dx, y1, y2, ll = best
        # Choose the text color from the map beneath the label. A quiet
        # halo keeps borders and nearby color transitions from hiding text.
        land = ~contains_xy(water, ll[:,:,0], ll[:,:,1])
        under = np.where(land, sampling((ll[:,:,1], ll[:,:,0])), -999)
        dark = np.mean((under >= 90) if heat else ((under >= 4) & (under < 30))) >= .5
        fg, bg = ("white", "#19264E") if dark else (ink, "white")
        halo = [pe.withStroke(linewidth=5, foreground=bg, alpha=.17),
                pe.withStroke(linewidth=2.4, foreground=bg, alpha=.64)]
        label(x+dx, y+y1, words[0], size-7, fg, ha, weight=bold[0], path_effects=halo)
        label(x+dx, y+y2, words[1], size, fg, ha, weight=bold[1], path_effects=halo)
        ax.plot([px], [py], "o", ms=8 if phl else 5.5, mfc="#E8702A" if phl else "white", mec=ink, mew=1.1, zorder=9)
        occupied += [rect.padded(6), dot]

    # Use the full map width and put the key just below the plotted field.
    base = h-footer
    label(inset, base+28, "Highest temperature in 15 days (°F)" if heat else "Total snowfall (inches, 10:1 ratio)", 25 if landscape else 23, weight="bold")
    if card.get("peak_day"):
        label(w-inset, base+28, ("Philly peak: " if heat else "Snowiest day in Philly: ")+card["peak_day"],
              22 if landscape else 20, gray, "right")
    span = w-2*inset
    bar = fig.add_axes([inset/w, (footer-72)/h, span/w, 20/h])
    bar.imshow(np.arange(len(colors))[None,:], origin="lower", cmap=cmap,
               interpolation="nearest", aspect="auto", vmin=0, vmax=len(colors)-1)
    bar.set_axis_off()
    for i, value in enumerate(cuts):
        label(inset+span*i/len(cuts), base+92, f"{value:g}" + ("+" if i==len(cuts)-1 else ""),
              21 if landscape else 20, ink, "center")
    brand_y = h-26 if landscape else h-55
    label(inset, brand_y, "Philadelphia Weather Authority", 23 if landscape else 20,
          brand, weight="bold")
    label(478 if landscape else w-inset, brand_y, "phillyweatherauthority.com",
          20 if landscape else 19, gray, "left" if landscape else "right")
    label(w-inset if landscape else inset, h-26,
          "NOAA GEFS and ECMWF AIFS ensemble open data (CC BY 4.0).   Cities: GeoNames.org",
          17, gray, "right" if landscape else "left")
    fig.savefig(path, dpi=100, facecolor="white")
    plt.close(fig)


def daily_highs(series):
    """Highest of the four 6-hourly temperatures in each 24 hours of the run (NaN if all are missing)."""
    q = np.reshape(series, (DAYS, 4))
    return np.where(np.isnan(q).all(1), np.nan, np.where(np.isnan(q), -np.inf, q).max(1))


def draw_plume(card, path):
    """Companion chart: every member's Philadelphia snow building over the 15 days, or its daily highs."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ink, gray, orange, teal = "#112F40", "#445F6F", "#E8702A", "#42B8C1"
    heat = card.get("mode") == "heat"
    fig = plt.figure(figsize=(10.8, 4.3), dpi=100, facecolor="white")
    fig.text(0.05, 0.925, f"Philadelphia {'highs' if heat else 'snow'}, all {card['n']} members", color=ink,
             fontsize=16, weight="bold", family="DejaVu Sans", va="center")
    fig.text(0.95, 0.925, "\u2501 every other member", color=teal, fontsize=13,
             weight="bold", family="DejaVu Sans", ha="right", va="center")
    fig.text(0.73, 0.925, "\u2501 the weenie (the map)", color=orange, fontsize=13,
             weight="bold", family="DejaVu Sans", ha="right", va="center")
    ax = fig.add_axes([0.065, 0.165, 0.885, 0.64], facecolor="white")
    days = np.arange(1, DAYS + 1) if heat else np.arange(DAYS + 1)
    line = daily_highs if heat else (lambda c: np.concatenate([[0.0], np.cumsum(c)]))
    for c in card.get("plumes", []):
        ax.plot(days, line(c), color=teal, lw=0.9, alpha=0.5)
    if card.get("weenie_daily") is not None:
        ax.plot(days, line(card["weenie_daily"]), color=orange, lw=2.8)
    if heat:
        ax.set_xlim(1, DAYS)
        ax.set_xticks(range(1, DAYS + 1, 2))
        ax.margins(y=0.06)
    else:
        ax.set_xlim(0, DAYS)
        ax.set_ylim(0, max(2.0, card["phl"] * 1.08))
        ax.set_xticks(range(0, DAYS + 1, 3))
    for sp in ("right", "top"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(gray)
    ax.tick_params(colors=gray, labelsize=11, length=3)
    ax.grid(axis="y", color="#112F401c", lw=0.8)
    ax.set_ylabel("High each day (°F)" if heat else "Total snow (in)", color=gray, fontsize=12)
    ax.set_xlabel("Forecast day", color=gray, fontsize=12, labelpad=2)
    fig.text(0.05, 0.028, "Philadelphia Weather Authority  |  NOAA GEFS and ECMWF AIFS ensemble "
             "open data (CC BY 4.0). Not a forecast.", color=gray, fontsize=9.5, family="DejaVu Sans")
    fig.savefig(path, dpi=100, facecolor="white")
    plt.close(fig)


def heat_words(phl, best, peak, run):
    """The heat half of summary.json. Its names end in _f so nothing reads degrees as inches."""
    la, lo, top, _ = run
    return {"weenie": {"member": best, "philadelphia_f": round(phl[best]), "peak": peak,
                       "towns_f": {t: round(at(la, lo, top, tla, tlo)) for t, tla, tlo in TOWNS}},
            "others_mean_f": round(float(np.mean([v for k, v in phl.items() if k != best]))),
            "median_f": round(float(np.median(list(phl.values())))),
            "members_90f_plus": int(sum(v >= 90 for v in phl.values())),
            "note": "Cherry-picked on purpose: the single hottest member. Not a forecast."}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    mode = season()
    heat = mode == "heat"
    log(f"mode: {mode}")
    a, g = aifs(mode), gefs(mode)
    pool = {}
    runs = {}
    if a:
        runs["AIFS"] = a[0]
        pool.update(a[1])
    if g:
        runs["GEFS"] = g[0]
        pool.update(g[1])
    if len(pool) < 20:
        raise SystemExit(f"Only {len(pool)} members; not drawing.")
    key = "|".join(f"{k}:{v:%Y%m%d%H}" for k, v in sorted(runs.items())) + ("|heat" if heat else "")
    if not os.environ.get("FORCE"):
        try:
            if requests.get(RAW + "summary.json", timeout=30).json().get("runs_key") == key:
                log("already published")
                Path("out/SKIP").write_text("")
                return
        except Exception:  # noqa: BLE001
            pass
    phl = {k: at(v[0], v[1], v[2], *PHL) for k, v in pool.items()}
    top = max(float(np.nanmax(v[2])) for v in pool.values())
    if not heat and top > 150:                    # nothing near here gets that in 15 days: keep the last good card and say so
        raise SystemExit(f"Snow total of {top:.0f} inches is not believable; not publishing.")
    best = max(phl, key=phl.get)
    la, lo, snow, daily = pool[best]
    n = len(pool)
    others = [v for k, v in phl.items() if k != best]
    model = "AIFS" if best.startswith("European") else "GEFS"
    init = runs[model]
    peak = None
    if heat:
        t = (init + timedelta(hours=6 * (int(np.nanargmax(daily)) + 1))).astimezone(EASTERN)
        peak = f"{t:%a %b} {t.day}, {t.hour % 12 or 12} {t:%p}"
    elif np.max(daily) >= 1:
        peak_d = (init + timedelta(days=int(np.argmax(daily)) + 1)).astimezone(timezone(timedelta(hours=-5)))
        peak = f"{peak_d:%a %b} {peak_d.day}"
    card = {"mode": mode, "n": n, "phl": phl[best], "member": best, "init_utc": init,
            "plumes": [v[3] for k, v in pool.items() if k != best], "weenie_daily": daily,
            "peak_day": peak, "grid": (la, lo, snow), "all_phl": list(phl.values()),
            "others_mean": float(np.mean(others))}
    draw(card, OUT / "weenie.png")
    draw_plume(card, OUT / "weenie_plume.png")
    s = {"runs_key": key, "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
         "mode": mode,
         "runs": {k: f"{v:%Y-%m-%dT%HZ}" for k, v in runs.items()}, "members": n}
    s |= heat_words(phl, best, peak, pool[best]) if heat else {
         "weenie": {"member": best, "philadelphia_in": round(phl[best], 1), "biggest_day": peak,
                    "towns_in": {t: round(at(la, lo, snow, tla, tlo), 1) for t, tla, tlo in TOWNS}},
         "others_mean_in": round(float(np.mean(others)), 1), "median_in": round(float(np.median(list(phl.values()))), 1),
         "members_6in_plus": int(sum(v >= 6 for v in phl.values())),
         "note": "Cherry-picked on purpose: the single snowiest member. Not a forecast."}
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s))
    try:
        from weenie_play import play
        play(best, init, OUT / "play", mode)
    except Exception as e:  # noqa: BLE001
        print(f"::warning::the winning run was not animated: {e!r}")
        import shutil
        shutil.rmtree(OUT / "play", ignore_errors=True)


if __name__ == "__main__":
    main()
