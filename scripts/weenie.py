#!/usr/bin/env python3
"""The Weenie Model - phillyweatherauthority.com.

Each run selects the ensemble member with the greatest 15-day snowfall in
Philadelphia, out of all GEFS (31) and ECMWF AIFS ensemble (51) members, and maps that one
member's snowfall. It is real model output, cherry-picked on purpose.

Honesty is built into the image so a screenshot can't pass as a forecast: "NOT A FORECAST"
across the map, the line "1 of N ensemble members - the other N-1 average X inches" and a
strip with every member's Philadelphia total. Keep all three in any redesign.

Snow is 10:1 from model snowfall water (AIFS "sf") or precipitation falling while the
model says snow (GEFS CSNOW).

Outputs (out/weenie/, charts-data branch): weenie.png (1080x1350 share card),
summary.json.
"""
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from pattern_drivers import idx_range  # noqa: E402
from wind200_map import ECMWF, exists, get, log  # noqa: E402

OUT = Path("out/weenie")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/weenie/"
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
DAYS = 15
BOX = (37.9, 42.2, -80.2, -70.9)            # lat0, lat1, lon0, lon1 of the map (matches the card's shape)
PHL = (39.95, -75.17)
TOWNS = [("Philadelphia", 39.95, -75.17), ("Allentown", 40.60, -75.47), ("Reading", 40.34, -75.93),
         ("Lancaster", 40.04, -76.31), ("Trenton", 40.22, -74.76), ("Wilmington", 39.74, -75.55),
         ("Atlantic City", 39.36, -74.42), ("Dover", 39.16, -75.52), ("Cape May", 38.94, -74.91),
         ("Harrisburg", 40.27, -76.88), ("New York", 40.71, -74.01), ("Baltimore", 39.29, -76.61)]
CREDIT = ("Philadelphia Weather Authority  |  NOAA GEFS and ECMWF AIFS ensemble open data (CC BY 4.0). "
          "Snow at 10:1.")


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
        v = eccodes.codes_get_values(h).reshape(ny, nx)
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
    return float(f[int(np.argmin(np.abs(la - plat))), int(np.argmin(np.abs(lo - plon)))])


# ── AIFS ensemble: accumulated snowfall water, so daily steps are enough ──────
def aifs():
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
    steps = list(range(24, 24 * DAYS + 1, 24))
    recs = []
    for s in steps:
        for kind in ("cf", "pf"):
            base = f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/aifs-ens/0p25/enfo/{init:%Y%m%d}{init:%H}0000-{s}h-enfo-{kind}"
            for line in get(base + ".index", tries=3).text.splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                if r.get("param") == "sf" and r.get("levtype") == "sfc":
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
        if len(by) < len(steps):
            continue
        la, lo, last = by[steps[-1]]
        scale = 1000.0 if np.nanmax(last) < 5 else 1.0          # metres of water -> mm
        snow = last * scale / 25.4 * 10
        daily = [at(*by[s], *PHL) * scale / 25.4 * 10 for s in steps]
        members[f"European AI member #{n}" if n else "European AI control run"] = (la, lo, snow, np.diff([0.0] + daily))
    log(f"AIFS {init:%Y-%m-%d %HZ}: {len(members)} members")
    return init, members


# ── GEFS: 6-hour precipitation while the model says snow ─────────────────────
def gefs():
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
            line = next((ln for ln in idx.splitlines() if ":APCP:surface:" in ln), "")
            mt = re.search(r"(\d+)-(\d+) hour acc", line)
            start = int(mt.group(1)) if mt else s - 6
            ra, rc = idx_range(idx, ":APCP:surface:"), idx_range(idx, ":CSNOW:surface:")
            if not ra or not rc:
                return m, s, None
            la, lo, ap = decode_box(get(base, {"Range": ra}, tries=3).content)
            _, _, cs = decode_box(get(base, {"Range": rc}, tries=3).content)
            return m, s, (start, la, lo, ap, cs)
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
        la, lo = dd[steps[0]][1], dd[steps[0]][2]
        snow = np.zeros_like(dd[steps[0]][3])
        prev_total = np.zeros_like(snow)
        daily = np.zeros(DAYS)
        for s in steps:
            if s not in dd:
                continue
            start, _, _, ap, cs = dd[s]
            bucket = ap if start == s - 6 else np.clip(ap - prev_total, 0, None)
            prev_total = ap if start == 0 else prev_total + bucket
            sn = np.where(cs >= 0.5, bucket, 0.0) / 25.4 * 10
            snow += sn
            daily[min(DAYS - 1, (s - 1) // 24)] += at(la, lo, sn, *PHL)
        label = "American GEFS control run" if m == "gec00" else f"American GEFS member #{int(m[3:])}"
        members[label] = (la, lo, snow, daily)
    log(f"GEFS {init:%Y-%m-%d %HZ}: {len(members)} members")
    return init, members


# ── the card ─────────────────────────────────────────────────────────────────
def draw(card, path):
    """Render the Philadelphia snowfall plate at 1080 by 1350 pixels."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patheffects as pe
    from matplotlib.colors import LinearSegmentedColormap, to_rgb
    import cartopy.crs as crs
    import cartopy.feature as feature
    from scipy.interpolate import RegularGridInterpolator
    from shapely.geometry import box

    paper, ink, gray = "#FAF9F4", "#142933", "#475D64"
    fig = plt.figure(figsize=(10.8, 13.5), dpi=100, facecolor=paper)
    def label(x, y, text, size, color=ink, align="left", **kwargs):
        fig.text(x/1080, 1-y/1350, text, va="center", ha=align, color=color,
                 fontsize=.72*size, family="DejaVu Sans", **kwargs)

    # The selected member can have a different cycle from the other model.
    # Always compute the accumulation endpoint from its UTC initialization.
    init = card.get("init_utc")
    if init is not None:
        init = init.astimezone(timezone.utc)
        stamp = "%HZ %b %d, %Y"
    else:
        # Original preview.py supplies a yearless December sample. Use a
        # reference calendar for the offset and omit the year on both labels.
        init = datetime.strptime(card["model_run"]+" 2000", "%HZ %a %b %d run %Y")
        stamp = "%HZ %b %d"
    hour = DAYS * 24
    valid = init + timedelta(hours=hour)
    member = (card["member"].replace("European AI", "ECMWF AIFS")
              .replace("American GEFS", "NOAA GEFS"))
    label(52, 60, "The Weenie Model", 48, weight="bold")
    label(1026, 64, member, 26, gray, "right")
    hot = "#C64E27"
    label(54, 106, f"The snowiest of {card['n']} ensemble members, cherry-picked on purpose. "
          "Not a forecast.", 21, hot, weight="bold")
    label(54, 146, "Init: " + init.strftime(stamp), 22)
    label(540, 146, f"Forecast hour: {hour}", 22, ink, "center")
    label(1026, 146, "Valid: " + valid.strftime(stamp), 22, ink, "right")

    # A full-width plate with a little space beyond the labelled region.
    geo = crs.PlateCarree()
    proj = crs.LambertConformal(-75.36, 39.92)
    top, height, scale = 172, 800, 350  # map top and height in pixels, projected metres per pixel
    half_w, half_h = 540*scale, height*scale/2
    extent = (-half_w, half_w, -half_h, half_h)
    ax = fig.add_axes([0, (1350-top-height)/1350, 1, height/1350], projection=proj)
    ax.set_xlim(*extent[:2])
    ax.set_ylim(*extent[2:])
    ax.set_axis_off()
    region = box(-78.3, 38.0, -72.4, 41.8)
    states = [g.intersection(region) for g in feature.STATES.with_scale("10m")
              .intersecting_geometries((-78.3, -72.4, 38.0, 41.8))]
    levels = [0, 1, 2, 4, 6, 8, 12, 18, 24, 36, 48, 60]
    colors = ["#EEF1EB", "#D0E6E3", "#AADBD9", "#73BFCA", "#489EB9",
              "#3079A1", "#284F80", "#302F61", "#624077", "#9D537A",
              "#CE7E72", "#F0B979"]
    cmap = LinearSegmentedColormap.from_list("winter", colors)
    la, lo, snow = card["grid"]
    # Interpolate in geographic space, then shade on the projected pixel grid.
    X, Y = np.meshgrid((np.arange(1080)+.5)*scale-half_w,
                       (np.arange(height)+.5)*scale-half_h)
    coords = geo.transform_points(proj, X, Y)
    field = RegularGridInterpolator((la, lo), snow, bounds_error=False)(
        (coords[:,:,1], coords[:,:,0]))
    shade = np.interp(field, levels, np.linspace(0, 1, len(levels)))
    def layer(data, z):
        ax.imshow(data, extent=extent, origin="lower", interpolation="nearest", zorder=z)
    layer(cmap(shade), 0)
    # Mask ocean with a translucent wash, retaining the model field beneath.
    from shapely.ops import unary_union
    water = region.difference(unary_union(states))
    ax.add_geometries([water], geo, facecolor="#6B929F40", edgecolor="none", zorder=1)
    ax.add_geometries(states, geo, facecolor="none", edgecolor="#FEFFFF99",
                      linewidth=1.5, zorder=2)
    ax.add_geometries(states, geo, facecolor="none", edgecolor="#19394399",
                      linewidth=.6, zorder=3)
    veil = np.ones((height, 1, 4))
    veil[:,:,:3] = to_rgb(paper)
    veil[:,0,3] = np.interp(np.arange(height), [0, 60, height-60, height-1], [1, 0, 0, 1])
    layer(veil, 4)

    # The stamp: repeated across the map so no crop of it escapes the label.
    for yy in (0.2, 0.5, 0.8):
        for xx in (0.22, 0.72):
            ax.text(xx, yy, "NOT A FORECAST", transform=ax.transAxes, rotation=20, ha="center",
                    va="center", fontsize=30, weight="bold", color=ink, alpha=0.13, zorder=4.5)
    ax.text(0.975, 0.06, "NOT A FORECAST", transform=ax.transAxes, ha="right", va="bottom",
            fontsize=15, weight="bold", color=paper, zorder=6,
            bbox=dict(boxstyle="square,pad=0.45", facecolor=hot, edgecolor="none"))

    # Use the local map tone as a soft halo for the type.
    for name, lat, lon in TOWNS:
        phl = name == "Philadelphia"
        val = card["phl"] if phl else at(la, lo, snow, lat, lon)
        x, y = ax.transData.transform(proj.transform_point(lon, lat, geo))
        y = 1350-y
        left = name in {"Reading", "Lancaster", "Wilmington", "Baltimore", "Dover"}
        dx = -14 if left else 14
        dy = 0
        align = "right" if left else "left"
        if name in {"Harrisburg", "New York", "Allentown"}:
            align, dx, dy = "center", 0, -42
        if name == "Cape May":
            dy = -14
        if phl:
            dx = 21
        ax.plot(lon, lat, "o", ms=10 if phl else 5, color="#C64E27" if phl else ink,
                mec=paper, mew=1.8 if phl else 1, transform=geo, zorder=5)
        value = f'{val:.1f}″' if np.isfinite(val) else "N/A"
        direction = {"left": 1, "right": -1, "center": 0}[align]
        sx = round(x+dx+direction*len(name)*6)
        row = min(height-1, max(0, round(height-1-(y+dy-top))))
        tone = shade[row, min(1079, max(0, sx))]
        dark = .41 < tone < .91
        foreground, back = (paper, "#153251") if dark else (ink, paper)
        for i, text in enumerate([name, value]):
            baseline = y+dy+(-12 if i == 0 else 15)
            halo = [pe.withStroke(linewidth=w, foreground=back, alpha=a)
                    for w, a in [(9,.10),(6,.17),(3,.35),(1.6,.56)]]
            label(x+dx, baseline, text, (26 if phl else 22) if not i else 24,
                  foreground, align, weight="bold" if phl or i else "normal",
                  path_effects=halo)

    label(54, 992, "Snowfall in inches", 23, weight="bold")
    if card.get("peak_day"):
        label(1026, 992, "Snowiest day in Philly: "+card["peak_day"], 22, gray, "right")
    bar = fig.add_axes([54/1080, (1350-1030)/1350, 972/1080, 14/1350])
    bar.imshow(np.linspace(0, 1, 972)[None,:], cmap=cmap, aspect="auto")
    bar.set_axis_off()
    for x, level in zip(np.linspace(54,1026,len(levels)), levels):
        label(x, 1048, str(level) if level < 60 else "60+", 19, gray, "center")

    # Reality check: every member's Philadelphia total, the weenie against the typical member.
    vals = np.asarray(card["all_phl"], float)
    med = float(np.median(vals))
    label(54, 1092, "Reality check: every member's Philadelphia total", 21, weight="bold")
    strip = fig.add_axes([54/1080, (1350-1172)/1350, 972/1080, 58/1350], facecolor=paper)
    jitter = np.random.default_rng(3).uniform(0.2, 0.8, len(vals))
    strip.scatter(vals, jitter, s=26, color="#489EB9", alpha=0.75, lw=0)
    strip.scatter([card["phl"]], [0.5], s=170, color=hot, edgecolor=paper, lw=1.8, zorder=3)
    strip.axvline(med, color=ink, lw=1.4, ls=(0, (4, 3)))
    strip.set_xlim(-0.4, max(6.0, card["phl"] * 1.06))
    strip.set_ylim(0, 1)
    strip.set_yticks([])
    for sp in ("left", "right", "top"):
        strip.spines[sp].set_visible(False)
    strip.spines["bottom"].set_color(gray)
    strip.tick_params(colors=gray, labelsize=11, length=3)
    label(1026, 1092, f"typical member {med:.1f}″   the weenie {card['phl']:.1f}″", 19, gray, "right")
    label(54, 1212, f"1 of {card['n']} ensemble members. The other {card['n'] - 1} average "
          f"{card['others_mean']:.1f} inches.", 24, ink, weight="bold")
    label(54, 1250, "Snow-to-liquid ratio 10:1", 21)
    label(1026, 1250, "Philadelphia Weather Authority", 21, ink, "right")
    label(54, 1290, "NOAA GEFS and ECMWF AIFS ensemble open data (CC BY 4.0).", 17, gray)
    label(1026, 1290, "phillyweatherauthority.com", 18, gray, "right")
    fig.savefig(path, dpi=100, facecolor=paper)
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    a, g = aifs(), gefs()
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
    key = "|".join(f"{k}:{v:%Y%m%d%H}" for k, v in sorted(runs.items()))
    if not os.environ.get("FORCE"):
        try:
            if requests.get(RAW + "summary.json", timeout=30).json().get("runs_key") == key:
                log("already published")
                Path("out/SKIP").write_text("")
                return
        except Exception:  # noqa: BLE001
            pass
    phl = {k: at(v[0], v[1], v[2], *PHL) for k, v in pool.items()}
    best = max(phl, key=phl.get)
    la, lo, snow, daily = pool[best]
    n = len(pool)
    others = [v for k, v in phl.items() if k != best]
    model = "AIFS" if best.startswith("European") else "GEFS"
    init = runs[model]
    peak = None
    if np.max(daily) >= 1:
        peak_d = (init + timedelta(days=int(np.argmax(daily)) + 1)).astimezone(timezone(timedelta(hours=-5)))
        peak = f"{peak_d:%a %b} {peak_d.day}"
    card = {"n": n, "phl": phl[best], "member": best, "init_utc": init,
            "peak_day": peak, "grid": (la, lo, snow), "all_phl": list(phl.values()),
            "others_mean": float(np.mean(others))}
    draw(card, OUT / "weenie.png")
    s = {"runs_key": key, "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
         "runs": {k: f"{v:%Y-%m-%dT%HZ}" for k, v in runs.items()}, "members": n,
         "weenie": {"member": best, "philadelphia_in": round(phl[best], 1), "biggest_day": peak,
                    "towns_in": {t: round(at(la, lo, snow, tla, tlo), 1) for t, tla, tlo in TOWNS}},
         "others_mean_in": round(float(np.mean(others)), 1), "median_in": round(float(np.median(list(phl.values()))), 1),
         "members_6in_plus": int(sum(v >= 6 for v in phl.values())),
         "note": "Cherry-picked on purpose: the single snowiest member. Not a forecast."}
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s))


if __name__ == "__main__":
    main()
