#!/usr/bin/env python3
"""Philadelphia 15-day ensemble chart for phillyweatherauthority.com.

Every member of the ECMWF AIFS ensemble (control + 20) and the NOAA GEFS (control + 30)
at the grid point nearest Philadelphia:
  top     afternoon (18Z, about 1 p.m.) and morning (12Z, about 7 a.m.) temperatures,
          each member as a thin line, medians bold, with the NOAA 1991-2020 normal
          high and low for comparison
  bottom  chance of 1 inch or more of snow on each day (share of members), per model,
          plus each model's median 15-day snow total

Outputs out/plume/plume.png and summary.json (charts-data branch).
Temperatures at 1 p.m. and 7 a.m. run a few degrees under the true daily high and above
the true low; the chart labels them that way. Snow uses a 10:1 snow-to-liquid ratio.
"""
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
from wind200_map import ECMWF, aifs_init, get, log  # noqa: E402

OUT = Path("out/plume")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/plume/"
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
PHL = (39.95, -75.17)
DAYS = 15
N_PF = 20

# Monthly normal high/low (F) for Philadelphia International Airport, as published by
# NWS Mount Holly (weather.gov/phi/clinormalsKPHL), used as mid-month values and
# interpolated to each date.
NORM_HI = [41.3, 44.3, 52.8, 64.7, 74.4, 83.2, 87.8, 85.8, 78.9, 67.2, 55.9, 46.0]
NORM_LO = [26.0, 27.5, 34.3, 44.3, 54.2, 63.9, 69.6, 67.9, 60.9, 49.2, 38.8, 31.2]


def normal(d, table):
    """Linear interpolation between mid-month normals."""
    mid = date(d.year, d.month, 15)
    if d >= mid:
        nm = date(d.year + (d.month == 12), d.month % 12 + 1, 15)
        a, b = table[d.month - 1], table[nm.month - 1]
        f = (d - mid).days / (nm - mid).days
    else:
        pm = date(d.year - (d.month == 1), (d.month - 2) % 12 + 1, 15)
        a, b = table[pm.month - 1], table[d.month - 1]
        f = (d - pm).days / (mid - pm).days
    return a + (b - a) * f


def point(blob):
    """Value at the grid point nearest Philadelphia from one GRIB message."""
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        lat0 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
        lat1 = eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees")
        lon0 = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees")
        v = eccodes.codes_get_values(h).reshape(ny, nx)
    finally:
        eccodes.codes_release(h)
    lats = np.linspace(lat0, lat1, ny)
    j = int(np.argmin(np.abs(lats - PHL[0])))
    i = int(round(((PHL[1] % 360) - lon0) % 360 / (360.0 / nx))) % nx
    return float(v[j, i])


def k_to_f(k):
    return (k - 273.15) * 1.8 + 32


# ── AIFS ──────────────────────────────────────────────────────────────────────
def aifs(init):
    recs = []
    for day in range(0, DAYS + 1):
        for hh, want in ((12, {"2t"}), (18, {"2t"}), (24, {"sf"})):
            step = 24 * day + hh
            if step > 360 or (hh == 24 and day >= DAYS):
                continue
            for kind in ("cf", "pf"):
                base = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{step}h-enfo-{kind}"
                try:
                    lines = get(base + ".index").text.splitlines()
                except Exception:  # noqa: BLE001
                    continue
                for line in lines:
                    if not line.startswith("{"):
                        continue
                    r = json.loads(line)
                    if r.get("levtype") == "sfc" and r.get("param") in want:
                        n = int(r.get("number", 0)) if kind == "pf" else 0
                        if n <= N_PF:
                            recs.append((step, n, r["param"], base + ".grib2", r))
                time.sleep(0.05)

    def one(item):
        step, n, p, url, r = item
        try:
            return step, n, p, point(get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content)
        except Exception:  # noqa: BLE001
            return step, n, p, None

    with ThreadPoolExecutor(max_workers=12) as ex:
        res = list(ex.map(one, recs))
    got = {}
    for step, n, p, v in res:
        if v is not None:
            got.setdefault(n, {})[(p, step)] = v
    return got


def aifs_series(init, got):
    """Per local day d=0..14 (America/New_York, init date + d): 7 a.m. temp, 1 p.m. temp, snow (in)."""
    hi, lo, sn = [], [], []
    for n, g in got.items():
        h = [g.get(("2t", 24 * d + 18)) for d in range(DAYS)]
        l_ = [g.get(("2t", 24 * d + 12)) for d in range(DAYS)]
        acc = [g.get(("sf", 24 * d + 24)) for d in range(DAYS)]
        if None in h or None in l_ or None in acc:
            continue
        acc = np.array([0.0] + acc)
        daily = np.diff(acc)
        hi.append([k_to_f(x) for x in h])
        lo.append([k_to_f(x) for x in l_])
        sn.append(daily)
    if len(hi) < 10:
        raise RuntimeError(f"too few complete AIFS members ({len(hi)})")
    sn = np.array(sn)
    # AIFS snowfall water equivalent: metres or kg/m2 (mm); convert to inches of snow at 10:1
    scale = 1000.0 if np.nanmax(sn) < 1 else 1.0
    sn = np.clip(sn * scale / 25.4 * 10, 0, None)
    return np.array(hi), np.array(lo), sn


# ── GEFS ──────────────────────────────────────────────────────────────────────
def gefs_init():
    today = datetime.now(timezone.utc).date()
    for back in range(3):
        d = today - timedelta(days=back)
        try:
            if ":TMP:2 m above ground:" in get(f"{GEFS}/gefs.{d:%Y%m%d}/00/atmos/pgrb2ap5/gec00.t00z.pgrb2a.0p50.f360.idx", tries=2).text:
                return d
        except Exception:  # noqa: BLE001
            pass
    raise RuntimeError("no complete GEFS run")


def gefs(init):
    names = ["gec00"] + [f"gep{n:02d}" for n in range(1, 31)]
    steps = list(range(6, 24 * DAYS + 1, 6))

    def one(item):
        m, step = item
        base = f"{GEFS}/gefs.{init:%Y%m%d}/00/atmos/pgrb2ap5/{m}.t00z.pgrb2a.0p50.f{step:03d}"
        out = {}
        try:
            idx = get(base + ".idx", tries=3).text
            want = {"apcp": ":APCP:surface:", "csnow": ":CSNOW:surface:"}
            if step % 24 in (12, 18):
                want["t2"] = ":TMP:2 m above ground:"
            for k, pat in want.items():
                rng = idx_range(idx, pat)
                if rng:
                    out[k] = point(get(base, {"Range": rng}, tries=3).content)
        except Exception:  # noqa: BLE001
            return m, step, None
        return m, step, out

    with ThreadPoolExecutor(max_workers=16) as ex:
        res = list(ex.map(one, [(m, s) for m in names for s in steps]))
    got = {}
    for m, step, out in res:
        if out:
            got.setdefault(m, {})[step] = out
    hi, lo, sn = [], [], []
    for m, g in got.items():
        try:
            h = [k_to_f(g[24 * d + 18]["t2"]) for d in range(DAYS)]
            l_ = [k_to_f(g[24 * d + 12]["t2"]) for d in range(DAYS)]
            daily = []
            for d in range(DAYS):
                tot = 0.0
                for s in (24 * d + 6, 24 * d + 12, 24 * d + 18, 24 * d + 24):
                    v = g[s]
                    if v.get("csnow", 0) >= 0.5:
                        tot += v.get("apcp", 0.0)
                daily.append(tot / 25.4 * 10)
        except KeyError:
            continue
        hi.append(h)
        lo.append(l_)
        sn.append(daily)
    log(f"GEFS: {len(hi)} complete members (run {init})")
    if len(hi) < 15:
        raise RuntimeError("too few complete GEFS members")
    return np.array(hi), np.array(lo), np.array(sn)


# ── chart ─────────────────────────────────────────────────────────────────────
def plot(models, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(12, 9.6), dpi=100)
    ax = fig.add_axes([0.07, 0.4, 0.9, 0.43])
    ax2 = fig.add_axes([0.07, 0.09, 0.9, 0.22])
    style = {"AIFS": ("#7c3aed", "#c4b5fd"), "GEFS": ("#0ea5e9", "#bae6fd")}
    any_days = None
    for name, m in models.items():
        days = m["days"]
        any_days = days
        dark, light = style[name]
        for row in m["hi"]:
            ax.plot(days, row, color=light, lw=0.6, alpha=0.7)
        for row in m["lo"]:
            ax.plot(days, row, color=light, lw=0.6, alpha=0.7)
        ax.plot(days, np.median(m["hi"], axis=0), color=dark, lw=2.6, label=f"{name} median, 1 p.m. ({len(m['hi'])} members)")
        ax.plot(days, np.median(m["lo"], axis=0), color=dark, lw=2.0, ls="--", label=f"{name} median, 7 a.m.")
    nd = [d for d in any_days]
    ax.plot(nd, [normal(d, NORM_HI) for d in nd], color="#111", lw=1.4, ls=(0, (6, 3)), label="Normal high")
    ax.plot(nd, [normal(d, NORM_LO) for d in nd], color="#6b7280", lw=1.4, ls=(0, (6, 3)), label="Normal low")
    ax.axhline(32, color="#2563eb", lw=0.8, alpha=0.6)
    ax.text(nd[0], 32.4, "32°F", color="#2563eb", fontsize=9)
    ax.set_ylabel("°F", fontsize=11)
    ax.xaxis.set_major_locator(mdates.DayLocator(interval=2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%a\n%b %-d"))
    ax.tick_params(labelsize=9)
    ax.grid(alpha=0.25)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.01), ncol=3, fontsize=8.8, frameon=False)

    w = 0.38
    for k, (name, m) in enumerate(models.items()):
        dn = mdates.date2num(m["days"]) + (k - 0.5) * w
        chance = (m["sn"] >= 1.0).mean(axis=0) * 100
        tot = np.median(m["sn"].sum(axis=1))
        p90 = np.percentile(m["sn"].sum(axis=1), 90)
        ax2.bar(dn, chance, width=w, color=style[name][0], alpha=0.85,
                label=f"{name}: median 15-day snow {tot:.1f}\", 1 in 10 members {p90:.1f}\"+")
    ax2.set_ylim(0, 100)
    ax2.set_ylabel("% of members", fontsize=10)
    ax2.set_xlim(ax.get_xlim())
    ax2.xaxis.set_major_locator(mdates.DayLocator(interval=2))
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%a\n%b %-d"))
    ax2.tick_params(labelsize=9)
    ax2.grid(alpha=0.25, axis="y")
    ax2.legend(loc="upper left", fontsize=9, framealpha=0.9)
    ax2.set_title("Chance of 1 inch or more of snow, by day", fontsize=12, loc="left")
    a, g = models.get("AIFS"), models.get("GEFS")
    runs = ", ".join(f"{n} {m['init']:%b} {m['init'].day} 00Z" for n, m in models.items())
    fig.text(0.5, 0.955, "Philadelphia: the next 15 days, every ensemble member", ha="center", fontsize=15, weight="bold")
    fig.text(0.5, 0.925, f"Runs: {runs}. Temperatures at 1 p.m. and 7 a.m. (close to the daily high and low).",
             ha="center", fontsize=10.5, color="#333")
    fig.text(0.07, 0.022, "Philadelphia Weather Authority  |  NOAA GEFS; contains modified ECMWF AIFS-ENS data (CC BY 4.0). Normals: NWS Mount Holly, PHL.",
             fontsize=8.3, color="#555")
    fig.text(0.07, 0.005, "Snow at a 10:1 ratio. Raw model output at the nearest grid point, not the NWS forecast.", fontsize=8.3, color="#555")
    fig.savefig(path)
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    init = aifs_init()
    if not os.environ.get("FORCE"):
        try:
            prev = requests.get(RAW + "summary.json", timeout=20).json()
            if prev.get("aifs_init") == init.isoformat():
                log("Already published for this AIFS run.")
                (OUT.parent / "SKIP").write_text("1")
                return
        except Exception:  # noqa: BLE001
            pass
    models = {}
    try:
        hi, lo, sn = aifs_series(init, aifs(init))
        models["AIFS"] = {"init": init, "days": [init + timedelta(days=d) for d in range(DAYS)], "hi": hi, "lo": lo, "sn": sn}
        log(f"AIFS: {len(hi)} members")
    except Exception as e:  # noqa: BLE001
        log(f"AIFS failed: {e}")
    try:
        g_init = gefs_init()
        hi, lo, sn = gefs(g_init)
        models["GEFS"] = {"init": g_init, "days": [g_init + timedelta(days=d) for d in range(DAYS)], "hi": hi, "lo": lo, "sn": sn}
    except Exception as e:  # noqa: BLE001
        log(f"GEFS failed: {e}")
    if not models:
        raise RuntimeError("no model data")
    plot(models, OUT / "plume.png")
    s = {"aifs_init": init.isoformat(), "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
         "note": "Grid point nearest Philadelphia. 1 p.m. and 7 a.m. temperatures (close to the daily high and low). "
                 "Snow at 10:1. Raw model output, not the NWS forecast.", "models": {}}
    for name, m in models.items():
        days = m["days"]
        s["models"][name] = {
            "init": m["init"].isoformat(), "members": int(len(m["hi"])),
            "days": [d.isoformat() for d in days],
            "pm_temp_median": [round(float(x)) for x in np.median(m["hi"], axis=0)],
            "am_temp_median": [round(float(x)) for x in np.median(m["lo"], axis=0)],
            "normal_high": [round(normal(d, NORM_HI)) for d in days],
            "normal_low": [round(normal(d, NORM_LO)) for d in days],
            "pct_members_1in_snow": [round(float(x) * 100) for x in (m["sn"] >= 1.0).mean(axis=0)],
            "snow_15d_median_in": round(float(np.median(m["sn"].sum(axis=1))), 1),
            "snow_15d_p90_in": round(float(np.percentile(m["sn"].sum(axis=1), 90)), 1),
            "members_any_1in_day": int((m["sn"] >= 1.0).any(axis=1).sum()),
        }
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s)[:1500])


if __name__ == "__main__":
    main()
