#!/usr/bin/env python3
"""Quasi-Biennial Oscillation (QBO) chart for phillyweatherauthority.com.

The QBO is the slow (about 28-month) flip of the equatorial stratospheric winds between
westerly and easterly, descending from 10 hPa toward 100 hPa. Easterly QBO at 30-50 hPa
tends to favor a weaker, more disturbed polar vortex (more sudden stratospheric warmings);
westerly QBO tends to favor a stronger vortex.

Outputs (out/qbo/, charts-data branch):
  qbo.png       top: time-height section of the zonal-mean equatorial wind (10S-10N),
                10-100 hPa, last 3 years (GFS analyses); bottom: 30 and 50 hPa for the last
                120 days plus the AIFS ensemble's 15-day 50 hPa forecast
  summary.json  current values, trends, phase, projected 50 hPa sign change
  qbo_cache.npz daily history (so each run only adds the newest day)
"""
import io
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from pattern_drivers import idx_range  # noqa: E402
from wind200_map import ECMWF, GFS, aifs_init, get, log  # noqa: E402

OUT = Path("out/qbo")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/qbo/"
LEVELS = [10, 20, 30, 50, 70, 100]
NDAYS = 3 * 365 + 30
N_PF = 20


def eq_mean(vals, lat0, lat1, ny):
    """Zonal mean, cos-weighted 10S-10N, of a global (ny, nx) field."""
    lats = np.linspace(lat0, lat1, ny)
    jj = np.where(np.abs(lats) <= 10 + 1e-6)[0]
    w = np.cos(np.deg2rad(lats[jj]))
    return float((vals[jj].mean(axis=1) * w).sum() / w.sum())


def decode_eq(blob):
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        v = eccodes.codes_get_values(h).reshape(ny, nx)
        return eq_mean(v, eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees"),
                       eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees"), ny)
    finally:
        eccodes.codes_release(h)


def gfs_day(d):
    """Equatorial zonal-mean u at each level from the 00Z GFS analysis (1 degree)."""
    base = f"{GFS}/gfs.{d:%Y%m%d}/00/atmos/gfs.t00z.pgrb2.1p00.f000"
    try:
        idx = get(base + ".idx", tries=2).text
    except Exception:  # noqa: BLE001
        return d, None
    row = []
    for lev in LEVELS:
        rng = idx_range(idx, f":UGRD:{lev} mb:")
        if not rng:
            return d, None
        try:
            row.append(decode_eq(get(base, {"Range": rng}, tries=2).content))
        except Exception:  # noqa: BLE001
            return d, None
    return d, row


def observed():
    cache = {}
    try:
        z = np.load(io.BytesIO(requests.get(RAW + "qbo_cache.npz", timeout=60).content))
        for k, row in zip(z["dates"], z["u"]):
            cache[date(int(k) // 10000, int(k) // 100 % 100, int(k) % 100)] = [float(x) for x in row]
        log(f"QBO cache: {len(cache)} days, last {max(cache)}")
    except Exception as e:  # noqa: BLE001
        log(f"QBO cache unavailable ({str(e)[:50]}); backfilling")
    today = datetime.now(timezone.utc).date()
    need = [today - timedelta(days=k) for k in range(NDAYS, -1, -1)]
    todo = [d for d in need if d not in cache]
    log(f"QBO: fetching {len(todo)} days")
    with ThreadPoolExecutor(max_workers=16) as ex:
        for d, row in ex.map(gfs_day, todo):
            if row is not None:
                cache[d] = row
    days = [d for d in need if d in cache]
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "qbo_cache.npz", dates=np.array([int(f"{d:%Y%m%d}") for d in days]),
                        u=np.array([cache[d] for d in days], np.float32))
    log(f"QBO: {len(days)} days on file, last {days[-1]}")
    return days, np.array([cache[d] for d in days])


def aifs_u50(init):
    """AIFS ensemble equatorial zonal-mean u at 50 hPa, days 1-15 (members x days)."""
    recs = []
    for day in range(1, 16):
        for kind in ("cf", "pf"):
            base = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{24 * day}h-enfo-{kind}"
            for line in get(base + ".index").text.splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                if r.get("levtype") == "pl" and r.get("param") == "u" and r.get("levelist") == "50":
                    n = int(r.get("number", 0)) if kind == "pf" else 0
                    if n <= N_PF:
                        recs.append((day, n, base + ".grib2", r))
            time.sleep(0.1)

    def one(item):
        day, n, url, r = item
        try:
            return day, n, decode_eq(get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content)
        except Exception:  # noqa: BLE001
            return day, n, None

    with ThreadPoolExecutor(max_workers=10) as ex:
        res = list(ex.map(one, recs))
    got = {}
    for day, n, v in res:
        if v is not None:
            got.setdefault(n, {})[day] = v
    mem = [[m[d] for d in range(1, 16)] for m in got.values() if len(m) == 15]
    log(f"AIFS u50: {len(mem)} members")
    return np.array(mem) if len(mem) >= 10 else None


def analyse(days, u):
    i30, i50 = LEVELS.index(30), LEVELS.index(50)
    last = days[-1]

    def ago(n):
        k = max(0, len(days) - 1 - n)
        return days[k], u[k]

    d30, u30_30 = ago(30)
    s = {"date": last.isoformat()}
    for lev, i in ((30, i30), (50, i50)):
        now = float(u[-1, i])
        m30 = float(np.mean(u[-7:, i]))
        old = float(np.mean(u[-37:-30, i])) if len(u) > 40 else None
        trend = (m30 - old) if old is not None else None             # m/s per 30 days (7-day means)
        signs = np.sign(u[:, i])
        flips = np.where(np.diff(signs) != 0)[0]
        last_flip = days[flips[-1] + 1] if len(flips) else None
        proj = None
        if trend and np.sign(trend) == -np.sign(m30) and abs(trend) > 0.5:
            proj = (last + timedelta(days=int(30 * abs(m30) / abs(trend)))).isoformat()
        s[f"u{lev}"] = {
            "value": round(now, 1), "mean_last7": round(m30, 1),
            "phase": "westerly" if m30 > 0 else "easterly",
            "trend_per_30d": round(trend, 1) if trend is not None else None,
            "last_sign_change": last_flip.isoformat() if last_flip else None,
            "projected_sign_change": proj,
        }
    # where the zero wind line sits now (descending shear zone)
    prof = u[-7:].mean(axis=0)
    zeros = [f"{LEVELS[k]}-{LEVELS[k + 1]} hPa" for k in range(len(LEVELS) - 1) if np.sign(prof[k]) != np.sign(prof[k + 1])]
    s["zero_wind_between"] = zeros
    s["profile_last7"] = {f"{lev} hPa": round(float(v), 1) for lev, v in zip(LEVELS, prof)}
    return s


def plot(days, u, fc, init, s, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(12, 10), dpi=100)
    ax = fig.add_axes([0.08, 0.47, 0.84, 0.41])
    dn = mdates.date2num(days)
    lev = np.arange(-40, 41, 5)
    cf = ax.contourf(dn, LEVELS, u.T, levels=lev, cmap="RdBu_r", extend="both")
    ax.contour(dn, LEVELS, u.T, levels=[0], colors="k", linewidths=1.4)
    ax.set_yscale("log")
    ax.set_ylim(100, 10)
    ax.set_yticks(LEVELS)
    ax.set_yticklabels([f"{v}" for v in LEVELS])
    ax.set_ylabel("Pressure (hPa)", fontsize=11)
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1, 4, 7, 10]))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
    ax.tick_params(labelsize=9.5)
    cb = fig.colorbar(cf, ax=ax, fraction=0.025, pad=0.01)
    cb.set_label("Zonal wind (m/s): red = westerly, blue = easterly", fontsize=9.5)
    ax.set_title("Equatorial stratospheric winds (10S-10N), last 3 years: the QBO regimes descend over time", fontsize=12, loc="left")

    ax2 = fig.add_axes([0.08, 0.08, 0.84, 0.3])
    k = max(0, len(days) - 120)
    for lv, col in ((30, "#dc2626"), (50, "#1d4ed8")):
        ax2.plot(days[k:], u[k:, LEVELS.index(lv)], color=col, lw=2.2, label=f"{lv} hPa observed (GFS)")
    if fc is not None:
        fd = [init + timedelta(days=d) for d in range(0, 16)]
        anchor = u[-1, LEVELS.index(50)]
        m = np.concatenate([np.full((fc.shape[0], 1), anchor), fc], axis=1)
        ax2.fill_between(fd, m.min(axis=0), m.max(axis=0), color="#1d4ed8", alpha=0.15, lw=0)
        ax2.plot(fd, m.mean(axis=0), color="#1d4ed8", lw=2, ls="--", label=f"50 hPa AIFS-ENS mean and range ({fc.shape[0]} members)")
    ax2.axhline(0, color="#111", lw=1)
    ax2.set_ylabel("m/s", fontsize=11)
    ax2.xaxis.set_major_locator(mdates.MonthLocator())
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
    ax2.grid(alpha=0.25)
    ax2.legend(loc="upper left", fontsize=9, framealpha=0.9)
    p30, p50 = s["u30"], s["u50"]
    ax2.set_title(f"30 hPa: {p30['value']:+.1f} m/s ({p30['phase']});  50 hPa: {p50['value']:+.1f} m/s ({p50['phase']}), "
                  f"as of {days[-1]:%b} {days[-1].day}", fontsize=12, loc="left")
    fig.text(0.5, 0.955, "The Quasi-Biennial Oscillation (QBO)", ha="center", fontsize=15, weight="bold")
    fig.text(0.5, 0.925, "Easterly QBO at 30-50 hPa tends to favor a weaker polar vortex and more sudden stratospheric warmings; "
             "westerly favors a stronger vortex.", ha="center", fontsize=10.2, color="#333")
    fig.text(0.08, 0.015, "Philadelphia Weather Authority  |  NOAA GFS analyses (00Z); forecast contains modified ECMWF AIFS-ENS data (CC BY 4.0).",
             fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    days, u = observed()
    if len(days) < 200:
        raise RuntimeError("too little QBO history")
    init, fc = None, None
    try:
        init = aifs_init()
        fc = aifs_u50(init)
    except Exception as e:  # noqa: BLE001
        log(f"AIFS u50 failed: {str(e)[:80]}")
    s = analyse(days, u)
    if fc is not None:
        mean = fc.mean(axis=0)
        s["aifs_u50"] = {"init": init.isoformat(), "members": int(fc.shape[0]), "day15_mean": round(float(mean[-1]), 1),
                         "change_15d": round(float(mean[-1] - u[-1, LEVELS.index(50)]), 1)}
    s["generated_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    s["reading_it"] = ("Easterly QBO (negative wind) at 30-50 hPa tends to favor a weaker, more disturbed polar vortex and "
                       "more sudden stratospheric warmings in winter; westerly favors a stronger vortex. The QBO changes slowly "
                       "(about 28 months per cycle), so the trend and the descent of the zero-wind line matter more than day-to-day values.")
    plot(days, u, fc, init, s, OUT / "qbo.png")
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s))


if __name__ == "__main__":
    main()
