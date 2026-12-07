#!/usr/bin/env python3
"""Polar vortex charts for phillyweatherauthority.com (stratosphere page).

1. vortex_u60.png  Zonal-mean zonal wind at 60N, 10 mb - the standard measure of
   polar vortex strength (a reversal to easterly is a major sudden stratospheric
   warming). Observed from GFS analyses, 15-day forecast from the ECMWF AIFS
   ensemble (control + 20 members), against the ERA5 1980-2010 daily range.
2. vortex_maps.png 10 mb heights over the North Pole: now (GFS) and the AIFS
   ensemble mean at days 5, 10 and 15 - shows the vortex shifting or splitting.

Climatology: built once with --climo from ERA5 daily 00Z data (data/vortex_climo.npz).
Observed history is kept on the charts-data branch (vortex/obs_history.csv) and
backfilled from GFS analyses on the first run.
"""
import csv
import io
import json
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wind200_map import ECMWF, GFS, LATS, LONS, N_PF, aifs_init, decode, exists, get, log  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CLIMO = ROOT / "data" / "vortex_climo.npz"
OUT = Path("out/vortex")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/vortex/"
I60 = int(np.argmin(np.abs(LATS - 60)))
DAYS_FC = 15
BACKFILL = 75


# ── climatology ──────────────────────────────────────────────────────────────
def build_climo():
    import cdsapi
    from netCDF4 import Dataset, num2date
    key = os.environ.get("CDS_API_KEY")
    if not key:
        raise SystemExit("CDS_API_KEY is not set")
    (Path.home() / ".cdsapirc").write_text(f"url: https://cds.climate.copernicus.eu/api\nkey: {key}\n")
    years = list(range(1980, 2011))

    parts = CLIMO.parent / "vortex_parts"
    parts.mkdir(parents=True, exist_ok=True)

    # The CDS caps queued requests per user and dataset, so requests go one at a time, in multi-year
    # chunks; on a queue-full rejection it waits and tries again.

    def fetch(chunk):
        req = {"product_type": ["reanalysis"], "variable": ["u_component_of_wind"], "pressure_level": ["10"],
               "year": [str(y) for y in chunk], "month": [f"{m:02d}" for m in range(1, 13)],
               "day": [f"{d:02d}" for d in range(1, 32)], "time": ["00:00"],
               "area": [63, -180, 57, 180], "grid": [1.5, 1.5],
               "data_format": "netcdf", "download_format": "unarchived"}
        for attempt in range(20):
            try:
                with tempfile.TemporaryDirectory() as td:
                    p = Path(td) / "chunk.nc"
                    cdsapi.Client(quiet=True, progress=False).retrieve("reanalysis-era5-pressure-levels", req, str(p))
                    ds = Dataset(p)
                    tn = "valid_time" if "valid_time" in ds.variables else "time"
                    ts = num2date(ds[tn][:], ds[tn].units)
                    lat = np.asarray(ds["latitude"][:], float)
                    u = np.squeeze(np.asarray(ds["u"][:], float))          # time, lat, lon
                    u = u[:, int(np.argmin(np.abs(lat - 60))), :].mean(axis=1)
                    out = {y: np.full(366, np.nan) for y in chunk}
                    for t, val in zip(ts, u):
                        y = t.year
                        out[y][date(y, t.month, t.day).timetuple().tm_yday - 1 + (0 if (y % 4 == 0 or t.month < 3) else 1)] = val
                    for y in chunk:
                        log(f"  {y}: {np.isfinite(out[y]).sum()} days")
                        np.save(parts / f"{y}.npy", out[y])  # checkpoint: a rerun resumes from here
                    return
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                log(f"  {chunk[0]}-{chunk[-1]} attempt {attempt + 1}: {msg[:300]}")
                time.sleep(180 if "queued" in msg else 60)
        raise RuntimeError(f"ERA5 {chunk[0]}-{chunk[-1]} failed")

    todo = [y for y in years if not (parts / f"{y}.npy").exists()]
    log(f"Requesting ERA5 daily 00Z u at 10 hPa, 60N, {len(todo)} years still needed ...")
    for i in range(0, len(todo), 8):
        fetch(todo[i:i + 8])
    rows = [np.load(parts / f"{y}.npy") for y in years]
    arr = np.array(rows)                       # years x 366, index = day of a leap year
    CLIMO.parent.mkdir(exist_ok=True)
    np.savez_compressed(CLIMO, u60=arr.astype(np.float32), years=np.array(years), base="ERA5 1980-2010 00Z")
    log(f"Saved {CLIMO}")


def climo_stats():
    z = np.load(CLIMO)
    a = z["u60"]
    # fill Feb 29 from neighbours for non-leap years, then smooth each statistic with a 7-day window
    for i in range(a.shape[0]):
        if np.isnan(a[i, 59]):
            a[i, 59] = 0.5 * (a[i, 58] + a[i, 60])
    k = np.ones(7) / 7

    def sm(x):
        return np.convolve(np.concatenate([x[-3:], x, x[:3]]), k, "valid")
    return {"mean": sm(np.nanmean(a, 0)), "p10": sm(np.nanpercentile(a, 10, 0)), "p90": sm(np.nanpercentile(a, 90, 0)),
            "min": sm(np.nanmin(a, 0)), "max": sm(np.nanmax(a, 0))}


def leap_index(d):
    return date(2000, d.month, d.day).timetuple().tm_yday - 1


# ── observed (GFS analyses, 00Z) ─────────────────────────────────────────────
def gfs_field(d, hh, var):
    url = f"{GFS}/gfs.{d:%Y%m%d}/{hh:02d}/atmos/gfs.t{hh:02d}z.pgrb2.0p50.f000"
    lines = get(url + ".idx", timeout=20).text.strip().split("\n")
    for i, line in enumerate(lines):
        p = line.split(":")
        if len(p) > 5 and p[3] == var and p[4].strip() == "10 mb":
            s, e = int(p[1]), int(lines[i + 1].split(":")[1]) - 1
            return decode(get(url, {"Range": f"bytes={s}-{e}"}).content)
    raise RuntimeError(f"{var} 10 mb not in {url}")


def gfs_u60(d):
    try:
        return d, float(gfs_field(d, 0, "UGRD")[I60].mean())
    except Exception as e:  # noqa: BLE001
        log(f"  GFS {d}: {str(e)[:80]}")
        return d, None


def observed(today):
    hist = {}
    try:
        for row in csv.DictReader(io.StringIO(requests.get(RAW + "obs_history.csv", timeout=20).text)):
            hist[date.fromisoformat(row["date"])] = float(row["u60"])
    except Exception:  # noqa: BLE001
        pass
    want = [today - timedelta(days=k) for k in range(BACKFILL, -1, -1)]
    need = [d for d in want if d not in hist]
    log(f"Observed history: {len(hist)} days on file, fetching {len(need)}")
    with ThreadPoolExecutor(max_workers=8) as ex:
        for d, v in ex.map(gfs_u60, need):
            if v is not None:
                hist[d] = v
    return dict(sorted(hist.items()))


# ── AIFS ensemble ────────────────────────────────────────────────────────────
def aifs_fields(init):
    """u and z at 10 hPa, valid 00Z on days 1..15, control + N_PF members."""
    recs = []
    for day in range(1, DAYS_FC + 1):
        step = 24 * day
        for kind in ("cf", "pf"):
            base = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{step}h-enfo-{kind}"
            for line in get(base + ".index").text.splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                if r.get("levtype") == "pl" and r.get("levelist") == "10" and r.get("param") in ("u", "z"):
                    n = int(r.get("number", 0)) if kind == "pf" else 0
                    if n <= N_PF and (r["param"] == "u" or day in (5, 10, 15)):
                        recs.append((day, n, base + ".grib2", r))
            time.sleep(0.15)

    def one(item):
        day, n, url, r = item
        try:
            f = decode(get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content)
            return day, n, r["param"], f
        except Exception as e:  # noqa: BLE001
            log(f"  miss day {day} m{n} {r['param']}: {str(e)[:80]}")
            return day, n, r["param"], None

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(one, recs))
    u = {}
    z = {5: [], 10: [], 15: []}
    for day, n, p, f in res:
        if f is None:
            continue
        if p == "u":
            u.setdefault(n, {})[day] = float(f[I60].mean())
        else:
            z[day].append(f / 9.80665)
    members = [[m[d] for d in range(1, DAYS_FC + 1)] for m in u.values() if len(m) == DAYS_FC]
    log(f"AIFS: {len(members)} complete members, z fields {[len(v) for v in z.values()]}")
    if len(members) < 10:
        raise RuntimeError("too few complete AIFS members")
    return np.array(members), {d: np.mean(v, axis=0) for d, v in z.items() if v}


# ── charts ───────────────────────────────────────────────────────────────────
def plot_u60(hist, members, init, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    cs = climo_stats()
    start = min(hist)
    end = init + timedelta(days=DAYS_FC)
    span = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    ix = [leap_index(d) for d in span]
    fdays = [init + timedelta(days=k) for k in range(0, DAYS_FC + 1)]
    obs_d, obs_v = list(hist), list(hist.values())
    anchor = hist.get(init, obs_v[-1])
    mems = np.concatenate([np.full((members.shape[0], 1), anchor), members], axis=1)
    mean = mems.mean(axis=0)

    fig, ax = plt.subplots(figsize=(11, 6.4), dpi=110)
    fig.subplots_adjust(left=0.08, right=0.97, top=0.86, bottom=0.2)
    ax.fill_between(span, cs["min"][ix], cs["max"][ix], color="#e5e7eb", lw=0, label="1980-2010 range")
    ax.fill_between(span, cs["p10"][ix], cs["p90"][ix], color="#c7d2fe", lw=0, label="1980-2010 middle 80%")
    ax.plot(span, cs["mean"][ix], color="#4b5563", lw=1.2, ls="--", label="1980-2010 average")
    ax.axhline(0, color="#b91c1c", lw=1.3)
    ax.text(span[2], 0.8, "Below 0 = easterly: major sudden stratospheric warming", color="#b91c1c", fontsize=9.5, va="bottom")
    for m in mems:
        ax.plot(fdays, m, color="#60a5fa", lw=0.7, alpha=0.75)
    ax.plot([], [], color="#60a5fa", lw=0.9, label=f"AIFS-ENS members ({len(mems)})")
    ax.plot(fdays, mean, color="#dc2626", lw=2.6, label="AIFS-ENS mean")
    ax.plot(obs_d, obs_v, color="#111827", lw=2.2, label="Observed (GFS analyses)")
    ax.axvline(init, color="#6b7280", lw=0.8, ls=":")
    ax.set_xlim(start, end)
    lo = min(-12, float(np.nanmin(cs["min"][ix])) - 2, float(mems.min()) - 3)
    hi = max(float(np.nanmax(cs["max"][ix])) + 3, float(mems.max()) + 3)
    ax.set_ylim(lo, hi)
    ax.set_ylabel("Zonal-mean wind at 60°N, 10 mb (m/s)", fontsize=11)
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
    ax.tick_params(labelsize=10)
    ax.grid(alpha=0.25)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.09), ncol=3, fontsize=9, frameon=False)
    fig.text(0.5, 0.955, "Polar vortex strength: wind at 60°N, 10 mb", ha="center", fontsize=15, weight="bold")
    rev = int((members.min(axis=1) < 0).sum())
    fig.text(0.5, 0.905, f"AIFS ensemble run {init:%b} {init.day} 00Z, 15 days.  "
             f"{rev} of {len(members)} members reverse to easterly.", ha="center", fontsize=11, color="#333")
    fig.text(0.08, 0.02, "Philadelphia Weather Authority  |  Observed: NOAA GFS. Forecast: contains modified ECMWF AIFS-ENS data (CC BY 4.0). "
             "Climatology: ERA5 (Copernicus).", fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)
    now = obs_v[-1]
    pct = float(np.mean(np.load(CLIMO)["u60"][:, leap_index(obs_d[-1])] < now) * 100)
    return {"now": round(now, 1), "now_date": obs_d[-1].isoformat(), "normal": round(float(cs["mean"][leap_index(obs_d[-1])]), 1),
            "percentile": round(pct), "mean_day15": round(float(mean[-1]), 1),
            "min_mean": round(float(mean.min()), 1), "members_reversing": rev, "members": int(len(members))}


def plot_maps(z0, zf, init, obs_day, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.path as mpath
    import matplotlib.pyplot as plt
    import cartopy.crs as ccrs

    panels = [("Now (GFS analysis)", obs_day, z0)] + [(f"Day {d} (AIFS-ENS mean)", init + timedelta(days=d), zf[d]) for d in (5, 10, 15) if d in zf]
    fig = plt.figure(figsize=(11, 11.6), dpi=100)
    theta = np.linspace(0, 2 * np.pi, 100)
    circle = mpath.Path(np.vstack([np.sin(theta), np.cos(theta)]).T * 0.5 + 0.5)
    levels = np.arange(2840, 3240, 20)
    lon_c = np.append(LONS, 360)
    for k, (title, d, z) in enumerate(panels):
        ax = fig.add_axes([0.03 + 0.49 * (k % 2), 0.53 - 0.45 * (k // 2), 0.45, 0.39], projection=ccrs.NorthPolarStereo(central_longitude=-75))
        ax.set_extent([-180, 180, 25, 90], ccrs.PlateCarree())
        ax.set_boundary(circle, transform=ax.transAxes)
        zz = np.concatenate([z, z[:, :1]], axis=1) / 10.0
        cf = ax.contourf(lon_c, LATS, zz, levels=levels, cmap="viridis", extend="both", transform=ccrs.PlateCarree())
        ax.contour(lon_c, LATS, zz, levels=levels[::2], colors="k", linewidths=0.5, transform=ccrs.PlateCarree())
        if not os.environ.get("NO_COAST"):
            ax.coastlines(linewidth=0.6, color="white")
        ax.plot(-75.2, 39.95, marker="*", ms=12, mfc="#ffd400", mec="#111", transform=ccrs.PlateCarree())
        ax.set_title(f"{title}\n{d:%a %b} {d.day}", fontsize=12)
    cax = fig.add_axes([0.2, 0.075, 0.6, 0.018])
    cb = fig.colorbar(cf, cax=cax, orientation="horizontal")
    cb.set_label("10 mb height (dam). Low heights (purple) = the polar vortex", fontsize=10)
    fig.text(0.5, 0.965, "The polar vortex at 10 mb: now and the next 15 days", ha="center", fontsize=15, weight="bold")
    fig.text(0.5, 0.012, "Philadelphia Weather Authority  |  NOAA GFS; contains modified ECMWF AIFS-ENS data (CC BY 4.0). Star: Philadelphia.",
             ha="center", fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)


def main():
    if "--climo" in sys.argv:
        build_climo()
        return
    OUT.mkdir(parents=True, exist_ok=True)
    init = aifs_init()
    today = datetime.now(timezone.utc).date()
    if not os.environ.get("FORCE"):
        try:
            prev = requests.get(RAW + "summary.json", timeout=20).json()
            if prev.get("init") == init.isoformat():
                log("Already published for this AIFS run.")
                (OUT.parent / "SKIP").write_text("1")
                return
        except Exception:  # noqa: BLE001
            pass
    hist = observed(today)
    last = max(hist)
    members, zf = aifs_fields(init)
    s = plot_u60(hist, members, init, OUT / "vortex_u60.png")
    z0 = gfs_field(last, 0, "HGT")
    plot_maps(z0, zf, init, last, OUT / "vortex_maps.png")
    with open(OUT / "obs_history.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "u60"])
        for d, v in hist.items():
            w.writerow([d.isoformat(), round(v, 2)])
    s.update({"init": init.isoformat(), "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")})
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s))


if __name__ == "__main__":
    main()
