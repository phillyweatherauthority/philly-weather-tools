#!/usr/bin/env python3
"""East Asian Mountain Torque (EAMT) chart for phillyweatherauthority.com.

Mountain torque: surface pressure pushing on the east and west slopes of terrain.
Positive EAMT (higher pressure on the east slopes of the Tibetan Plateau and the
Mongolian ranges) adds westerly momentum downstream and tends to EXTEND the
Pacific jet a few days later; negative EAMT tends to let the jet retract.

Region: 20-55N, 60-150E (the Tibetan Plateau, Mongolia and eastern Siberia's ranges).

Outputs (out/eamt/, published to the charts-data branch):
  eamt.png       observed EAMT anomaly (GFS analyses, last 30 days) plus the AIFS
                 ensemble (15 days) and the GEFS ensemble (16 days): medians and
                 25-75 percent shading
  summary.json   the numbers behind the chart

Anomalies are against a 1991-2020 NCEP/NCAR Reanalysis 1 seasonal cycle computed
with the same orography and grid, so the forecast and the climatology are
consistent with each other. Absolute torque values depend on the terrain
resolution used (1 degree here), so our values will not exactly match other
sites' EAMT charts; the swings are the signal. Units: Hadleys (10^18 kg m2/s2).

Run once with --climo to build data/eamt_climo.npz (orography + seasonal cycle).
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
from pattern_drivers import PSL, arr, design, eamt_lines, evaluate_series, fit  # noqa: E402
from wind200_map import ECMWF, GFS, aifs_init, get, log  # noqa: E402

CLIMO = ROOT / "data" / "eamt_climo.npz"
OUT = Path("out/eamt")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/eamt/"
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
RES = 1.0
LATS = np.arange(90, -90 - RES / 2, -RES)       # 181
LONS = np.arange(0, 360, RES)                    # 360
A_E = 6.371e6
HADLEY = 1e18
BOX = (20.0, 55.0, 60.0, 150.0)                  # south, north, west, east
YEARS = list(range(1991, 2021))
AIFS_DAYS = 15
GEFS_DAYS = 16
GEFS_MEMBERS = 30                                # gep01..gep30 plus gec00
OBS_DAYS = 32


def to1deg(vals, lat0, lat1, lon0, ny, nx):
    src = np.linspace(lat0, lat1, ny)
    iy = np.abs(src[:, None] - LATS[None, :]).argmin(axis=0)
    ix = np.round(((LONS - lon0) % 360) / (360.0 / nx)).astype(int) % nx
    return vals[np.ix_(iy, ix)].astype(np.float32)


def decode1(blob):
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        vals = eccodes.codes_get_values(h).reshape(ny, nx)
        return to1deg(vals,
                      eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees"),
                      eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees"),
                      eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees"), ny, nx)
    finally:
        eccodes.codes_release(h)


# ── the torque itself ─────────────────────────────────────────────────────────
def torque(ps, orog):
    """ps, orog: (lat, lon) on the 1-degree grid. Axial mountain torque over BOX, Hadleys.
    T = -a^2 * sum ps * dh/dlambda * cos(lat) dlambda dlat."""
    s, n, w, e = BOX
    jj = np.where((LATS >= s) & (LATS <= n))[0]
    ii = np.where((LONS >= w) & (LONS <= e))[0]
    dlam = np.deg2rad(RES)
    dhdl = (np.roll(orog, -1, axis=1) - np.roll(orog, 1, axis=1)) / (2 * dlam)
    f = ps * dhdl * np.cos(np.deg2rad(LATS))[:, None]
    return float(-A_E ** 2 * np.nansum(f[np.ix_(jj, ii)]) * dlam * dlam / HADLEY)


# ── pieces ────────────────────────────────────────────────────────────────────
def idx_range(idx_text, match):
    """Byte range of the field whose idx line contains `match` (grib idx format)."""
    lines = idx_text.splitlines()
    for k, ln in enumerate(lines):
        if match in ln:
            off = int(ln.split(":")[1])
            end = int(lines[k + 1].split(":")[1]) - 1 if k + 1 < len(lines) else ""
            return f"bytes={off}-{end}"
    return None


def gfs_ps(d, hh):
    base = f"{GFS}/gfs.{d:%Y%m%d}/{hh:02d}/atmos/gfs.t{hh:02d}z.pgrb2.0p25.f000"
    rng = idx_range(get(base + ".idx").text, ":PRES:surface:")
    return decode1(get(base, {"Range": rng}).content)


def build_orog():
    """GFS orography (HGT at the surface) from a recent analysis, meters, 1-degree."""
    for back in range(1, 4):
        d = datetime.now(timezone.utc).date() - timedelta(days=back)
        try:
            base = f"{GFS}/gfs.{d:%Y%m%d}/00/atmos/gfs.t00z.pgrb2.0p25.f000"
            rng = idx_range(get(base + ".idx").text, ":HGT:surface:")
            return decode1(get(base, {"Range": rng}).content)
        except Exception as e:  # noqa: BLE001
            log(f"orog {d}: {str(e)[:80]}")
    raise RuntimeError("no GFS orography")


def build_climo():
    from netCDF4 import Dataset, num2date
    orog = build_orog()
    log(f"Orography: max {np.nanmax(orog):.0f} m")

    def one(y):
        errs = []
        for attempt in range(3):
            try:
                with Dataset(f"{PSL}/ncep.reanalysis.dailyavgs/surface/pres.sfc.{y}.nc") as ds:
                    lat = np.asarray(ds["lat"][:], float)
                    ps = arr(ds["pres"][:])                      # (time, lat, lon) Pa, 2.5 deg
                    if lat[0] < lat[-1]:
                        ps = ps[:, ::-1, :]
                    ts = num2date(ds["time"][:], ds["time"].units)
                vals = []
                for k in range(ps.shape[0]):
                    g = to1deg(ps[k], 90, -90, 0, ps.shape[1], ps.shape[2])
                    vals.append(torque(g, orog))
                doy = np.array([t.timetuple().tm_yday for t in ts], float)
                log(f"  {y}: {len(vals)} days, Jan 1 {vals[0]:+.1f} H")
                return doy, np.array(vals, np.float32)
            except Exception as e:  # noqa: BLE001
                errs.append(str(e)[:120])
                time.sleep(15)
        raise RuntimeError(f"R1 pres.sfc {y}: " + " | ".join(errs))

    log("EAMT climatology from NCEP R1 daily surface pressure, 1991-2020 ...")
    with ThreadPoolExecutor(max_workers=5) as ex:
        parts = list(ex.map(one, YEARS))
    doy = np.concatenate([p[0] for p in parts])
    series = np.concatenate([p[1] for p in parts])
    mean = fit(doy, series)
    resid = series - evaluate_series(mean, doy)
    var = fit(doy, resid.astype(np.float32) ** 2)
    log(f"EAMT std about {np.sqrt(np.mean(resid ** 2)):.1f} H")
    CLIMO.parent.mkdir(exist_ok=True)
    np.savez_compressed(CLIMO, orog=orog, mean=mean, var=var, base="1991-2020 NCEP R1 pres.sfc, GFS orography, 1 deg")
    log(f"Saved {CLIMO}")


def clim_at(c, d):
    return float(evaluate_series(c["mean"], [d.timetuple().tm_yday])[0])


def observed(c, orog):
    today = datetime.now(timezone.utc).date()
    days = [today - timedelta(days=k) for k in range(OBS_DAYS, 0, -1)]

    def one(d):
        vals = []
        for hh in (0, 12):
            try:
                vals.append(torque(gfs_ps(d, hh), orog))
            except Exception as e:  # noqa: BLE001
                log(f"  gfs {d} {hh:02d}Z: {str(e)[:60]}")
        return (d, float(np.mean(vals)) - clim_at(c, d)) if vals else None

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = [r for r in ex.map(one, days) if r]
    return {d: v for d, v in res}


def aifs_eamt(init, c, orog):
    recs = []
    for day in range(1, AIFS_DAYS + 1):
        step = 24 * day
        for kind in ("cf", "pf"):
            base = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{step}h-enfo-{kind}"
            for line in get(base + ".index").text.splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                if r.get("levtype") == "sfc" and r.get("param") == "sp":
                    recs.append((day, int(r.get("number", 0)) if kind == "pf" else 0, base + ".grib2", r))
            time.sleep(0.1)

    def one(item):
        day, n, url, r = item
        try:
            f = decode1(get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content)
            return day, n, torque(f, orog)
        except Exception as e:  # noqa: BLE001
            log(f"  aifs miss d{day} m{n}: {str(e)[:60]}")
            return day, n, None

    with ThreadPoolExecutor(max_workers=10) as ex:
        res = list(ex.map(one, recs))
    got = {}
    for day, n, v in res:
        if v is not None:
            got.setdefault(n, {})[day] = v - clim_at(c, init + timedelta(days=day))
    mem = [[m[d] for d in range(1, AIFS_DAYS + 1)] for m in got.values() if len(m) == AIFS_DAYS]
    log(f"AIFS EAMT: {len(mem)} complete members")
    if len(mem) < 10:
        raise RuntimeError("too few AIFS members")
    return np.array(mem)


def gefs_init():
    today = datetime.now(timezone.utc).date()
    for back in range(3):
        d = today - timedelta(days=back)
        try:
            if ":PRES:surface:" in get(f"{GEFS}/gefs.{d:%Y%m%d}/00/atmos/pgrb2ap5/gec00.t00z.pgrb2a.0p50.f384.idx").text:
                return d, "pgrb2ap5", "pgrb2a"
        except Exception:  # noqa: BLE001
            pass
        try:
            if ":PRES:surface:" in get(f"{GEFS}/gefs.{d:%Y%m%d}/00/atmos/pgrb2bp5/gec00.t00z.pgrb2b.0p50.f384.idx").text:
                return d, "pgrb2bp5", "pgrb2b"
        except Exception:  # noqa: BLE001
            pass
    raise RuntimeError("no complete GEFS run found")


def gefs_eamt(c, orog):
    init, subdir, stem = gefs_init()
    names = ["gec00"] + [f"gep{n:02d}" for n in range(1, GEFS_MEMBERS + 1)]
    recs = [(m, day) for m in names for day in range(1, GEFS_DAYS + 1)]

    def one(item):
        m, day = item
        try:
            base = f"{GEFS}/gefs.{init:%Y%m%d}/00/atmos/{subdir}/{m}.t00z.{stem}.0p50.f{24 * day:03d}"
            rng = idx_range(get(base + ".idx").text, ":PRES:surface:")
            if not rng:
                return m, day, None
            v = torque(decode1(get(base, {"Range": rng}).content), orog)
            return m, day, v - clim_at(c, init + timedelta(days=day))
        except Exception as e:  # noqa: BLE001
            log(f"  gefs miss {m} d{day}: {str(e)[:60]}")
            return m, day, None

    with ThreadPoolExecutor(max_workers=12) as ex:
        res = list(ex.map(one, recs))
    got = {}
    for m, day, v in res:
        if v is not None:
            got.setdefault(m, {})[day] = v
    mem = [[g[d] for d in range(1, GEFS_DAYS + 1)] for g in got.values() if len(g) == GEFS_DAYS]
    log(f"GEFS EAMT: {len(mem)} complete members (run {init})")
    if len(mem) < 15:
        raise RuntimeError("too few GEFS members")
    return init, np.array(mem)


# ── chart ─────────────────────────────────────────────────────────────────────
def plot(obs, aifs, a_init, gefs, g_init, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(11.5, 6.4), dpi=110)
    fig.subplots_adjust(left=0.08, right=0.97, top=0.84, bottom=0.2)
    od, ov = list(obs), list(obs.values())
    for (init, mem, color, label) in ((g_init, gefs, "#0ea5e9", "GEFS"), (a_init, aifs, "#7c3aed", "ECMWF AIFS-ENS")):
        anchor = obs.get(init, ov[-1])
        m = np.concatenate([np.full((mem.shape[0], 1), anchor), mem], axis=1)
        fd = [init + timedelta(days=k) for k in range(m.shape[1])]
        ax.fill_between(fd, np.percentile(m, 25, axis=0), np.percentile(m, 75, axis=0), color=color, alpha=0.18, lw=0)
        ax.plot(fd, np.median(m, axis=0), color=color, lw=2.4, label=f"{label} median ({mem.shape[0]} members)")
    ax.plot(od, ov, color="#111827", lw=2.2, label="Observed (GFS analyses)")
    ax.axhline(0, color="#6b7280", lw=1.0)
    ax.axvline(max(a_init, g_init), color="#9ca3af", lw=0.8, ls=":")
    lo, hi = ax.get_ylim()
    span = max(abs(lo), abs(hi), 18)
    ax.set_ylim(-span, span)
    ax.text(0.012, 0.97, "+EAMT: adds westerly momentum - Pacific jet tends to extend about 1-2 weeks later",
            transform=ax.transAxes, fontsize=9.5, color="#b91c1c", va="top")
    ax.text(0.012, 0.03, "-EAMT: Pacific jet tends to retract (room for ridges near Alaska)",
            transform=ax.transAxes, fontsize=9.5, color="#1d4ed8", va="bottom")
    ax.set_ylabel("EAMT anomaly (Hadleys)", fontsize=11)
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
    ax.tick_params(labelsize=10)
    ax.grid(alpha=0.25)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=3, fontsize=9, frameon=False)
    fig.text(0.5, 0.955, "East Asian Mountain Torque: observed and the next two weeks", ha="center", fontsize=15, weight="bold")
    fig.text(0.5, 0.905, f"Pressure pushing on the slopes of the Tibetan Plateau and Mongolia (20-55N, 60-150E). "
             f"AIFS run {a_init:%b} {a_init.day}, GEFS run {g_init:%b} {g_init.day}, both 00Z.", ha="center", fontsize=10.5, color="#333")
    fig.text(0.08, 0.035, "Philadelphia Weather Authority  |  Observed: NOAA GFS. Forecasts: NOAA GEFS; contains modified ECMWF AIFS-ENS data (CC BY 4.0).",
             fontsize=8.3, color="#555")
    fig.text(0.08, 0.012, "Anomaly vs 1991-2020 (NCEP/NCAR R1). Our own 1-degree index: the swings matter, not the exact level.",
             fontsize=8.3, color="#555")
    fig.savefig(path)
    plt.close(fig)


def patch_digest(pattern_dir, eamt_json):
    """Put this torque run into the already published pattern digest (summary.md and summary.json).
    The pattern job runs before this one, so its digest would otherwise carry yesterday's torque."""
    e = json.loads(Path(eamt_json).read_text())
    js, md = Path(pattern_dir) / "summary.json", Path(pattern_dir) / "summary.md"
    s = json.loads(js.read_text())
    s["eamt"] = e
    lines = md.read_text().rstrip("\n").split("\n")
    a = next((k for k, ln in enumerate(lines) if ln.startswith("## East Asian Mountain Torque")), None)
    if a is None:
        lines += [""] + eamt_lines(e)
    else:
        b = next((k for k in range(a + 1, len(lines)) if lines[k].startswith("## ")), None)
        lines[a:b] = eamt_lines(e) + ([""] if b is not None else [])
    js.write_text(json.dumps(s, indent=1))
    md.write_text("\n".join(lines) + "\n")
    log(f"Pattern digest now carries the {e['aifs_init']} torque run")


def main():
    if "--patch-digest" in sys.argv:
        k = sys.argv.index("--patch-digest")
        patch_digest(sys.argv[k + 1], sys.argv[k + 2])
        return
    if "--climo" in sys.argv:
        build_climo()
        return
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
    c = dict(np.load(CLIMO))
    orog = c["orog"]
    obs = observed(c, orog)
    if len(obs) < 20:
        raise RuntimeError("too few observed days")
    aifs = aifs_eamt(init, c, orog)
    g_init, gefs = gefs_eamt(c, orog)
    plot(obs, aifs, init, gefs, g_init, OUT / "eamt.png")
    od = sorted(obs)
    s = {
        "aifs_init": init.isoformat(), "gefs_init": g_init.isoformat(),
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "box": "20-55N, 60-150E", "units": "Hadley (1e18 kg m2/s2), anomaly vs 1991-2020",
        "observed": {"latest": {"date": od[-1].isoformat(), "value": round(obs[od[-1]], 1)},
                     "max_30d": round(max(obs.values()), 1), "min_30d": round(min(obs.values()), 1),
                     "mean_last7": round(float(np.mean([obs[d] for d in od[-7:]])), 1)},
        "aifs": {"median_by_day": [round(float(v), 1) for v in np.median(aifs, axis=0)],
                 "members": int(aifs.shape[0]),
                 "peak": {"value": round(float(np.median(aifs, axis=0).max()), 1),
                          "date": (init + timedelta(days=int(np.median(aifs, axis=0).argmax()) + 1)).isoformat()}},
        "gefs": {"median_by_day": [round(float(v), 1) for v in np.median(gefs, axis=0)],
                 "members": int(gefs.shape[0]),
                 "peak": {"value": round(float(np.median(gefs, axis=0).max()), 1),
                          "date": (g_init + timedelta(days=int(np.median(gefs, axis=0).argmax()) + 1)).isoformat()}},
        "reading_it": "Positive EAMT events add westerly momentum (AAM rises) and favor an extended Pacific jet 1-2 weeks later; "
                      "negative events favor a retracted jet and ridging near Alaska (negative EPO).",
    }
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s))


if __name__ == "__main__":
    main()
