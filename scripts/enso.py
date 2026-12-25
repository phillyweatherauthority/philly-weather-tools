#!/usr/bin/env python3
"""ENSO charts for phillyweatherauthority.com, built from the raw data.

  ssta.png      7-day mean SST anomaly (NOAA OISST v2.1, 1991-2020 base) and the change over 4 weeks
  below.png     TAO buoys, last 5 days: temperature along the equator down to 300 m
  tao.png       TAO buoys, last 5 days: SST and wind anomalies, and the observed SST and wind
  nino.png      weekly Niño-region indices (CPC), and this event against 1982, 1997 and 2015
  forecast.png  NMME SST anomaly forecast maps and each model's Niño 3.4
  philly.png    Philadelphia snowfall in every winter since 1890 against El Niño and La Niña
  diagram.png   how the two phases work
  summary.json  numbers for the page, with CPC's latest synopsis

Each chart is built on its own: if one source is down, that chart keeps its last version.
Usage: enso.py <previous charts-data/enso dir>   ->  out/enso/
"""
import csv
import io
import json
import re
import shutil
import sys
import traceback
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path

import numpy as np
import requests

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import BoundaryNorm, LinearSegmentedColormap  # noqa: E402

OUT = Path("out/enso")
PREV = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("prev")
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (phillyweatherauthority.com ENSO charts)"
PSL = "https://downloads.psl.noaa.gov/Datasets/noaa.oisst.v2.highres/"
CPC = "https://www.cpc.ncep.noaa.gov/"
NMME = "https://ftp.cpc.ncep.noaa.gov/NMME/realtime_anom/ENSMEAN/"
BOX = {"1+2": (270, 280, -10, 0), "3": (210, 270, -5, 5), "3.4": (190, 240, -5, 5), "4": (160, 210, -5, 5)}
INK, QUIET = "#1e302b", "#56645a"
LEV = [-5, -4, -3, -2, -1.5, -1, -0.5, 0.5, 1, 1.5, 2, 3, 4, 5]
CM = LinearSegmentedColormap.from_list("ssta", ["#2b2f77", "#3f6fb5", "#8fc0dc", "#dcebee", "#fbf8ee", "#fbf8ee", "#f7dfa8", "#eda35c",
                                                "#d65a3a", "#9e1f35", "#4d0a2c"])
NORM = BoundaryNorm(LEV, 256, extend="both")
now = datetime.now(timezone.utc)
info = {}


def log(m):
    print(m, flush=True)


def get(u, **k):
    r = S.get(u, timeout=k.pop("timeout", 120), **k)
    r.raise_for_status()
    return r


def base(ax, ext, grid=True):
    import cartopy.crs as ccrs
    import cartopy.feature as cf
    ax.set_extent(ext, ccrs.PlateCarree())
    ax.add_feature(cf.LAND.with_scale("110m"), facecolor="#d9d8c8", zorder=3)
    ax.coastlines("110m", lw=0.5, color="#44564f", zorder=4)


def head(fig, title, sub, y=0.985):
    fig.text(0.02, y, title, fontsize=17, weight="bold", color=INK, va="top")
    fig.text(0.02, y - 0.62 / fig.get_figheight() * 0.62, sub, fontsize=10.5, color=QUIET, va="top")


def foot(fig, txt):
    fig.text(0.02, 0.008, "Philadelphia Weather Authority  |  " + txt, fontsize=8, color=QUIET)


# ── OISST ─────────────────────────────────────────────────────────────────────
def oisst(kind, days, stride=2):
    """Last `days` list of offsets (0 = newest) from the yearly PSL file -> (dates, lat, lon, [field])."""
    import fsspec
    import h5netcdf
    yr = now.year
    for y in (yr, yr - 1):
        url = f"{PSL}sst.day.{kind}.{y}.nc"
        try:
            f = fsspec.open(url, block_size=4 * 2 ** 20).open()
            d = h5netcdf.File(f, "r")
            v = d["anom" if kind == "anom" else "sst"]
            t = d["time"][:]
            n = len(t)
            if n > max(days):
                break
        except FileNotFoundError:
            continue
    t0 = datetime(1800, 1, 1)
    fill = v.attrs.get("missing_value", v.attrs.get("_FillValue", -9.96921e36))
    out, dates = [], []
    for k in days:
        a = v[n - 1 - k, ::stride, ::stride].astype(np.float32)
        a[np.abs(a) > 90] = np.nan
        del fill
        fill = None
        out.append(a)
        dates.append(t0 + timedelta(days=float(t[n - 1 - k])))
    return dates, d["lat"][::stride], d["lon"][::stride], out


def boxmean(a, lat, lon, b):
    m = (lon >= b[0]) & (lon <= b[1])
    j = (lat >= b[2]) & (lat <= b[3])
    w = np.cos(np.radians(lat[j]))[:, None] * np.ones(m.sum())
    x = a[np.ix_(j, m)]
    ok = np.isfinite(x)
    return float((x[ok] * w[ok]).sum() / w[ok].sum())


_ssta = {}


def ssta():
    import cartopy.crs as ccrs
    dates, lat, lon, f = oisst("anom", list(range(7)) + list(range(28, 35)))
    wk, old = np.nanmean(f[:7], axis=0), np.nanmean(f[7:], axis=0)
    _ssta.update(lat=lat, lon=lon, wk=wk, date=dates[0])
    vals = {k: boxmean(wk, lat, lon, b) for k, b in BOX.items()}
    chg = {k: vals[k] - boxmean(old, lat, lon, b) for k, b in BOX.items()}
    info["sst_date"] = dates[0].strftime("%Y-%m-%d")
    info["nino_oisst"] = {k: round(v, 1) for k, v in vals.items()}
    log(f"ssta {dates[0]:%Y-%m-%d} {vals} change {chg}")
    pc, pr = ccrs.PlateCarree(), ccrs.PlateCarree(central_longitude=200)
    fig = plt.figure(figsize=(13, 10.1), dpi=110, facecolor="#fdfbf4")
    head(fig, "Sea surface temperature anomalies", f"Average of the 7 days ending {dates[0]:%B %-d, %Y}, compared with the 1991-2020 normal for the date (C)")
    ax = fig.add_axes([0.02, 0.478, 0.96, 0.415], projection=pr)
    base(ax, [20.1, 379.9, -58, 62])
    ax.set_extent([-179.99, 179.99, -58, 62], pr)
    im = ax.pcolormesh(lon, lat, wk, cmap=CM, norm=NORM, transform=pc, rasterized=True)
    ax2 = fig.add_axes([0.02, 0.088, 0.96, 0.295], projection=pr)
    base(ax2, [120, 290, -20, 20])
    lv2 = [-3, -2, -1.5, -1, -0.5, -0.25, 0.25, 0.5, 1, 1.5, 2, 3]
    im2 = ax2.pcolormesh(lon, lat, wk - old, cmap=CM, norm=BoundaryNorm(lv2, 256, extend="both"), transform=pc, rasterized=True)
    for a, src, sg in ((ax, vals, False), (ax2, chg, True)):
        for k, b in BOX.items():
            c = "#1e302b"
            a.plot([b[0], b[1], b[1], b[0], b[0]], [b[2], b[2], b[3], b[3], b[2]], transform=pc, color=c, lw=1.6 if k == "3.4" else 0.9,
                   ls="-" if k in ("3.4", "1+2") else "--", zorder=5)
    for k, b in BOX.items():
        x = {"1+2": 275, "3": 255, "3.4": 215, "4": 172}[k]
        ax2.text(x, 13.2 if k != "3.4" else -13.2, f"Niño {k}\n{chg[k]:+.1f}", transform=pc, ha="center", va="center", fontsize=10.5, weight="bold", color=INK,
                 bbox=dict(fc="#fdfbf4", ec="none", alpha=0.85, pad=1.5), zorder=6)
    ax2.set_title("Change over the last 4 weeks, tropical Pacific", loc="left", fontsize=12.5, weight="bold", color=INK)
    c1 = fig.colorbar(im, cax=fig.add_axes([0.30, 0.448, 0.40, 0.014]), orientation="horizontal", ticks=LEV)
    c2 = fig.colorbar(im2, cax=fig.add_axes([0.30, 0.062, 0.40, 0.014]), orientation="horizontal", ticks=lv2)
    for c in (c1, c2):
        c.ax.tick_params(labelsize=8.5)
        c.ax.set_xticklabels([f"{t:g}" for t in c.get_ticks()])
    tx = "   ".join(f"Niño {k}: {v:+.1f}" for k, v in vals.items())
    fig.text(0.98, 0.985 - 0.012, tx, ha="right", va="top", fontsize=12, weight="bold", color=INK)
    foot(fig, "Data: NOAA OISST v2.1 via NOAA PSL. Boxes: the Niño regions; 3.4 (solid, center) is the main El Niño gauge.")
    fig.savefig(OUT / "ssta.png")
    plt.close(fig)


# ── TAO buoys ─────────────────────────────────────────────────────────────────
OSMC = "https://osmc.noaa.gov/erddap/tabledap/OSMC_30day.csv?"
PMEL = "https://data.pmel.noaa.gov/pmel/erddap/tabledap/"


def erddap(url, q):
    r = get(url + requests.utils.quote(q, safe="=&,<>:-."), timeout=600)
    rd = csv.DictReader(io.StringIO(r.text))
    next(rd)                                                 # units row
    return list(rd)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return np.nan


def buoys():
    """Last 5 days from the global real-time feed: {id: lat, lon, sst, u, v, prof {depth: T}, last}."""
    rows = erddap(OSMC, 'platform_code,time,latitude,longitude,observation_depth,sst,ztmp,winddir,windspd&time>=now-5days'
                        '&latitude>=-10&latitude<=10&platform_type="TROPICAL MOORED BUOYS"')
    raw = {}
    for x in rows:
        lo = num(x["longitude"]) % 360
        if not 135 <= lo <= 270:
            continue
        b = raw.setdefault(x["platform_code"], dict(la=[], lo=[], sst=[], u=[], v=[], prof={}, last=""))
        b["la"].append(num(x["latitude"]))
        b["lo"].append(lo)
        b["last"] = max(b["last"], x["time"])
        t, z, w, d = num(x["sst"]), num(x["ztmp"]), num(x["windspd"]), np.radians(num(x["winddir"]))
        if 10 < t < 36:
            b["sst"].append(t)
        if 2 < z < 36:
            b["prof"].setdefault(int(round(num(x["observation_depth"]))), []).append(z)
        if w < 40 and np.isfinite(d):
            b["u"].append(-w * np.sin(d))
            b["v"].append(-w * np.cos(d))
    out = {}
    for k, b in raw.items():
        m = lambda a, n=20: float(np.mean(a)) if len(a) >= n else np.nan  # noqa: E731
        # the median of a day's readings at a depth throws out the odd bad transmission
        out[k] = dict(la=float(np.median(b["la"])), lo=float(np.median(b["lo"])), sst=float(np.median(b["sst"])) if len(b["sst"]) >= 20 else np.nan,
                      u=m(b["u"]), v=m(b["v"]), prof={z: float(np.median(a)) for z, a in b["prof"].items() if len(a) >= 5},
                      last=datetime.strptime(b["last"], "%Y-%m-%dT%H:%M:%SZ"))
    return out


def climo():
    """Monthly normals at every TAO position, 1991-2020, from the buoys' own quality-controlled record
    (PMEL): winds, and temperature by depth near the equator. Built once, then kept."""
    f = PREV / "tao_climo.json"
    if f.exists():
        c = json.loads(f.read_text())
    else:
        c = {"wind": {}, "temp": {}}
        acc = {}
        for y in range(1991, 2021, 3):
            span = f"&time>={y}-01-01&time<{min(y + 3, 2021)}-01-01&longitude>=135&longitude<=275"
            for kind, ds, v, lat in (("wind", "pmelTaoDyW", ("WU_422", "WV_423"), "&latitude>=-9.5&latitude<=9.5"),
                                     ("temp", "pmelTaoDyT", ("T_20",), "&latitude>=-2.5&latitude<=2.5&depth<=500")):
                dep = ",depth" if kind == "temp" else ""
                rows = erddap(f"{PMEL}{ds}.csv?", f"latitude,longitude{dep},time,{','.join(v)}{span}{lat}")
                for x in rows:
                    a = [num(x[q]) for q in v]
                    if not all(-40 < q < 40 for q in a):
                        continue
                    k = (kind, round(num(x["latitude"])), round(num(x["longitude"]) % 360), int(round(num(x["depth"]))) if dep else 0, int(x["time"][5:7]))
                    s_ = acc.setdefault(k, [0] + [0.0] * len(a))
                    s_[0] += 1
                    for n, q in enumerate(a):
                        s_[n + 1] += q
                log(f"climo {y} {kind}: {len(rows)} rows")
        for (kind, la, lo, z, m), s_ in acc.items():
            if s_[0] >= 90:
                c[kind].setdefault(f"{la},{lo},{z}", {})[str(m)] = [round(q / s_[0], 3) for q in s_[1:]]
    (OUT / "tao_climo.json").write_text(json.dumps(c, separators=(",", ":")))
    return {k: {tuple(map(int, a.split(","))): {int(m): x for m, x in b.items()} for a, b in d.items()} for k, d in c.items()}


def normal(tab, la, lo, z, day):
    """Normal for a date at the nearest record position (within 1 degree lat, 2 lon), or None."""
    k = min((q for q in tab if q[2] == z), key=lambda q: abs(q[0] - la) + abs(q[1] - lo), default=None)
    if k is None or abs(k[0] - la) > 1 or abs(k[1] - lo) > 2.2:
        return None
    f = (day.day - 15) / 30.0
    nb = (day.month - 1 + (1 if f > 0 else -1)) % 12 + 1
    m = tab[k]
    if day.month not in m:
        return None
    a, b = np.array(m[day.month]), np.array(m.get(nb, m[day.month]))
    return (1 - abs(f)) * a + abs(f) * b


_obs = {}


def tao_obs():
    if not _obs:
        o = buoys()
        if sum(np.isfinite(b["sst"]) for b in o.values()) < 12:
            raise RuntimeError(f"only {len(o)} buoys reporting")
        _obs.update(o=o, c=climo())
    return _obs["o"], _obs["c"]


def tao():
    import cartopy.crs as ccrs
    obs, cli = tao_obs()
    dates, lat, lon, f = oisst("anom", [0, 1, 2, 3, 4], 1)
    _, _, _, m = oisst("mean", [0, 1, 2, 3, 4], 1)
    an = np.nanmean(f, axis=0)
    cl = np.nanmean(m, axis=0) - an                       # the 1991-2020 normal, from the same dataset
    mid = now - timedelta(days=2.5)
    rows = []
    for i, o in obs.items():
        la, lo = o["la"], o["lo"]
        o["ssta"] = o["sst"] - cl[int(np.argmin(abs(lat - la))), int(np.argmin(abs(lon - lo)))]
        w = normal(cli["wind"], la, lo, 0, mid)
        o["ua"], o["va"] = (o["u"] - w[0], o["v"] - w[1]) if w is not None else (np.nan, np.nan)
        rows.append((la, lo, o))
        log(f"  {i} {la:5.1f} {lo:5.1f} sst {o['sst']:.2f} anom {o['ssta']:+.2f} u {o['u']:+.1f} ua {o['ua']:+.1f} depths {len(o['prof'])}")
    pc, pr = ccrs.PlateCarree(), ccrs.PlateCarree(central_longitude=200)
    fig = plt.figure(figsize=(13, 10.6), dpi=110, facecolor="#fdfbf4")
    last = max(o["last"] for _, _, o in rows)
    head(fig, "TAO buoys: what the equatorial Pacific is measuring",
         f"5-day averages ending {last:%B %-d, %Y}. Dots are buoys; the shading behind them is satellite data for {dates[0]:%B %-d}")
    ax = fig.add_axes([0.045, 0.548, 0.94, 0.335], projection=pr)
    bx = fig.add_axes([0.045, 0.105, 0.94, 0.335], projection=pr)
    tl = [18, 20, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31]
    tcm = LinearSegmentedColormap.from_list("sst", ["#35568f", "#5f9bbf", "#a9cdb8", "#efe7b5", "#eeb865", "#d9713c", "#a62f33"])
    tn = BoundaryNorm(tl, 256, extend="both")
    for a, shade, cm, nm, key, uk, vk, ref, ttl in (
            (ax, an, CM, NORM, "ssta", "ua", "va", 5, "Anomalies: warmer or cooler than normal, and which way the wind has shifted"),
            (bx, cl + an, tcm, tn, "sst", "u", "v", 8, "Observed: water temperature and wind")):
        base(a, [157, 276, -10.8, 10.8])
        a.set_aspect("auto")
        im = a.pcolormesh(lon, lat, shade, cmap=cm, norm=nm, transform=pc, alpha=0.75, rasterized=True)
        a.axhline(0, color="#1e302b", lw=0.6, ls=":", zorder=4)
        # the extra 1N and 1S moorings at 140W sit on top of their neighbors
        r = [z for z in rows if np.isfinite(z[2][key]) and not 0.7 < abs(z[0]) < 1.4]
        a.scatter([z[1] for z in r], [z[0] for z in r], c=[z[2][key] for z in r], cmap=cm, norm=nm, s=400, ec="#1e302b", lw=1.2, transform=pc, zorder=7)
        for z in r:
            v = z[2][key]
            rgb = cm(nm(v))[:3]
            a.text(z[1], z[0], f"{v:+.1f}" if key == "ssta" else f"{v:.0f}", transform=pc, ha="center", va="center", fontsize=8.6, weight="bold", zorder=8,
                   color="#1e302b" if 0.3 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2] > 0.5 else "white")
        n0 = [z for z in rows if np.isfinite(z[2][uk]) and not np.isfinite(z[2][key])]       # wind only
        a.scatter([z[1] for z in n0], [z[0] for z in n0], s=60, c="#fdfbf4", ec="#1e302b", lw=1.2, transform=pc, zorder=7)
        w = [z for z in rows if np.isfinite(z[2][uk]) and not 0.7 < abs(z[0]) < 1.4]
        qv = a.quiver(np.array([z[1] for z in w]), np.array([z[0] for z in w]), np.array([z[2][uk] for z in w]), np.array([z[2][vk] for z in w]),
                      transform=pc, scale=ref * 13, width=0.0027, headwidth=4.2, color="#14322c", zorder=6)
        a.quiverkey(qv, 0.90, 1.045, ref, f"{ref} m/s ({ref * 2.237:.0f} mph)", labelpos="E", fontproperties=dict(size=9))
        a.set_title(ttl, loc="left", fontsize=12.5, weight="bold", color=INK)
        a.set_xticks(range(160, 271, 10), crs=pc)
        a.set_xticklabels([f"{x}E" if x < 180 else "180" if x == 180 else f"{360 - x}W" for x in range(160, 271, 10)], fontsize=9)
        a.set_yticks([-8, -5, 0, 5, 8], crs=pc)
        a.set_yticklabels(["8S", "5S", "Eq", "5N", "8N"], fontsize=9)
        p = a.get_position()
        cb = fig.colorbar(im, cax=fig.add_axes([0.32, p.y0 - 0.045, 0.38, 0.014]), orientation="horizontal", ticks=LEV if key == "ssta" else tl)
        cb.ax.tick_params(labelsize=8.5)
        cb.ax.set_xticklabels([f"{t:g}" for t in cb.get_ticks()])
        cb.solids.set_alpha(1)
    foot(fig, "Data: TAO buoys in real time (NOAA OSMC) and OISST v2.1. Normals: OISST 1991-2020; winds, each buoy's 1991-2020 record (PMEL). Temperatures in C.")
    fig.savefig(OUT / "tao.png")
    plt.close(fig)
    eq = [z[2]["ua"] for z in rows if abs(z[0]) <= 2.5 and 160 <= z[1] <= 221 and np.isfinite(z[2]["ua"])]
    info["tao_end"] = last.strftime("%Y-%m-%d")
    info["tao_buoys"] = len([1 for z in rows if np.isfinite(z[2]["sst"])])
    info["tao_central_wind_anom"] = round(float(np.mean(eq)), 1) if len(eq) >= 3 else None


def below():
    """Depth section along the equator (buoys within about 2 degrees averaged)."""
    obs, cli = tao_obs()
    mid = now - timedelta(days=2.5)
    zg = np.arange(0, 301, 5.0)
    cols = {}
    for o in obs.values():
        if abs(o["la"]) > 2.6 or len(o["prof"]) < 6:
            continue
        p = dict(o["prof"])
        if np.isfinite(o["sst"]):
            p[1] = o["sst"]
        z = np.array(sorted(p))
        t = np.array([p[q] for q in z])
        q = [(d, v - n[0]) for d, v in zip(z, t) for n in [normal(cli["temp"], o["la"], o["lo"], int(d), mid)] if n is not None]
        if len(q) < 5 or max(z) < 200:
            continue
        za, ta = np.array(q).T
        key = round(o["lo"] / 5) * 5
        cols.setdefault(key, []).append((np.interp(zg, z, t), np.interp(zg, za, ta), z, o["lo"]))
    log("below: " + ", ".join(f"{k}: {len(v)} buoys" for k, v in sorted(cols.items())))
    if len(cols) < 5:
        raise RuntimeError(f"only {len(cols)} positions with depth data")
    x = np.array([np.mean([b[3] for b in cols[k]]) for k in sorted(cols)])
    T = np.array([np.mean([b[0] for b in cols[k]], axis=0) for k in sorted(cols)]).T
    A = np.array([np.mean([b[1] for b in cols[k]], axis=0) for k in sorted(cols)]).T
    xg = np.linspace(x[0], x[-1], 200)
    TG, AG = (np.array([np.interp(xg, x, r) for r in m]) for m in (T, A))
    last = max(o["last"] for o in obs.values())
    fig = plt.figure(figsize=(13, 9.6), dpi=110, facecolor="#fdfbf4")
    head(fig, "Below the surface: El Niño's fuel tank", f"Temperature along the equator, from the surface to 300 m (1,000 ft). TAO buoys, 5 days ending {last:%B %-d, %Y}")
    lv = [-12, -9, -7, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 7, 9, 12]
    for y0, F, l, cm, nm, ttl in ((0.555, AG, lv, CM, BoundaryNorm(lv, 256, extend="both"), "Anomaly: warmer (red) or cooler (blue) than normal"),
                                  (0.115, TG, np.arange(8, 32, 1), LinearSegmentedColormap.from_list("sub", ["#2b2f77", "#3f6fb5", "#7fb5cf", "#b9d6bd", "#f0e3a8", "#eda35c", "#c94a36", "#7d1730"]), None, "Observed temperature. The heavy line is 20 C, the bottom of the warm layer")):
        ax = fig.add_axes([0.06, y0, 0.86, 0.325])
        im = ax.contourf(xg, zg, F, levels=l, cmap=cm, norm=nm, extend="both")
        if nm is not None:
            c = ax.contour(xg, zg, F, levels=[v for v in l if abs(v) >= 1], colors=INK, linewidths=0.6)
            ax.clabel(c, fmt="%g", fontsize=9)
        else:
            c = ax.contour(xg, zg, F, levels=[12, 16, 24, 28], colors=INK, linewidths=0.6)
            ax.clabel(c, fmt="%g", fontsize=9)
            c = ax.contour(xg, zg, F, levels=[20], colors=INK, linewidths=3)
            ax.clabel(c, fmt="%g", fontsize=11)
        for k in cols:
            for b in cols[k][:1]:
                ax.plot([np.mean([q[3] for q in cols[k]])] * len(b[2]), b[2], ".", color=INK, ms=3)
        ax.set_ylim(300, 0)
        ax.set_xlim(x[0], x[-1])
        ax.set_ylabel("Depth (m)", color=INK)
        tk = [v for v in range(160, 271, 10) if x[0] - 1 <= v <= x[-1] + 1]
        ax.set_xticks(tk, [f"{v}E" if v < 180 else "180" if v == 180 else f"{360 - v}W" for v in tk])
        ax.set_title(ttl, loc="left", fontsize=12.5, weight="bold", color=INK)
        ax.axvspan(190, 240, 0, 0.018, color=INK, alpha=0.8, lw=0)
        ax.text(215, 292, "Niño 3.4 region", ha="center", va="bottom", fontsize=9, color=INK, weight="bold")
        cb = fig.colorbar(im, cax=fig.add_axes([0.935, y0, 0.012, 0.325]), ticks=l if nm is not None else range(8, 32, 4))
        cb.ax.tick_params(labelsize=8.5)
    foot(fig, "Data: TAO buoys in real time (NOAA OSMC), averaged within 2 degrees of the equator; normals from the same buoys, 1991-2020 (NOAA PMEL). Dots: sensors.")
    fig.savefig(OUT / "below.png")
    plt.close(fig)
    q = np.unravel_index(int(np.argmax(AG)), AG.shape)
    info["below"] = {"max_anom": round(float(AG.max()), 1), "depth_m": int(zg[q[0]]), "lon": round(float(xg[q[1]]), 0)}


# ── weekly indices and past events ────────────────────────────────────────────
def weekly():
    t, a = [], []
    for ln in get(CPC + "data/indices/wksst9120.for").text.splitlines():
        m = re.match(r"\s*(\d\d[A-Z]{3}\d{4})(.*)", ln)
        if m:
            n = [float(x) for x in re.findall(r"-?\d+\.\d", m.group(2))]
            if len(n) == 8:
                t.append(datetime.strptime(m.group(1).title(), "%d%b%Y"))
                a.append([n[1], n[3], n[5], n[7]])
    return t, np.array(a)


def nino():
    t, a = weekly()
    info["weekly"] = {"week": t[-1].strftime("%Y-%m-%d"), **{k: a[-1][n] for n, k in enumerate(("1+2", "3", "3.4", "4"))}}
    fig = plt.figure(figsize=(13, 6.6), dpi=110, facecolor="#fdfbf4")
    head(fig, "El Niño's strength, week by week", f"Weekly sea surface temperature anomalies through the week of {t[-1]:%B %-d, %Y} (C, 1991-2020 normal)")
    ax = fig.add_axes([0.05, 0.12, 0.42, 0.70], facecolor="#fdfbf4")
    n = 80
    for k, (nm, c, lw) in enumerate((("Niño 1+2 (South American coast)", "#d98a1f", 1.7), ("Niño 3 (east)", "#a62f33", 1.7), ("Niño 3.4 (central, the main gauge)", INK, 3.2),
                                     ("Niño 4 (west)", "#3f6fb5", 1.7))):
        ax.plot(t[-n:], a[-n:, k], color=c, lw=lw, label=nm)
        ax.text(t[-1] + timedelta(days=7), a[-1, k], f"{a[-1, k]:+.1f}", color=c, fontsize=10.5, weight="bold", va="center")
    ax.axhline(0, color=INK, lw=0.8)
    ax.set_xlim(t[-n], t[-1] + timedelta(days=52))
    ax.legend(fontsize=9.5, frameon=False, loc="upper left")
    import matplotlib.dates as md
    ax.xaxis.set_major_locator(md.MonthLocator(interval=3))
    ax.xaxis.set_major_formatter(md.DateFormatter("%b\n%Y"))
    ax.set_title("The four Niño regions", loc="left", fontsize=12.5, weight="bold", color=INK)
    bx = fig.add_axes([0.545, 0.12, 0.43, 0.70], facecolor="#fdfbf4")
    s = np.convolve(a[:, 2], np.ones(4) / 4, "valid")
    ts = t[3:]
    y0 = t[-1].year if t[-1].month >= 3 else t[-1].year - 1
    for y, c, lw in ((1982, "#3f6fb5", 1.8), (1997, "#d98a1f", 1.8), (2015, "#4f9b6c", 1.8), (y0, "#a62f33", 3.4)):
        p = [((d - datetime(y, 1, 1)).days / 30.44, v) for d, v in zip(ts, s) if datetime(y, 1, 1) <= d < datetime(y + 1, 9, 1)]
        if len(p) < 5:
            continue
        x, v = np.array(p).T
        q = int(np.argmax(v))
        bx.plot(x, v, color=c, lw=lw, label=f"{y}-{(y + 1) % 100:02d}" + (f": {v[-1]:+.1f} now, high of {v[q]:+.1f}" if y == y0 else f": peak {v[q]:+.1f}"))
        bx.plot(x[q] if y != y0 else x[-1], v[q] if y != y0 else v[-1], "o", color=c, ms=6)
        if y == y0:
            info["nino34_4wk"], info["nino34_4wk_high"] = round(float(v[-1]), 1), round(float(v[q]), 1)
        else:
            info.setdefault("past_peaks", {})[str(y)] = round(float(v[q]), 1)
    bx.axhline(0, color=INK, lw=0.8)
    bx.set_xticks([0, 3, 6, 9, 12, 15, 18], ["Jan", "Apr", "Jul", "Oct", "Jan\n(next year)", "Apr", "Jul"])
    bx.set_xlim(0, 20)
    bx.legend(fontsize=9.8, frameon=False, loc="lower center" if s[-1] > 1 else "upper right")
    bx.set_title("Niño 3.4 against past super El Niños (4-week average)", loc="left", fontsize=12.5, weight="bold", color=INK)
    for z in (ax, bx):
        z.grid(color="#d9d8ca", lw=0.8)
        z.tick_params(labelsize=9.5, colors=INK)
        for sp in ("top", "right"):
            z.spines[sp].set_visible(False)
    foot(fig, "Data: NOAA CPC weekly indices. CPC's official El Niño figure is now measured against the rest of the tropics, so it reads lower than these.")
    fig.savefig(OUT / "nino.png")
    plt.close(fig)


# ── NMME forecast ─────────────────────────────────────────────────────────────
def forecast():
    import cartopy.crs as ccrs
    import netCDF4
    run = sorted(re.findall(r'href="(\d{10})/"', get(NMME).text))[-1]
    files = re.findall(r'href="([^"]+\.tmpsfc\.\d{6}\.ENSMEAN\.anom\.nc)"', get(NMME + run + "/").text)
    fld = {}
    for f in files:
        d = netCDF4.Dataset("m", memory=get(NMME + run + "/" + f).content)
        vn = max((v for v in d.variables if d[v].ndim >= 3), key=lambda v: d[v].size)
        a = np.ma.filled(np.ma.squeeze(d[vn][:]).astype(np.float32), np.nan)
        a[np.abs(a) > 50] = np.nan
        la = next(d[v][:] for v in d.variables if v.lower() in ("lat", "latitude", "y"))
        lo = next(d[v][:] for v in d.variables if v.lower() in ("lon", "longitude", "x"))
        fld[f.split(".tmpsfc")[0]] = (a, np.asarray(la, float), np.asarray(lo, float))
        log(f"nmme {f} {vn} {a.shape} dims {d[vn].dimensions}")
    y, m = int(run[:4]), int(run[4:6])
    mon = lambda k: datetime(y + (m - 1 + k) // 12, (m - 1 + k) % 12 + 1, 1)  # noqa: E731   lead 0 = the month it was issued
    a, la, lo = fld["NMME"]
    a = a[:min(v[0].shape[0] for v in fld.values())]          # the average is padded with zeros past the models' range
    fld["NMME"] = (a, la, lo)
    pc, pr = ccrs.PlateCarree(), ccrs.PlateCarree(central_longitude=200)
    fig = plt.figure(figsize=(13, 12), dpi=110, facecolor="#fdfbf4")
    head(fig, "Where the ocean is headed: SST forecast", f"North American Multi-Model Ensemble, issued {mon(0):%B %Y}. Anomalies in C from the models' own 1991-2020 normals")
    pos = [[0.02, 0.655, 0.47, 0.235], [0.51, 0.655, 0.47, 0.235], [0.02, 0.40, 0.47, 0.235], [0.51, 0.40, 0.47, 0.235]]
    top = a.shape[0] - 3
    sets = [(k, k + 1, k + 2) for k in sorted({1, max(1, round(1 + (top - 1) / 3)), max(1, round(1 + 2 * (top - 1) / 3)), top})]
    for p, s in zip(pos, sets):
        ax = fig.add_axes(p, projection=pr)
        base(ax, [100, 290, -40, 60])
        im = ax.pcolormesh(lo, la, np.nanmean(a[list(s)], axis=0), cmap=CM, norm=NORM, transform=pc, rasterized=True)
        b = BOX["3.4"]
        ax.plot([b[0], b[1], b[1], b[0], b[0]], [b[2], b[2], b[3], b[3], b[2]], transform=pc, color=INK, lw=1.4, zorder=5)
        ax.set_title(f"{mon(s[0]):%b} to {mon(s[2]):%b %Y}", loc="left", fontsize=12, weight="bold", color=INK)
    cb = fig.colorbar(im, cax=fig.add_axes([0.30, 0.375, 0.40, 0.012]), orientation="horizontal", ticks=LEV)
    cb.ax.tick_params(labelsize=8.5)
    cb.ax.set_xticklabels([f"{t:g}" for t in LEV])
    ax = fig.add_axes([0.05, 0.055, 0.93, 0.25], facecolor="#fdfbf4")
    t, w = weekly()
    obs = {}
    for d, v in zip(t, w[:, 2]):
        obs.setdefault((d.year, d.month), []).append(v)
    ok = sorted(obs)[-9:]
    ax.plot([datetime(*k, 15) for k in ok], [np.mean(obs[k]) for k in ok], color=INK, lw=3, marker="o", ms=4, label="Observed (monthly)")
    cols = ["#3f6fb5", "#d98a1f", "#4f9b6c", "#7a5cc0", "#8a5a2b", "#1f8a9a", "#c65aa3"]
    for n, k in enumerate(sorted(x for x in fld if x != "NMME")):
        f, a1, o1 = fld[k]
        ax.plot([mon(q) + timedelta(days=14) for q in range(f.shape[0])], [boxmean(z, a1, o1, BOX["3.4"]) for z in f], color=cols[n % 7], lw=1.5, label=k.replace("_", " "))
    q = [boxmean(z, la, lo, BOX["3.4"]) for z in a]
    ax.plot([mon(x) + timedelta(days=14) for x in range(len(q))], q, color="#a62f33", lw=3.4, label="All-model average")
    info["nmme"] = {"issued": f"{y}-{m:02d}", "nino34": [round(x, 1) for x in q], "months": [mon(x).strftime("%Y-%m") for x in range(len(q))]}
    ax.axhline(0, color=INK, lw=0.8)
    ax.axhspan(-0.5, 0.5, color="#d9d8ca", alpha=0.35, lw=0)
    ax.text(0.995, 0.5, "neutral", transform=ax.get_yaxis_transform(), ha="right", va="bottom", fontsize=9, color=QUIET)
    import matplotlib.dates as md
    ax.xaxis.set_major_locator(md.MonthLocator(interval=2))
    ax.xaxis.set_major_formatter(md.DateFormatter("%b %Y"))
    ax.grid(color="#d9d8ca", lw=0.8)
    ax.legend(fontsize=9, frameon=False, ncol=2, loc="lower left")
    ax.set_title("Niño 3.4 forecast, model by model", loc="left", fontsize=12.5, weight="bold", color=INK)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    foot(fig, "Data: NMME (NOAA CPC); observed: CPC weekly indices. A climate model outlook, not an official forecast.")
    fig.savefig(OUT / "forecast.png")
    plt.close(fig)


# ── Philadelphia winters, 1890 on ─────────────────────────────────────────────
def oni():
    out = {}
    for ln in get(CPC + "data/indices/oni.ascii.txt").text.splitlines()[1:]:
        a = ln.split()
        out[(a[0], int(a[1]))] = float(a[3])
    return out


def winters():
    """[(first year, snow in, Dec-Feb mean F, Nino 3.4 Dec-Feb anomaly C)] for Philadelphia since 1890.

    The index is CPC's ONI from 1950. Before that it is the same measure worked out from the long
    HadISST record: Dec-Feb Nino 3.4 against a centered 30-year normal (matches the ONI at r = 0.995)."""
    r = S.post("https://data.rcc-acis.org/StnData", timeout=120, json={
        "sid": "PHLthr", "sdate": "1890-07", "edate": now.strftime("%Y-%m"), "elems": [
            {"name": n, "interval": "mly", "duration": "mly", "reduce": {"reduce": q, "add": "mcnt"}} for n, q in (("snow", "sum"), ("avgt", "mean"))]})
    r.raise_for_status()
    f = lambda x: 0.0 if x == "T" else np.nan if x in ("M", "S") else float(x)  # noqa: E731
    mon = {m: (f(a[0]), f(b[0]), int(a[1])) for m, a, b in r.json()["data"]}
    N = {}
    for ln in get("https://psl.noaa.gov/data/timeseries/month/data/nino34.long.data").text.splitlines():
        a = ln.split()
        if len(a) == 13:
            N[int(a[0])] = [float(x) for x in a[1:]]
    djf = {y: np.mean([N[y - 1][11], N[y][0], N[y][1]]) for y in N if y - 1 in N and min(N[y - 1][11], N[y][0], N[y][1]) > 0}
    o = oni()

    def index(y):
        if ("DJF", y) in o:
            return o[("DJF", y)]
        c = (y - 1) // 5 * 5 + 3
        lo, hi = max(min(djf), min(c - 15, max(djf) - 29)), min(max(djf), max(c + 14, min(djf) + 29))
        return float(djf[y] - np.mean([v for z, v in djf.items() if lo <= z <= hi]))
    out = []
    for y in range(1890, now.year + 1):
        ks = [f"{y}-{m:02d}" for m in range(7, 13)] + [f"{y + 1}-{m:02d}" for m in range(1, 7)]
        if any(k not in mon for k in ks) or f"{y + 1}-06" >= now.strftime("%Y-%m"):
            continue
        sn = [mon[k][0] for k in ks]
        if np.isnan(sn[4:10]).any() or sum(mon[k][2] for k in ks[4:10]) > 10:
            continue
        out.append((y, float(np.nansum(sn)), float(np.mean([mon[k][1] for k in ks[5:8]])), index(y + 1)))
    return out, o


GROUPS = (("Strong or super\nEl Niño", lambda o: o >= 1.45, "#a62f33"), ("El Niño", lambda o: 0.45 <= o < 1.45, "#dd8a4f"),
          ("Neutral", lambda o: -0.45 < o < 0.45, "#8f978f"), ("La Niña", lambda o: o <= -0.45, "#3f6fb5"))


def philly():
    W, o = winters()
    W = [(y, s_, t, round(i, 1)) for y, s_, t, i in W]              # the index is quoted to a tenth, as CPC does
    sn, tp, ix = (np.array([w[k] for w in W]) for k in (1, 2, 3))
    fig = plt.figure(figsize=(13, 11.4), dpi=110, facecolor="#fdfbf4")
    head(fig, "What El Niño and La Niña do to Philadelphia's snow", f"Every winter from {W[0][0]}-{(W[0][0] + 1) % 100:02d} to {W[-1][0]}-{(W[-1][0] + 1) % 100:02d}. Each dot is one winter's total snowfall")
    ax = fig.add_axes([0.06, 0.40, 0.92, 0.47], facecolor="#fdfbf4")
    ax.axvspan(-0.45, 0.45, color="#d9d8ca", alpha=0.35, lw=0)
    col = [next(c for _, q, c in GROUPS if q(i)) for i in ix]
    ax.scatter(ix, sn, c=col, s=62, ec="#fdfbf4", lw=0.8, alpha=0.92, zorder=4)
    ax.axhline(sn.mean(), color=INK, lw=1.2, ls="--", zorder=3)
    ax.text(-2.17, sn.mean() + 0.8, f"Average of all winters: {sn.mean():.0f} in", fontsize=9.5, color=INK, va="bottom")
    lab = {2009: "right", 2013: "right", 1995: "left", 1898: "left", 1977: "right", 1960: "right", 2002: "right", 1957: "right", 1982: "right", 2015: "right", 1997: "right", 1972: "right", 2023: "right", 1916: "right"}
    for y, s_, t, i in W:
        if y in lab:
            d = 0.035 if lab[y] == "right" else -0.035
            ax.text(i + d, s_, f"{y}-{(y + 1) % 100:02d}: {s_:.1f}", ha="left" if d > 0 else "right", va="center", fontsize=9.3, weight="bold", color=INK, zorder=5)
    k, v = list(o.items())[-1]
    if k[0] in ("ASO", "SON", "OND", "NDJ", "DJF", "JFM") and k[1] >= now.year - 1:
        ax.axvline(v, color="#a62f33", lw=2, ls=(0, (2, 2)), zorder=2)
        ax.text(v - 0.03, 66, f"This winter so far: {v:+.1f}\n({ {'ASO': 'Aug-Oct', 'SON': 'Sep-Nov', 'OND': 'Oct-Dec', 'NDJ': 'Nov-Jan', 'DJF': 'Dec-Feb', 'JFM': 'Jan-Mar'}[k[0]]} average)", ha="right", va="top", fontsize=10, weight="bold", color="#a62f33")
        info["oni_latest"] = {"season": f"{k[0]} {k[1]}", "value": v}
    ax.set_xlim(-2.2, max(3.05, v + 0.3))
    ax.set_ylim(-2, 82)
    ax.set_ylabel("Season snowfall (inches)", color=INK)
    ax.set_xlabel("Cooler Pacific (La Niña)          Niño 3.4 sea temperature that winter, C from normal          Warmer Pacific (El Niño)", color=INK, fontsize=10.5)
    ax.grid(color="#d9d8ca", lw=0.7)
    st = {}
    for n, q, c in GROUPS:
        m = np.array([q(i) for i in ix])
        st[n.replace("\n", " ")] = dict(n=int(m.sum()), avg=round(float(sn[m].mean()), 1), median=round(float(np.median(sn[m])), 1), lo=round(float(sn[m].min()), 1),
                                        hi=round(float(sn[m].max()), 1), under10=int(round(100 * (sn[m] < 10).mean())), over30=int(round(100 * (sn[m] >= 30).mean())), temp=round(float(tp[m].mean()), 1))
    info["philly"] = {"first": W[0][0], "last": W[-1][0], "winters": len(W), "avg": round(float(sn.mean()), 1), "temp": round(float(tp.mean()), 1), "groups": st}
    for x0, key, ttl, fm in ((0.06, "avg", "Average snowfall (in)", "{:.1f}"), (0.30, "under10", "Winters under 10 inches", "{:.0f}%"),
                             (0.54, "over30", "Winters of 30 inches or more", "{:.0f}%"), (0.78, "temp", "Winter temperature (F)", "{:.1f}")):
        bx = fig.add_axes([x0, 0.115, 0.20, 0.165], facecolor="#fdfbf4")
        val = [g[key] for g in st.values()]
        lo = 30 if key == "temp" else 0
        bx.bar(range(4), [a - lo for a in val], bottom=lo, color=[g[2] for g in GROUPS], width=0.72)
        for n, a in enumerate(val):
            bx.text(n, a + (max(val) - lo) * 0.03, fm.format(a), ha="center", va="bottom", fontsize=10.5, weight="bold", color=INK)
        bx.set_ylim(lo, lo + (max(val) - lo) * 1.2)
        bx.set_yticks([])
        bx.set_xticks(range(4), ["Strong\nEl Niño", "El Niño", "Neutral", "La Niña"], fontsize=9)
        bx.set_title(ttl, loc="left", fontsize=11.5, weight="bold", color=INK)
        for sp in ("top", "right", "left"):
            bx.spines[sp].set_visible(False)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.text(0.06, 0.052, "Winters in each group: " + ", ".join(f"{k} {g['n']}" for k, g in st.items()) + ". With only a handful of strong El Niños, one blizzard can change the picture.", fontsize=9.5, color=INK)
    fig.text(0.02, 0.026, "Snow and temperature: NWS official Philadelphia record (ACIS). Niño 3.4, Dec-Feb: NOAA CPC index from 1950; before that, the same measure from the HadISST ocean record.", fontsize=8, color=QUIET)
    foot(fig, "Strong: 1.5 C or more above normal. El Niño and La Niña: 0.5 C or more from normal.")
    fig.savefig(OUT / "philly.png")
    plt.close(fig)
    (OUT / "philly_winters.json").write_text(json.dumps([dict(winter=f"{y}-{(y + 1) % 100:02d}", snow_in=round(s_, 1), temp_f=round(t, 1), nino34=i) for y, s_, t, i in W]))


def diagram():
    """How it works: the Pacific along the equator in the three phases."""
    fig = plt.figure(figsize=(13, 12.9), dpi=110, facecolor="#fdfbf4")
    head(fig, "How El Niño and La Niña work", "A slice of the Pacific Ocean along the equator, looking north, from Indonesia (left) to South America (right)")
    x = np.linspace(0, 10, 400)
    zg = np.linspace(0, -3, 200)
    cm = LinearSegmentedColormap.from_list("o", ["#27466f", "#3f7fae", "#8fc3cf", "#f2dc9a", "#e58a4a", "#b63a35"])
    for k, (ttl, txt, wst, est, slope, cx, wind) in enumerate((
            ("Neutral: the trade winds hold the warm water in the west", "Steady trade winds pile up warm water near Indonesia, where it feeds thunderstorms.\nCold water rises along South America to replace it.", 1.75, 0.45, 0, 1.9, 1.0),
            ("El Niño: the trade winds weaken, and the warm water spreads east", "The warm water slides back toward South America, and the thunderstorms follow it.\nThat shift reroutes the jet stream over North America.", 1.15, 1.15, 0, 5.6, 0.45),
            ("La Niña: the trade winds strengthen, and cold water takes over the east", "Stronger winds push even more warm water west and pull up more cold water.\nStorms crowd around Indonesia.", 2.1, 0.18, 0, 1.85, 1.4))):
        ax = fig.add_axes([0.03, 0.675 - k * 0.302, 0.94, 0.225])
        ax.set_xlim(0, 10)
        ax.set_ylim(-3, 3.1)
        ax.axis("off")
        ax.set_title(ttl, loc="left", fontsize=13.5, weight="bold", color=INK)
        ax.axhspan(0, 3.1, color="#e6eeec", lw=0)
        X, Z = np.meshgrid(x, zg)
        th = wst + (est - wst) * (0.5 - 0.5 * np.cos(np.pi * np.clip((X - 0.6) / 8.8, 0, 1)))
        surf = {0: 1 - 0.42 * np.clip((X - 5.2) / 4, 0, 1), 1: np.ones_like(X), 2: 1 - 0.72 * np.clip((X - 3.2) / 5, 0, 1)}[k]
        F = surf / (1 + np.exp((-Z - th) * 4.2))
        ax.imshow(F, extent=[0, 10, -3, 0], origin="upper", aspect="auto", cmap=cm, vmin=0, vmax=1.02, zorder=1)
        ax.plot(x, -(wst + (est - wst) * (0.5 - 0.5 * np.cos(np.pi * np.clip((x - 0.6) / 8.8, 0, 1)))), color="#fdfbf4", lw=2, ls="--", zorder=2)
        ax.fill([0, 0.55, 0.7, 0.45, 0], [-3, -3, 0.0, 0.28, 0.35], color="#8d7350", zorder=3)
        ax.fill([10, 9.25, 9.45, 9.7, 10], [-3, -3, 0.0, 0.7, 1.0], color="#8d7350", zorder=3)
        ax.text(0.06, 0.52, "Indonesia", fontsize=10.5, weight="bold", color=INK, zorder=6)
        ax.text(9.95, 1.15, "South America", fontsize=10.5, weight="bold", color=INK, ha="right", zorder=6)
        for q in (3.6, 5.5, 7.4) if k != 1 else (3.2, 7.6, 8.5):
            n = 1.25 * wind
            if k == 1 and q == 3.2:                            # westerlies in the west, weak trades in the east
                ax.annotate("", (q + 0.75, 0.42), (q - 0.35, 0.42), arrowprops=dict(arrowstyle="-|>,head_width=0.4,head_length=0.7", lw=3.6, color="#a62f33"), zorder=5)
            else:
                ax.annotate("", (q - n / 2, 0.42), (q + n / 2, 0.42), arrowprops=dict(arrowstyle="-|>,head_width=0.4,head_length=0.7", lw=2.2 + 2.0 * wind, color="#2d5c46"), zorder=5)
        ax.text({0: 5.5, 1: 8.05, 2: 5.5}[k], 0.72, {0: "Trade winds", 1: "Weaker trade winds", 2: "Stronger trade winds"}[k], ha="center", fontsize=10.5, color="#2d5c46", weight="bold", zorder=6)
        if k == 1:
            ax.text(3.2, 0.72, "Westerly bursts", ha="center", fontsize=10.5, color="#a62f33", weight="bold", zorder=6)
        rs = np.random.RandomState(3)
        for dx, dy, w in ((0, 1.75, 0.62), (-0.45, 1.55, 0.45), (0.5, 1.55, 0.48), (-0.2, 2.15, 0.5), (0.25, 2.3, 0.45), (0, 2.6, 0.62), (-0.55, 2.68, 0.42), (0.6, 2.68, 0.44)):
            from matplotlib.patches import Ellipse
            ax.add_patch(Ellipse((cx + dx, dy), w * 1.55, w * 1.35, fc="#fdfdfb", ec="#b8c4c2", lw=0.8, zorder=4 + 0.01 * dy))
        for _ in range(46):
            a, b = cx - 0.75 + 1.5 * rs.rand(), 0.15 + 1.1 * rs.rand()
            ax.plot([a, a - 0.03], [b, b - 0.16], color="#3f6fb5", lw=1.3, zorder=3.9)
        if k != 1:
            ax.annotate("", (9.05, -0.35), (9.05, -1.75), arrowprops=dict(arrowstyle="-|>,head_width=0.45,head_length=0.8", lw=3 if k == 0 else 5, color="#fdfbf4"), zorder=5)
            ax.text(8.85, -1.3, "Cold water rises", ha="right", color="#fdfbf4", fontsize=10.5, weight="bold", zorder=5)
        else:
            ax.annotate("", (6.6, -0.5), (4.4, -0.5), arrowprops=dict(arrowstyle="-|>,head_width=0.45,head_length=0.8", lw=4, color="#fdfbf4"), zorder=5)
            ax.text(5.5, -0.88, "Warm water spreads east", ha="center", color="#fdfbf4", fontsize=10.5, weight="bold", zorder=5)
        ax.text({0: 1.0, 1: 1.0, 2: 0.95}[k], -0.55 if k != 1 else -0.5, "Warm pool" if k != 1 else "Warm", color="#fdfbf4", fontsize=11.5, weight="bold", zorder=5)
        fig.text(0.03, 0.666 - k * 0.302, txt, fontsize=11, color=INK, va="top", linespacing=1.35)
    foot(fig, "Schematic, not to scale. Red is warm water, blue is cold; the dashed line is the boundary between them (the thermocline).")
    fig.savefig(OUT / "diagram.png")
    plt.close(fig)


def synopsis():
    x = get(CPC + "products/analysis_monitoring/enso_advisory/ensodisc.shtml").text
    x = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", x))).replace("\xa0", " ")
    x = re.sub(r" +", " ", x)
    d = re.search(r"NCEP/NWS (\d{1,2} \w+ \d{4})", x)
    st = re.search(r"Alert System Status: ?(.+?) ?Synopsis", x)
    sy = re.search(r"Synopsis: ?(.+?\.) (?=[A-Z][a-z]+(?: \w+)?,? )", x)
    nx = re.search(r"scheduled for (\d{1,2} \w+ \d{4})", x)
    if not (d and sy):
        raise RuntimeError("synopsis not found")
    info["cpc"] = {"issued": d.group(1), "status": st.group(1).strip() if st else "", "synopsis": sy.group(1).strip(), "next": nx.group(1) if nx else ""}
    log(str(info["cpc"]))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    old = json.loads((PREV / "summary.json").read_text()) if (PREV / "summary.json").exists() else {}
    if (PREV / "tao_climo.json").exists():
        shutil.copy(PREV / "tao_climo.json", OUT)
    bad = []
    for fn, img in ((ssta, "ssta"), (tao, "tao"), (below, "below"), (nino, "nino"), (forecast, "forecast"), (philly, "philly"), (diagram, "diagram"), (synopsis, None)):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            plt.close("all")
            traceback.print_exc()
            bad.append(fn.__name__)
            if img and (PREV / f"{img}.png").exists():
                shutil.copy(PREV / f"{img}.png", OUT)
            log(f"{fn.__name__} FAILED: {str(e)[:150]}")
    old.update(info)
    old["updated_utc"] = now.strftime("%Y-%m-%dT%H:%MZ")
    old["kept_previous"] = bad
    (OUT / "summary.json").write_text(json.dumps(old, indent=1))
    log(json.dumps(old, indent=1))
    if len(bad) >= 6:
        raise SystemExit("most sources failed")


if __name__ == "__main__":
    main()
