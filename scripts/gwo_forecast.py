#!/usr/bin/env python3
"""
gwo_forecast.py - Global Wind Oscillation (GWO) phase-space forecast chart.

x = global relative AAM tendency, y = global relative AAM anomaly, both
standardized with NOAA PSL's GWO scales (AAM 1.2e25 kg m2 s-1, tendency
1.8e19 kg m2 s-2; https://psl.noaa.gov/map/clim/gwo.htm). Both are smoothed with a
5-day running mean ("pentad") before plotting.

  observed   data/aam_lat_latest.txt (ERA5 + bias-corrected GFS gap fill), kept as a
             growing history on the charts-data branch so the trail reaches 90 days
  AIFS-ENS   ECMWF AI ensemble, control + 20 members, 00Z, 15 days (open data,
             CC BY 4.0, from data.ecmwf.int)
  GEFS       NOAA ensemble mean (geavg), 00Z, 15 days, for comparison

Daily means use the 06Z and 18Z valid times. Each forecast is shifted by one
constant so its first day starts from the observed track; that also removes
the fixed sampling bias of using two times of day. Output: out/gwo/.
"""
import io
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aam_core as core  # noqa: E402

ECMWF = "https://data.ecmwf.int/forecasts"
AIFS_LEVELS = ["50", "100", "150", "200", "250", "300", "400", "500", "600", "700", "850", "925", "1000"]
N_PF = 20                     # perturbed members used (of 50)
DAYS = 15
STEPS = [h for d in range(DAYS) for h in (24 * d + 6, 24 * d + 18)]
SIG_M, SIG_T = 1.2e25, 1.8e19
OUT = Path("out/gwo")
HIST_URL = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/gwo/obs_history.csv"


def log(m):
    print(m, flush=True)


def get(url, headers=None, timeout=60, tries=5):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=headers or {}, timeout=timeout)
            if r.status_code in (200, 206):
                return r
            last = f"HTTP {r.status_code}"
            if r.status_code == 404:
                break
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(4 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


CLIMO_MEAN, CLIMO_STD, LATS = core.load_climo()
DPHI = np.abs(np.gradient(np.deg2rad(LATS)))


def global_anom(aam_row, d):
    """AAM per latitude (aam_core units) -> global anomaly in kg m2 s-1."""
    return float(((aam_row - CLIMO_MEAN[core.doy_index(d)]) * DPHI).sum() / core.OMEGA)


# ── observed ─────────────────────────────────────────────────────────────────
def observed():
    obs, _ = core.read_obs()
    series = {d: float((row * CLIMO_STD[core.doy_index(d)] * DPHI).sum() / core.OMEGA) for d, row in obs.items()}
    try:
        for line in get(HIST_URL, tries=2).text.splitlines()[1:]:
            ds, v = line.split(",")
            d = date.fromisoformat(ds)
            series.setdefault(d, float(v) * SIG_M)
    except Exception as e:  # noqa: BLE001
        log(f"No earlier history ({e}); starting from the current file.")
    return dict(sorted(series.items()))


# ── AIFS-ENS ─────────────────────────────────────────────────────────────────
def aifs_init():
    today = datetime.now(timezone.utc).date()
    for back in range(3):
        d = today - timedelta(days=back)
        url = f"{ECMWF}/{d:%Y%m%d}/00z/aifs-ens/0p25/enfo/{d:%Y%m%d}000000-{STEPS[-1]}h-enfo-pf.index"
        try:
            if requests.head(url, timeout=20).status_code == 200:
                return d
        except Exception:  # noqa: BLE001
            pass
    raise SystemExit("No complete AIFS-ENS 00Z run found.")


def zonal_u_from_grib(blob):
    """GRIB2 bytes of one u record -> (lats, zonal-mean u)."""
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        vals = eccodes.codes_get_values(h).reshape(ny, nx)
        la0, la1 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees"), eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees")
        return np.linspace(la0, la1, ny), vals.mean(axis=1)
    finally:
        eccodes.codes_release(h)


def aifs_member_step(init, step, kind, number, recs):
    """One member at one step -> AAM per latitude on LATS."""
    url = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{step}h-enfo-{kind}.grib2"
    levs, zon, glats = [], [], None
    for r in recs:
        blob = get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content
        glats, z = zonal_u_from_grib(blob)
        levs.append(float(r["levelist"]))
        zon.append(z)
    u = np.array(zon)[:, :, None]
    return core.aam_column(glats, np.array(levs), u, LATS, mode="interp15")


def aifs_forecast(init):
    """{member: {date: global anomaly kg m2 s-1}} for control (0) and pf 1..N_PF."""
    idx = {}
    for step in STEPS:
        for kind in ("cf", "pf"):
            url = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{step}h-enfo-{kind}.index"
            rows = [json.loads(l) for l in get(url).text.splitlines() if l.startswith("{")]
            for r in rows:
                if r.get("param") == "u" and r.get("levtype") == "pl" and r.get("levelist") in AIFS_LEVELS:
                    n = int(r.get("number", 0)) if kind == "pf" else 0
                    if n <= N_PF:
                        idx.setdefault((step, kind, n), []).append(r)
        time.sleep(0.2)
    jobs = [(s, k, n, recs) for (s, k, n), recs in idx.items()]
    log(f"AIFS-ENS {init} 00Z: {len(jobs)} member-steps, {sum(len(j[3]) for j in jobs)} wind records")
    res = {}
    t0 = time.time()

    def one(j):
        s, k, n, recs = j
        try:
            return (s, n), aifs_member_step(init, s, k, n, recs)
        except Exception as e:  # noqa: BLE001
            log(f"  miss step {s} member {n}: {str(e)[:100]}")
            return (s, n), None

    with ThreadPoolExecutor(max_workers=8) as ex:
        for i, (key, row) in enumerate(ex.map(one, jobs)):
            res[key] = row
            if i % 100 == 99:
                log(f"  {i + 1}/{len(jobs)} ({time.time() - t0:.0f}s)")
    out = {}
    for n in range(N_PF + 1):
        ser = {}
        for d in range(DAYS):
            rows = [res.get((24 * d + 6, n)), res.get((24 * d + 18, n))]
            if all(r is not None for r in rows):
                day = init + timedelta(days=d)
                ser[day] = global_anom(np.mean(rows, axis=0), day)
        if len(ser) >= DAYS - 2:
            out[n] = ser
    log(f"AIFS-ENS members complete: {len(out)}")
    return out


# ── GEFS mean ────────────────────────────────────────────────────────────────
def gefs_mean(init):
    jobs = [((d, h), core.gefs_url(init, "geavg", 24 * d + h), core.GEFS_LEVELS_HPA) for d in range(DAYS) for h in (6, 18)]
    res = core.fetch_aam_many(jobs, LATS, workers=8, log=log)
    ser = {}
    for d in range(DAYS):
        rows = [res.get((d, 6)), res.get((d, 18))]
        if all(r is not None for r in rows):
            day = init + timedelta(days=d)
            ser[day] = global_anom(np.mean(rows, axis=0), day)
    return ser


# ── smoothing, tendency, plotting ────────────────────────────────────────────
def smooth_track(series):
    """dict date->M (kg m2 s-1) -> list of (date, M_sigma, T_sigma), 5-day mean."""
    ds = sorted(series)
    v = np.array([series[d] for d in ds])
    if len(v) < 5:
        return []
    k = np.ones(5) / 5
    sm = np.convolve(v, k, mode="valid")              # centred: dates ds[2:-2]
    dd = ds[2:-2]
    tend = np.gradient(sm) / 86400.0                  # per second
    return [(d, m / SIG_M, t / SIG_T) for d, m, t in zip(dd, sm, tend)]


def joined(obs, fc, init):
    """Observed history up to the day before init, then the forecast shifted so its
    first day continues the observed track (extrapolated one day)."""
    od = [d for d in obs if d < init]
    if len(od) >= 2 and init in fc:
        last, prev = od[-1], od[-2]
        est = obs[last] + (obs[last] - obs[prev]) * (init - last).days
        off = fc[init] - est
    else:
        off = 0.0
    s = {d: obs[d] for d in od[-10:]}
    s.update({d: v - off for d, v in fc.items()})
    return s, off


def stage(m, t):
    """GSDM stage from the larger of the two standardized components."""
    if abs(m) >= abs(t):
        return ("Stage 3 (El Nino-like, AAM above normal)" if m > 0 else "Stage 1 (La Nina-like, AAM below normal)")
    return ("Stage 2 (AAM rising)" if t > 0 else "Stage 4 (AAM falling)")


def plot(obs_track, members, mean_track, gefs_track, init, n_members, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle

    fig, ax = plt.subplots(figsize=(8, 8.6), dpi=120)
    lim = max(4, math.ceil(max([abs(p[1]) for p in obs_track] + [abs(p[2]) for p in obs_track] +
                               [abs(p[1]) for p in mean_track] + [abs(p[2]) for p in mean_track] + [0]) + 0.6))
    ax.set_xlim(-lim, lim); ax.set_ylim(-lim, lim); ax.set_aspect("equal")
    for ang in range(0, 360, 45):
        a = math.radians(ang + 22.5)
        ax.plot([0, 1.6 * lim * math.cos(a)], [0, 1.6 * lim * math.sin(a)], ls="--", lw=0.8, color="#555", zorder=1)
    ax.add_patch(Circle((0, 0), 1, fill=True, fc="white", ec="black", lw=1, zorder=2))
    r = lim * 0.9
    for ph, ang in zip(range(1, 9), [202.5, 247.5, 292.5, 337.5, 22.5, 67.5, 112.5, 157.5]):
        a = math.radians(ang)
        ax.text(r * math.cos(a), r * math.sin(a), str(ph), fontsize=17, ha="center", va="center", family="serif", zorder=3)
    ax.text(0, lim * 0.86, "high AAM", ha="center", fontsize=12, family="serif")
    ax.text(0, -lim * 0.86, "low AAM", ha="center", fontsize=12, family="serif")

    # observed trail, one colour per month (oldest light, newest dark), each month in the legend
    months = []
    for p in obs_track:
        if (p[0].year, p[0].month) not in months:
            months.append((p[0].year, p[0].month))
    pal = ["#c2ab8e", "#8d6e63", "#2e7d32", "#111111"][-len(months):] if months else []
    mcol = dict(zip(months, pal))
    for p0, p1 in zip(obs_track, obs_track[1:]):
        c = mcol[(p0[0].year, p0[0].month)]
        ax.plot([p0[2], p1[2]], [p0[1], p1[1]], color=c, lw=1.6, zorder=4)
        ax.plot(p0[2], p0[1], ".", color=c, ms=4, zorder=5)
    obs_handles = [ax.plot([], [], color=mcol[m], lw=1.6, marker=".", label="Observed " + date(m[0], m[1], 1).strftime("%b"))[0] for m in months]
    if obs_track:
        ax.plot(obs_track[0][2], obs_track[0][1], "o", ms=5, color="#444", zorder=6)
        ax.text(obs_track[0][2] + 0.1, obs_track[0][1] - 0.18, "start", fontsize=10, zorder=6)
        ax.plot(obs_track[-1][2], obs_track[-1][1], "o", ms=6, color="black", zorder=6)
        ax.text(obs_track[-1][2] + 0.1, obs_track[-1][1] + 0.12, "latest obs", fontsize=10, zorder=6)

    for tr in members:
        ax.plot([p[2] for p in tr], [p[1] for p in tr], color="#4a86c5", lw=0.9, alpha=0.55, zorder=4)
    if gefs_track:
        ax.plot([p[2] for p in gefs_track], [p[1] for p in gefs_track], color="#e07b00", lw=2, ls="--", zorder=7, label="GEFS mean")
        ax.plot(gefs_track[-1][2], gefs_track[-1][1], "s", color="#e07b00", ms=6, zorder=8)
    if mean_track:
        ax.plot([p[2] for p in mean_track], [p[1] for p in mean_track], color="#d62728", lw=2.4, zorder=8, label=f"AIFS-ENS mean ({n_members} members)")
        ax.plot(mean_track[0][2], mean_track[0][1], "D", color="#d62728", ms=6, zorder=9)
        ax.plot(mean_track[-1][2], mean_track[-1][1], "o", color="#d62728", ms=8, zorder=9)
        ax.text(mean_track[-1][2] + 0.12, mean_track[-1][1] + 0.1, mean_track[-1][0].strftime("%b %d"), color="#d62728", fontsize=10, zorder=9)
    ax.plot([], [], color="#4a86c5", lw=1, label="AIFS-ENS members")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=3, fontsize=8.5, frameon=False)
    ax.set_xlabel("dM/dt: global relative AAM tendency (σ)")
    ax.set_ylabel("M: global relative AAM anomaly (σ)")
    ax.set_title(f"Global Wind Oscillation forecast, init {init:%Y-%m-%d} 00Z (5-day means)\n"
                 "Philadelphia Weather Authority", fontsize=11)
    last = obs_track[-1] if obs_track else None
    foot = ("Contains modified ECMWF AIFS-ENS data (CC BY 4.0) and NOAA GEFS/GFS data. Observed: ERA5 (Copernicus) + GFS.\n"
            "Standardized with NOAA PSL GWO scales. Forecasts shifted to start from the observed track.")
    if last:
        foot = f"Latest observed ({last[0]:%b %d}): M {last[1]:+.2f}σ, dM/dt {last[2]:+.2f}σ - {stage(last[1], last[2])}\n" + foot
    fig.text(0.02, 0.01, foot, fontsize=7.3, va="bottom")
    fig.subplots_adjust(bottom=0.2, top=0.92)
    fig.savefig(path)
    plt.close(fig)


def main():
    obs = observed()
    log(f"Observed days: {len(obs)} ({min(obs)} to {max(obs)})")
    init = aifs_init()
    try:
        prev = get(HIST_URL.replace("obs_history.csv", "gwo_summary.json"), tries=1).json().get("init")
    except Exception:  # noqa: BLE001
        prev = None
    if prev == init.isoformat() and not os.environ.get("FORCE"):
        log(f"AIFS-ENS {init} is already charted; nothing to do.")
        Path("out").mkdir(exist_ok=True)
        (Path("out") / "SKIP").write_text("same init")
        return
    fc = aifs_forecast(init)
    try:
        gefs = gefs_mean(init)
        log(f"GEFS mean days: {len(gefs)}")
    except Exception as e:  # noqa: BLE001
        log(f"GEFS mean failed: {e}")
        gefs = {}

    obs_track = [p for p in smooth_track(obs) if p[0] >= max(obs) - timedelta(days=90)]
    members, offs = [], []
    for n, ser in fc.items():
        s, off = joined(obs, ser, init)
        offs.append(off)
        start = obs_track[-1][0] if obs_track else init - timedelta(days=1)
        tr = [p for p in smooth_track(s) if p[0] >= start]
        members.append(tr)
    # ensemble mean of the shifted members
    mean_track = []
    if members:
        common = sorted(set.intersection(*[set(p[0] for p in t) for t in members]))
        for d in common:
            pts = [next(p for p in t if p[0] == d) for t in members]
            mean_track.append((d, float(np.mean([p[1] for p in pts])), float(np.mean([p[2] for p in pts]))))
    gefs_track = []
    if gefs:
        s, _ = joined(obs, gefs, init)
        start = obs_track[-1][0] if obs_track else init - timedelta(days=1)
        gefs_track = [p for p in smooth_track(s) if p[0] >= start]

    OUT.mkdir(parents=True, exist_ok=True)
    plot(obs_track, members, mean_track, gefs_track, init, len(members), OUT / "gwo_forecast.png")
    hist = [f"{d.isoformat()},{v / SIG_M:.4f}" for d, v in obs.items()]
    (OUT / "obs_history.csv").write_text("date,M_sigma\n" + "\n".join(hist) + "\n")
    summary = {
        "init": init.isoformat(), "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "aifs_members": len(members), "gefs": bool(gefs_track),
        "observed_latest": {"date": obs_track[-1][0].isoformat(), "M": round(obs_track[-1][1], 2), "dMdt": round(obs_track[-1][2], 2),
                            "stage": stage(obs_track[-1][1], obs_track[-1][2])} if obs_track else None,
        "aifs_mean_day15": {"date": mean_track[-1][0].isoformat(), "M": round(mean_track[-1][1], 2), "dMdt": round(mean_track[-1][2], 2),
                            "stage": stage(mean_track[-1][1], mean_track[-1][2])} if mean_track else None,
        "gefs_mean_end": {"date": gefs_track[-1][0].isoformat(), "M": round(gefs_track[-1][1], 2), "dMdt": round(gefs_track[-1][2], 2),
                          "stage": stage(gefs_track[-1][1], gefs_track[-1][2])} if gefs_track else None,
        "aifs_start_offset_sigma": round(float(np.mean(offs)) / SIG_M, 2) if offs else None,
    }
    (OUT / "gwo_summary.json").write_text(json.dumps(summary, indent=1))
    log(json.dumps(summary))


if __name__ == "__main__":
    main()
