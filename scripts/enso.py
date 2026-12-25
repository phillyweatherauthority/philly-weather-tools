#!/usr/bin/env python3
"""ENSO charts for phillyweatherauthority.com, built from the raw data.

  ssta.png      7-day mean SST anomaly (NOAA OISST v2.1, 1991-2020 base) and the change over 4 weeks
  tao.png       TAO buoys, last 5 days: SST and wind anomalies, and the observed SST and wind
  nino.png      weekly Nino-region indices (CPC), and this event against 1982, 1997 and 2015
  forecast.png  NMME SST anomaly forecast maps and each model's Nino 3.4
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
TAO = "https://data.pmel.noaa.gov/pmel/erddap/tabledap/pmelTaoDyW.csv"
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
    fig = plt.figure(figsize=(13, 11.6), dpi=110, facecolor="#fdfbf4")
    head(fig, "Sea surface temperature anomalies", f"Average of the 7 days ending {dates[0]:%B %-d, %Y}, compared with the 1991-2020 normal for the date (C)")
    ax = fig.add_axes([0.02, 0.42, 0.96, 0.49], projection=pr)
    base(ax, [-179.9 + 200 - 0, 179.9 + 200, -58, 62])
    ax.set_global()
    ax.set_extent([20.1, 379.9, -58, 62], pc)
    im = ax.pcolormesh(lon, lat, wk, cmap=CM, norm=NORM, transform=pc, rasterized=True)
    ax2 = fig.add_axes([0.02, 0.085, 0.96, 0.235], projection=pr)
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
        ax2.text(x, 13.2 if k != "3.4" else -13.2, f"Nino {k}\n{chg[k]:+.1f}", transform=pc, ha="center", va="center", fontsize=10.5, weight="bold", color=INK,
                 bbox=dict(fc="#fdfbf4", ec="none", alpha=0.85, pad=1.5), zorder=6)
    ax2.set_title("Change over the last 4 weeks, tropical Pacific", loc="left", fontsize=12.5, weight="bold", color=INK)
    c1 = fig.colorbar(im, cax=fig.add_axes([0.30, 0.395, 0.40, 0.014]), orientation="horizontal", ticks=LEV)
    c2 = fig.colorbar(im2, cax=fig.add_axes([0.30, 0.055, 0.40, 0.014]), orientation="horizontal", ticks=lv2)
    for c in (c1, c2):
        c.ax.tick_params(labelsize=8.5)
        c.ax.set_xticklabels([f"{t:g}" for t in c.get_ticks()])
    tx = "   ".join(f"Nino {k}: {v:+.1f}" for k, v in vals.items())
    fig.text(0.98, 0.985 - 0.012, tx, ha="right", va="top", fontsize=12, weight="bold", color=INK)
    foot(fig, "Data: NOAA OISST v2.1 via NOAA PSL. Boxes: the Nino regions; 3.4 (solid, center) is the main El Nino gauge.")
    fig.savefig(OUT / "ssta.png")
    plt.close(fig)


# ── TAO buoys ─────────────────────────────────────────────────────────────────
def stations():
    import xml.etree.ElementTree as ET
    out = {}
    for s in ET.fromstring(get("https://www.ndbc.noaa.gov/activestations.xml").content):
        la, lo = float(s.get("lat")), float(s.get("lon")) % 360
        if abs(la) <= 9.5 and 135 <= lo <= 270 and re.search("TAO|tropical", (s.get("pgm") or "") + (s.get("name") or "") + (s.get("owner") or ""), re.I):
            out[s.get("id").upper()] = (la, lo)
    return out


def buoy(i):
    """5-day means from the buoy's real-time file: (sst, u, v, hours of sst, last time)."""
    try:
        L = get(f"https://www.ndbc.noaa.gov/data/realtime2/{i}.txt", timeout=40).text.splitlines()
    except Exception:  # noqa: BLE001
        return None
    h = L[0].lstrip("#").split()
    t, sst, u, v = [], [], [], []
    for ln in L[2:]:
        c = dict(zip(h, ln.split()))
        w = datetime(int(c["YY"]), int(c["MM"]), int(c["DD"]), int(c["hh"]), tzinfo=timezone.utc)
        if now - w > timedelta(days=5):
            break
        t.append(w)
        if c.get("WTMP", "MM") != "MM":
            sst.append(float(c["WTMP"]))
        if c.get("WDIR", "MM") != "MM" and c.get("WSPD", "MM") != "MM":
            r = np.radians(float(c["WDIR"]))
            u.append(-float(c["WSPD"]) * np.sin(r))
            v.append(-float(c["WSPD"]) * np.cos(r))
    if not t:
        return None
    return dict(sst=np.mean(sst) if len(sst) >= 12 else np.nan, u=np.mean(u) if len(u) >= 12 else np.nan,
                v=np.mean(v) if len(v) >= 12 else np.nan, last=max(t))


def wind_climo():
    """Monthly mean winds at each buoy position, 1991-2020, from TAO's own record (built once, then kept)."""
    f = PREV / "wind_climo.json"
    if f.exists():
        c = json.loads(f.read_text())
    else:
        acc = {}
        for y0 in range(1991, 2021, 5):
            q = f"?longitude,latitude,time,WU_422,WV_423,QWS_5401&longitude>=135&longitude<=270&latitude>=-9.5&latitude<=9.5&time>={y0}-01-01&time<{y0 + 5}-01-01"
            r = get(TAO + requests.utils.quote(q, safe="?,&=<>:-."), timeout=600)
            rd = csv.reader(io.StringIO(r.text))
            next(rd), next(rd)
            for lo, la, tm, a, b, qc in rd:
                try:
                    a, b, qc = float(a), float(b), float(qc)
                except ValueError:
                    continue
                if abs(a) > 40 or abs(b) > 40 or qc in (0, 5):
                    continue
                k = (round(float(la)), round(float(lo)), int(tm[5:7]))
                s = acc.setdefault(k, [0, 0.0, 0.0])
                s[0] += 1
                s[1] += a
                s[2] += b
            log(f"wind climo {y0}: {len(acc)} buoy-months")
        c = {f"{k[0]},{k[1]},{k[2]}": [round(s[1] / s[0], 2), round(s[2] / s[0], 2), s[0]] for k, s in acc.items() if s[0] >= 90}
    (OUT / "wind_climo.json").write_text(json.dumps(c))
    d = {}
    for k, v in c.items():
        la, lo, m = map(int, k.split(","))
        d.setdefault((la, lo), {})[m] = v
    return d


def tao():
    import cartopy.crs as ccrs
    from concurrent.futures import ThreadPoolExecutor
    st = stations()
    log(f"tao: {len(st)} buoys listed")
    with ThreadPoolExecutor(6) as ex:
        obs = {i: o for i, o in zip(st, ex.map(buoy, st)) if o}
    if sum(np.isfinite(o["sst"]) for o in obs.values()) < 12:
        raise RuntimeError(f"only {len(obs)} buoys reporting")
    wc = wind_climo()
    dates, lat, lon, f = oisst("anom", [0, 1, 2, 3, 4], 1)
    _, _, _, m = oisst("mean", [0, 1, 2, 3, 4], 1)
    an = np.nanmean(f, axis=0)
    cl = np.nanmean(m, axis=0) - an                       # the 1991-2020 normal, from the same dataset
    mid = now - timedelta(days=2.5)
    rows = []
    for i, o in obs.items():
        la, lo = st[i]
        j, k = int(np.argmin(abs(lat - la))), int(np.argmin(abs(lon - lo)))
        c = cl[j, k]
        o["ssta"] = o["sst"] - c
        near = min(wc, key=lambda z: abs(z[0] - la) + abs(z[1] - lo), default=None)
        o["ua"] = o["va"] = np.nan
        if near and abs(near[0] - la) <= 1 and abs(near[1] - lo) <= 1.5 and mid.month in wc[near]:
            # between this month's and the neighboring month's normal, by date
            q = (mid.day - 15) / 30.0
            nb = (mid.month - 1 + (1 if q > 0 else -1)) % 12 + 1
            a, b = wc[near][mid.month], wc[near].get(nb, wc[near][mid.month])
            q = abs(q)
            o["ua"], o["va"] = o["u"] - ((1 - q) * a[0] + q * b[0]), o["v"] - ((1 - q) * a[1] + q * b[1])
        rows.append((la, lo, o))
        log(f"  {i} {la:5.1f} {lo:5.1f} sst {o['sst']:.2f} anom {o['ssta']:+.2f} u {o['u']:+.1f} ua {o['ua']:+.1f}")
    pc, pr = ccrs.PlateCarree(), ccrs.PlateCarree(central_longitude=200)
    fig = plt.figure(figsize=(13, 9.2), dpi=110, facecolor="#fdfbf4")
    last = max(o["last"] for _, _, o in rows)
    head(fig, "TAO buoys: what the equatorial Pacific is measuring",
         f"5-day averages ending {last:%B %-d, %Y}. Dots are buoys; the shading behind them is satellite data for {dates[0]:%B %-d}")
    ax = fig.add_axes([0.045, 0.545, 0.94, 0.33], projection=pr)
    bx = fig.add_axes([0.045, 0.125, 0.94, 0.33], projection=pr)
    tl = [18, 20, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31]
    tcm = LinearSegmentedColormap.from_list("sst", ["#35568f", "#5f9bbf", "#a9cdb8", "#efe7b5", "#eeb865", "#d9713c", "#a62f33"])
    tn = BoundaryNorm(tl, 256, extend="both")
    for a, shade, cm, nm, key, uk, vk, ref, ttl in (
            (ax, an, CM, NORM, "ssta", "ua", "va", 5, "Anomalies: warmer or cooler than normal, and which way the wind has shifted"),
            (bx, cl + an, tcm, tn, "sst", "u", "v", 8, "Observed: water temperature and wind")):
        base(a, [137, 272, -10.5, 10.5])
        im = a.pcolormesh(lon, lat, shade, cmap=cm, norm=nm, transform=pc, alpha=0.75, rasterized=True)
        a.axhline(0, color="#1e302b", lw=0.6, ls=":", zorder=4)
        r = [z for z in rows if np.isfinite(z[2][key])]
        a.scatter([z[1] for z in r], [z[0] for z in r], c=[z[2][key] for z in r], cmap=cm, norm=nm, s=230, ec="#1e302b", lw=1.1, transform=pc, zorder=6)
        for z in r:
            v = z[2][key]
            rgb = cm(nm(v))[:3]
            a.text(z[1], z[0], f"{v:+.1f}" if key == "ssta" else f"{v:.0f}", transform=pc, ha="center", va="center", fontsize=7.4, weight="bold", zorder=8,
                   color="#1e302b" if 0.3 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2] > 0.5 else "white")
        w = [z for z in rows if np.isfinite(z[2][uk])]
        qv = a.quiver(np.array([z[1] for z in w]), np.array([z[0] for z in w]), np.array([z[2][uk] for z in w]), np.array([z[2][vk] for z in w]),
                      transform=pc, scale=ref * 17, width=0.0024, headwidth=4.2, color="#14322c", zorder=7)
        a.quiverkey(qv, 0.93, 1.06, ref, f"{ref} m/s", labelpos="E", fontproperties=dict(size=9))
        a.set_title(ttl, loc="left", fontsize=12.5, weight="bold", color=INK)
        a.set_xticks(range(140, 271, 20), crs=pc)
        a.set_xticklabels([f"{x}E" if x < 180 else "180" if x == 180 else f"{360 - x}W" for x in range(140, 271, 20)], fontsize=9)
        a.set_yticks([-8, -5, 0, 5, 8], crs=pc)
        a.set_yticklabels(["8S", "5S", "Eq", "5N", "8N"], fontsize=9)
        p = a.get_position()
        cb = fig.colorbar(im, cax=fig.add_axes([0.32, p.y0 - 0.058, 0.38, 0.014]), orientation="horizontal", ticks=LEV if key == "ssta" else tl)
        cb.ax.tick_params(labelsize=8.5)
        cb.ax.set_xticklabels([f"{t:g}" for t in cb.get_ticks()])
        cb.solids.set_alpha(1)
    foot(fig, "Data: NOAA NDBC TAO buoys (real time) and OISST v2.1. Normals: OISST 1991-2020; winds, each buoy's 1991-2020 record (PMEL). Temperatures in C.")
    fig.savefig(OUT / "tao.png")
    plt.close(fig)
    eq = [z[2]["ua"] for z in rows if abs(z[0]) <= 2.5 and 160 <= z[1] <= 221 and np.isfinite(z[2]["ua"])]
    info["tao_end"] = last.strftime("%Y-%m-%d")
    info["tao_buoys"] = len([1 for z in rows if np.isfinite(z[2]["sst"])])
    info["tao_central_wind_anom"] = round(float(np.mean(eq)), 1) if len(eq) >= 3 else None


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
    head(fig, "El Nino's strength, week by week", f"Weekly sea surface temperature anomalies through the week of {t[-1]:%B %-d, %Y} (C, 1991-2020 normal)")
    ax = fig.add_axes([0.05, 0.12, 0.42, 0.68], facecolor="#fdfbf4")
    n = 80
    for k, (nm, c, lw) in enumerate((("Nino 1+2 (South American coast)", "#d98a1f", 1.7), ("Nino 3 (east)", "#a62f33", 1.7), ("Nino 3.4 (central, the main gauge)", INK, 3.2),
                                     ("Nino 4 (west)", "#3f6fb5", 1.7))):
        ax.plot(t[-n:], a[-n:, k], color=c, lw=lw, label=nm)
        ax.text(t[-1] + timedelta(days=7), a[-1, k], f"{a[-1, k]:+.1f}", color=c, fontsize=10.5, weight="bold", va="center")
    ax.axhline(0, color=INK, lw=0.8)
    ax.set_xlim(t[-n], t[-1] + timedelta(days=52))
    ax.legend(fontsize=9.5, frameon=False, loc="upper left")
    import matplotlib.dates as md
    ax.xaxis.set_major_locator(md.MonthLocator(interval=3))
    ax.xaxis.set_major_formatter(md.DateFormatter("%b\n%Y"))
    ax.set_title("The four Nino regions", loc="left", fontsize=12.5, weight="bold", color=INK)
    bx = fig.add_axes([0.545, 0.12, 0.43, 0.68], facecolor="#fdfbf4")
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
    bx.set_title("Nino 3.4 against the biggest events on record (4-week average)", loc="left", fontsize=12.5, weight="bold", color=INK)
    for z in (ax, bx):
        z.grid(color="#d9d8ca", lw=0.8)
        z.tick_params(labelsize=9.5, colors=INK)
        for sp in ("top", "right"):
            z.spines[sp].set_visible(False)
    foot(fig, "Data: NOAA CPC weekly indices. CPC's official El Nino figure is now measured against the rest of the tropics, so it reads lower than these.")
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
    pc, pr = ccrs.PlateCarree(), ccrs.PlateCarree(central_longitude=200)
    fig = plt.figure(figsize=(13, 12.6), dpi=110, facecolor="#fdfbf4")
    head(fig, "Where the ocean is headed: SST forecast", f"North American Multi-Model Ensemble, issued {mon(0):%B %Y}. Anomalies in C from the models' own 1991-2020 normals")
    sets = [(1, 2, 3), (4, 5, 6)]
    if a.shape[0] >= 9:
        sets = [(1, 2, 3), (3, 4, 5), (6, 7, 8)]
    pos = [[0.02, 0.655, 0.47, 0.235], [0.51, 0.655, 0.47, 0.235], [0.02, 0.40, 0.47, 0.235], [0.51, 0.40, 0.47, 0.235]]
    sets = [(k, k + 1, k + 2) for k in range(1, a.shape[0] - 2)][:7:2][:4]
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
    ax.set_title("Nino 3.4 forecast, model by model", loc="left", fontsize=12.5, weight="bold", color=INK)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    foot(fig, "Data: NMME (NOAA CPC); observed: CPC weekly indices. A climate model outlook, not an official forecast.")
    fig.savefig(OUT / "forecast.png")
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
    if (PREV / "wind_climo.json").exists():
        shutil.copy(PREV / "wind_climo.json", OUT)
    bad = []
    for fn, img in ((ssta, "ssta"), (tao, "tao"), (nino, "nino"), (forecast, "forecast"), (synopsis, None)):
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
    if len(bad) >= 4:
        raise SystemExit("most sources failed")


if __name__ == "__main__":
    main()
