#!/usr/bin/env python3
"""The Weenie Model - phillyweatherauthority.com.

Every run, find the single snowiest Philadelphia outcome among all GEFS (31) and ECMWF AIFS
ensemble (51) members over the next 15 days, and draw that one member's snow map as a
deliberately over-the-top share card. It is real model output, shamelessly cherry-picked.

Honesty is built into the image itself, so a screenshot can't pass as a forecast:
"NOT A FORECAST" across the map, and the line "1 of N ensemble members - the other N-1
average X inches" with a dot strip of every member's Philadelphia total.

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
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import cartopy.crs as ccrs
    import cartopy.feature as cfeature
    from matplotlib.colors import BoundaryNorm, ListedColormap
    import matplotlib.patheffects as pe

    INK, PAPER, HOT, GOLD = "#170f2b", "#f6f1ff", "#ff3d6e", "#ffd23f"
    fig = plt.figure(figsize=(10.8, 13.5), dpi=100, facecolor=INK)
    halo = [pe.withStroke(linewidth=3, foreground="white")]

    fig.text(0.05, 0.955, "THE WEENIE MODEL", color=GOLD, fontsize=46, weight="black", va="top")
    fig.text(0.05, 0.893, f"The snowiest of {card['n']} ensemble members, every run. Shamelessly cherry-picked.",
             color=PAPER, fontsize=14.5, va="top")

    # headline number
    pv = card["phl"]
    big = f'{pv:.1f}"' if pv >= 0.95 else "a coating"
    fig.text(0.05, 0.845, "PHILADELPHIA", color=HOT, fontsize=19, weight="bold", va="top")
    fig.text(0.05, 0.815, big, color="white", fontsize=84, weight="black", va="top")
    side = f"{card['member']}\n{card['model_run']}"
    if card.get("peak_day"):
        side += f"\nBiggest day: {card['peak_day']}"
    fig.text(0.53, 0.80, side, color=PAPER, fontsize=15, va="top", linespacing=1.5)

    # map
    ax = fig.add_axes([0.05, 0.27, 0.90, 0.44], projection=ccrs.LambertConformal(-75.8, 40.0))
    ax.set_extent([BOX[2], BOX[3], BOX[0], BOX[1]], ccrs.PlateCarree())
    lev = [0.1, 1, 2, 4, 6, 8, 12, 18, 24, 30, 36, 48, 60]
    cols = ["#dbe9f6", "#bdd7ee", "#8fbfe3", "#5a9bd3", "#2f6fba", "#1e3f9a", "#6b3fa0",
            "#a13ca8", "#d14ca8", "#ff6f91", "#ffa3b8", "#ffd8e1"]
    cmap = ListedColormap(cols)
    cmap.set_over("#ffffff")
    norm = BoundaryNorm(lev, cmap.N)
    ax.add_feature(cfeature.OCEAN.with_scale("10m"), facecolor="#2b2147", zorder=0)
    ax.add_feature(cfeature.LAND.with_scale("10m"), facecolor="#3a2f5c", zorder=0)
    la, lo, snow = card["grid"]
    from scipy.ndimage import zoom
    fz = 4 if len(lo) < 60 else 2                       # smooth the 0.25/0.5 degree grid for display
    lo_f = np.linspace(lo[0], lo[-1], len(lo) * fz)
    la_f = np.linspace(la[0], la[-1], len(la) * fz)
    sf = np.clip(zoom(snow, fz, order=1), 0, None)
    cf = ax.contourf(lo_f, la_f, np.ma.masked_less(sf, 0.1), levels=lev, cmap=cmap, norm=norm, extend="max",
                     transform=ccrs.PlateCarree(), zorder=1)
    ax.add_feature(cfeature.STATES.with_scale("10m"), edgecolor="#ffffffaa", linewidth=0.8, zorder=2)
    ax.add_feature(cfeature.COASTLINE.with_scale("10m"), edgecolor="white", linewidth=0.9, zorder=2)
    for name, tla, tlo in TOWNS:
        v = at(la, lo, snow, tla, tlo)
        ax.plot(tlo, tla, "o", ms=4, color="white", mec=INK, transform=ccrs.PlateCarree(), zorder=4)
        txt = (f"{v:.1f}\"" if v < 9.95 else f"{v:.0f}\"") if v >= 0.95 else "-"
        ax.text(tlo + 0.06, tla + 0.06, f"{name} {txt}",
                fontsize=11.5, weight="bold", color=INK, path_effects=halo,
                transform=ccrs.PlateCarree(), zorder=5)
    # the stamp: repeated across the map so no crop escapes it
    for yy in (0.18, 0.5, 0.82):
        for xx in (0.2, 0.62):
            ax.text(xx, yy, "NOT A FORECAST", transform=ax.transAxes, rotation=22, ha="center",
                    va="center", fontsize=27, weight="black", color="white", alpha=0.22, zorder=6)
    ax.text(0.99, 0.015, "NOT A FORECAST", transform=ax.transAxes, ha="right", va="bottom",
            fontsize=13, weight="black", color=HOT, path_effects=[pe.withStroke(linewidth=3, foreground="white")],
            zorder=7)
    ax.spines["geo"].set_edgecolor(GOLD)
    ax.spines["geo"].set_linewidth(2)
    cax = fig.add_axes([0.05, 0.255, 0.90, 0.011])
    cb = fig.colorbar(cf, cax=cax, orientation="horizontal", ticks=lev[1:])
    cb.ax.tick_params(colors=PAPER, labelsize=10)
    cb.outline.set_visible(False)
    fig.text(0.05, 0.226, f"Snow, next {DAYS} days (inches)", color=PAPER, fontsize=10.5)

    # reality check strip
    ax2 = fig.add_axes([0.05, 0.10, 0.90, 0.085], facecolor=INK)
    vals = np.array(card["all_phl"])
    rng = np.random.default_rng(3)
    ax2.scatter(vals, rng.uniform(0.2, 0.8, len(vals)), s=34, color="#8fbfe3", alpha=0.8, lw=0)
    ax2.scatter([pv], [0.5], s=260, color=HOT, edgecolor="white", lw=2, zorder=3)
    med = float(np.median(vals))
    ax2.axvline(med, color=GOLD, lw=2, ls="--")
    ax2.set_ylim(0, 1)
    ax2.set_xlim(-0.5, max(6, pv * 1.08))
    ax2.set_yticks([])
    for sp in ("left", "right", "top"):
        ax2.spines[sp].set_visible(False)
    ax2.spines["bottom"].set_color(PAPER)
    ax2.tick_params(colors=PAPER, labelsize=10)
    ax2.text(med, 1.02, f"  typical member: {med:.1f}\"", color=GOLD, fontsize=11.5, va="bottom", weight="bold")
    ax2.text(pv, 1.02, "the weenie", color=HOT, fontsize=11.5, va="bottom", ha="right", weight="bold")
    fig.text(0.05, 0.205, "Reality check: every member's Philadelphia total", color=PAPER, fontsize=12.5, weight="bold")

    others = card["others_mean"]
    fig.text(0.05, 0.062, f"1 of {card['n']} ensemble members. The other {card['n'] - 1} average {others:.1f} inches.",
             color="white", fontsize=16, weight="bold")
    fig.text(0.05, 0.034, "The real forecast lives at phillyweatherauthority.com", color=GOLD, fontsize=13.5)
    fig.text(0.05, 0.012, CREDIT, color="#b9aed6", fontsize=8.5)
    fig.savefig(path, facecolor=INK)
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
    card = {"n": n, "phl": phl[best], "member": best, "model_run": f"{init:%HZ %a %b} {init.day} run",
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
