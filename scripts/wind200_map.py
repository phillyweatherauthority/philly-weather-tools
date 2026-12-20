#!/usr/bin/env python3
"""200 mb wind anomaly maps for phillyweatherauthority.com (AAM/GWO page).

Three 5-day-mean maps, each showing where the upper-level westerlies are
stronger or weaker than normal, i.e. where the global AAM anomaly comes from:
  obs      last 5 complete UTC days, GFS analyses (00/06/12/18Z)
  d1_5     ECMWF AIFS ensemble mean (control + 20 members), days 1-5
  d6_10    same, days 6-10
Shading  u' * cos(lat): the zonal-wind anomaly weighted the way it counts toward
         relative AAM (red = adds westerly momentum, blue = easterly).
Arrows   direction of the anomalous wind (u', v'), constant length.
Boxes    the strongest 10 percent of |u' cos(lat)|, solid red / dashed blue.
Anomalies are from an ERA5 1980-2010 monthly climatology (data/wind200_climo.npz,
built once with --climo), the same base period as the AAM charts.

Outputs out/wind200/{obs,d1_5,d6_10}.png and summary.json for the charts-data
branch. Exits early (out/SKIP) if the published maps already match the latest
GFS day and AIFS run, unless FORCE is set.
"""
import json
import math
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
CLIMO = ROOT / "data" / "wind200_climo.npz"
OUT = Path("out/wind200")
RES = 1.5
LATS = np.arange(90, -90 - RES / 2, -RES)          # 121, north to south
LONS = np.arange(0, 360, RES)                       # 240
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
# ECMWF open data. ECMWF's own server (data.ecmwf.int) drops or refuses many connections from
# GitHub's runners, so downloads go to ECMWF's official cloud mirrors first (same file paths)
# and fall back in order. ECMWF is the canonical address the scripts build URLs with.
ECMWF_MIRRORS = ["https://storage.googleapis.com/ecmwf-open-data",
                 "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com",
                 "https://data.ecmwf.int/forecasts"]
ECMWF = ECMWF_MIRRORS[0]
N_PF = 20
SUMMARY_URL = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/wind200/summary.json"


def log(m):
    print(m, flush=True)


def _mirrors(url):
    """The same ECMWF file at each mirror, in order (just the URL itself for anything else)."""
    for base in ECMWF_MIRRORS:
        if url.startswith(base):
            rest = url[len(base):]
            return [m + rest for m in ECMWF_MIRRORS]
    return [url]


def get(url, headers=None, timeout=60, tries=5):
    alts = _mirrors(url)
    if len(alts) > 1:
        err = None
        for u in alts:
            try:
                return _get(u, headers, timeout, 3)
            except RuntimeError as e:
                err = e
        raise err
    return _get(url, headers, timeout, tries)


def _get(url, headers=None, timeout=60, tries=5):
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
            if i < tries - 1:
                time.sleep(8 * (i + 1))      # dropped connection (ECMWF throttling): back off longer
            continue
        if i < tries - 1:
            time.sleep(4 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def exists(url):
    for u in _mirrors(url):
        for _ in range(2):
            try:
                code = requests.head(u, timeout=20).status_code
            except Exception:  # noqa: BLE001
                continue
            if code == 200:
                return True
            if code in (403, 404):
                break                    # not there on this mirror; try the next
            time.sleep(3)                # 503 throttling: one more go
    return False


# ── grids ────────────────────────────────────────────────────────────────────
def to_grid(vals, lat0, lat1, lon0, ny, nx):
    """Any regular global lat/lon field -> the 1.5 degree target grid (nearest point;
    the target points are exact grid points of the 0.25 and 0.5 degree sources)."""
    src_lats = np.linspace(lat0, lat1, ny)
    dlon = 360.0 / nx
    iy = np.abs(src_lats[:, None] - LATS[None, :]).argmin(axis=0)
    ix = np.round(((LONS - lon0) % 360) / dlon).astype(int) % nx
    return vals[np.ix_(iy, ix)]


def decode(blob):
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        vals = eccodes.codes_get_values(h).reshape(ny, nx)
        return to_grid(vals,
                       eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees"),
                       eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees"),
                       eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees"), ny, nx)
    finally:
        eccodes.codes_release(h)


# ── climatology ──────────────────────────────────────────────────────────────
def build_climo():
    import cdsapi
    from netCDF4 import Dataset
    key = os.environ.get("CDS_API_KEY")
    if not key:
        raise SystemExit("CDS_API_KEY is not set")
    (Path.home() / ".cdsapirc").write_text(f"url: https://cds.climate.copernicus.eu/api\nkey: {key}\n")
    req = {
        "product_type": ["monthly_averaged_reanalysis"],
        "variable": ["u_component_of_wind", "v_component_of_wind"],
        "pressure_level": ["200"],
        "year": [str(y) for y in range(1980, 2011)],
        "month": [f"{m:02d}" for m in range(1, 13)],
        "time": ["00:00"],
        "grid": [RES, RES],
        "data_format": "netcdf",
        "download_format": "unarchived",
    }
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "m.nc"
        log("Requesting ERA5 monthly means 1980-2010, 200 hPa u/v ...")
        cdsapi.Client(quiet=True).retrieve("reanalysis-era5-pressure-levels-monthly-means", req, str(path))
        ds = Dataset(path)
        lat = np.asarray(ds["latitude"][:], float)
        lon = np.asarray(ds["longitude"][:], float) % 360
        tname = "valid_time" if "valid_time" in ds.variables else "time"
        from netCDF4 import num2date
        months = np.array([t.month for t in num2date(ds[tname][:], ds[tname].units)])
        out = {}
        for var in ("u", "v"):
            a = np.squeeze(np.asarray(ds[var][:], float))          # time, lat, lon
            clim = np.stack([a[months == m].mean(axis=0) for m in range(1, 13)])
            iy = np.abs(lat[:, None] - LATS[None, :]).argmin(axis=0)
            ix = np.abs(((lon[:, None] - LONS[None, :]) + 180) % 360 - 180).argmin(axis=0)
            out[var] = clim[:, iy][:, :, ix].astype(np.float16)
        CLIMO.parent.mkdir(exist_ok=True)
        np.savez_compressed(CLIMO, u=out["u"], v=out["v"], lats=LATS, lons=LONS, base="1980-2010 ERA5")
        log(f"Saved {CLIMO} ({CLIMO.stat().st_size / 1e6:.1f} MB)")


def climo_for(days):
    """Mean climatology over a list of dates, from monthly means interpolated to each day."""
    z = np.load(CLIMO)
    cu, cv = z["u"].astype(float), z["v"].astype(float)
    us, vs = [], []
    for d in days:
        mid = date(d.year, d.month, 15)
        if d >= mid:
            a, b = d.month - 1, d.month % 12
            nxt = date(d.year + (d.month == 12), b + 1, 15)
            w = (d - mid).days / (nxt - mid).days
        else:
            b, a = d.month - 1, (d.month - 2) % 12
            prv = date(d.year - (d.month == 1), a + 1, 15)
            w = (d - prv).days / (mid - prv).days
        us.append((1 - w) * cu[a] + w * cu[b])
        vs.append((1 - w) * cv[a] + w * cv[b])
    return np.mean(us, axis=0), np.mean(vs, axis=0)


# ── GFS analyses ─────────────────────────────────────────────────────────────
def gfs_url(d, hh):
    return f"{GFS}/gfs.{d:%Y%m%d}/{hh:02d}/atmos/gfs.t{hh:02d}z.pgrb2.0p50.f000"


def gfs_uv(d, hh):
    url = gfs_url(d, hh)
    lines = get(url + ".idx", timeout=20).text.strip().split("\n")
    out = {}
    for i, line in enumerate(lines):
        p = line.split(":")
        if len(p) > 5 and p[4].strip() == "200 mb" and p[3] in ("UGRD", "VGRD"):
            s = int(p[1])
            e = int(lines[i + 1].split(":")[1]) - 1
            out[p[3]] = decode(get(url, {"Range": f"bytes={s}-{e}"}).content)
    return out["UGRD"], out["VGRD"]


def latest_gfs_day():
    today = datetime.now(timezone.utc).date()
    for back in range(0, 4):
        d = today - timedelta(days=back)
        if exists(gfs_url(d, 18) + ".idx"):
            return d
    raise SystemExit("No recent GFS analyses found.")


def observed(end):
    days = [end - timedelta(days=k) for k in range(4, -1, -1)]
    jobs = [(d, h) for d in days for h in (0, 6, 12, 18)]
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(lambda j: gfs_uv(*j), jobs))
    u = np.mean([r[0] for r in res], axis=0)
    v = np.mean([r[1] for r in res], axis=0)
    return days, u, v


# ── AIFS ensemble ────────────────────────────────────────────────────────────
def aifs_init():
    today = datetime.now(timezone.utc).date()
    for back in range(3):
        d = today - timedelta(days=back)
        if exists(f"{ECMWF}/{d:%Y%m%d}/00z/aifs-ens/0p25/enfo/{d:%Y%m%d}000000-234h-enfo-pf.index"):
            return d
    raise SystemExit("No complete AIFS-ENS 00Z run found.")


def aifs_mean(init, day0, ndays=5):
    """Ensemble-mean 5-day mean u, v at 200 hPa for forecast days day0..day0+4
    (valid 06Z and 18Z each day, as in the GWO chart)."""
    steps = [24 * d + h for d in range(day0, day0 + ndays) for h in (6, 18)]
    recs = []
    for step in steps:
        for kind in ("cf", "pf"):
            base = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{step}h-enfo-{kind}"
            for line in get(base + ".index").text.splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                if r.get("param") in ("u", "v") and r.get("levtype") == "pl" and r.get("levelist") == "200":
                    n = int(r.get("number", 0)) if kind == "pf" else 0
                    if n <= N_PF:
                        recs.append((base + ".grib2", r))
            time.sleep(0.15)

    def one(item):
        url, r = item
        try:
            return r["param"], decode(get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content)
        except Exception as e:  # noqa: BLE001
            log(f"  miss {url.rsplit('/', 1)[-1]} {r['param']}: {str(e)[:80]}")
            return r["param"], None

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(one, recs))
    us = [f for p, f in res if p == "u" and f is not None]
    vs = [f for p, f in res if p == "v" and f is not None]
    log(f"AIFS days {day0 + 1}-{day0 + ndays}: {len(us)} u and {len(vs)} v fields")
    if len(us) < len(steps) * 10:
        raise RuntimeError("too many missing AIFS fields")
    days = [init + timedelta(days=d) for d in range(day0, day0 + ndays)]
    return days, np.mean(us, axis=0), np.mean(vs, axis=0), 1 + len({n for _, r in recs for n in [int(r.get("number", 0))] if n})


# ── map ──────────────────────────────────────────────────────────────────────
def boxes(field):
    """Bounding boxes of the strongest 10 percent of |field|, by sign."""
    from scipy import ndimage
    lat_ok = np.abs(LATS) <= 75
    thr = float(np.percentile(np.abs(field[lat_ok]), 90))
    out = []
    sm = ndimage.uniform_filter(field, size=3, mode="wrap")
    for sign in (1, -1):
        mask = (sign * sm > thr) & lat_ok[:, None]
        lab, n = ndimage.label(mask)
        for sl in ndimage.find_objects(lab):
            ny, nx = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
            if ny * nx < 24 or ny < 3 or nx < 4:
                continue
            out.append(dict(sign=sign, lat0=LATS[sl[0].stop - 1] - RES / 2, lat1=LATS[sl[0].start] + RES / 2,
                            lon0=LONS[sl[1].start] - RES / 2, lon1=LONS[sl[1].stop - 1] + RES / 2))
    return thr, out


def net_contrib(field):
    """Area-weighted global mean of u'cos(lat), m/s: the 200 mb sign of the AAM anomaly."""
    w = np.cos(np.deg2rad(LATS))[:, None] * np.ones_like(field)
    return float((field * w).sum() / w.sum())


def plot(u_anom, v_anom, title, sub, path, source):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import cartopy.crs as ccrs
    from matplotlib.patches import Rectangle

    coslat = np.cos(np.deg2rad(LATS))[:, None]
    f = u_anom * coslat
    thr, bxs = boxes(f)
    net = net_contrib(f)

    fig = plt.figure(figsize=(12, 7.2), dpi=110)
    ax = fig.add_axes([0.04, 0.2, 0.92, 0.68], projection=ccrs.PlateCarree(central_longitude=180))
    ax.set_extent([0, 359.99, -80, 80], crs=ccrs.PlateCarree())
    lim = 20
    lon_c = np.append(LONS, 360)
    f_c = np.concatenate([f, f[:, :1]], axis=1)
    mesh = ax.pcolormesh(lon_c, LATS, f_c, cmap="RdBu_r", vmin=-lim, vmax=lim, shading="gouraud",
                         transform=ccrs.PlateCarree(), rasterized=True)
    if not os.environ.get("NO_COAST"):
        ax.coastlines(linewidth=0.6, color="#222")
    gl = ax.gridlines(draw_labels=True, linewidth=0.3, color="#888", alpha=0.6,
                      xlocs=range(-180, 181, 60), ylocs=range(-60, 61, 20))
    gl.top_labels = gl.right_labels = False
    gl.xlabel_style = gl.ylabel_style = {"size": 10}

    # arrows: anomaly direction, constant length, every 9 degrees
    st = 6
    yy, xx = np.meshgrid(LATS[2::st], LONS[2::st], indexing="ij")
    uu, vv = u_anom[2::st, 2::st], v_anom[2::st, 2::st]
    mag = np.hypot(uu, vv)
    keep = (np.abs(yy) <= 78) & (mag > 1.0)
    ax.quiver(xx[keep], yy[keep], (uu / np.maximum(mag, 1e-6))[keep], (vv / np.maximum(mag, 1e-6))[keep],
              transform=ccrs.PlateCarree(), scale=55, width=0.0018, headwidth=4, color="#1f2328", zorder=4)

    ax.plot(360 - 75.2, 39.95, marker="*", ms=13, mfc="#ffd400", mec="#111", mew=0.8, transform=ccrs.PlateCarree(), zorder=6)
    ax.text(360 - 75.2, 39.95 - 6, "PHL", ha="center", va="top", fontsize=8.5, weight="bold", transform=ccrs.PlateCarree(), zorder=6,
            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.8))

    for b in bxs:
        lo0, lo1 = b["lon0"], b["lon1"]
        ax.add_patch(Rectangle((lo0, b["lat0"]), lo1 - lo0, b["lat1"] - b["lat0"], transform=ccrs.PlateCarree(),
                               fill=False, lw=1.6, zorder=5,
                               ec="#67000d" if b["sign"] > 0 else "#08306b", ls="-" if b["sign"] > 0 else "--"))

    fig.text(0.5, 0.955, title, ha="center", fontsize=15, weight="bold")
    fig.text(0.5, 0.915, sub, ha="center", fontsize=11, color="#333")
    cax = fig.add_axes([0.25, 0.145, 0.5, 0.022])
    cb = fig.colorbar(mesh, cax=cax, orientation="horizontal", extend="both")
    cb.set_label("Zonal wind anomaly x cos(lat), m/s   (red = adds westerly momentum, blue = easterly)", fontsize=10)
    cb.ax.tick_params(labelsize=9)
    sign = "adding to" if net > 0 else "taking away from"
    fig.text(0.04, 0.05,
             f"Net 200 mb effect: {net:+.2f} m/s, {sign} global AAM.  Arrows: anomaly wind direction (length constant).  "
             f"Boxes: strongest 10% (|value| > {thr:.0f} m/s).",
             fontsize=9.5, color="#222")
    fig.text(0.04, 0.018, f"Philadelphia Weather Authority  |  Anomalies vs ERA5 1980-2010 (Copernicus). {source}",
             fontsize=8.5, color="#555")
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return net, thr, len(bxs)


def span(days):
    a, b = days[0], days[-1]
    return f"{a:%b} {a.day} - {b:%b} {b.day}" if a.month != b.month else f"{a:%b} {a.day}-{b.day}"


def main():
    if "--climo" in sys.argv:
        build_climo()
        return
    OUT.mkdir(parents=True, exist_ok=True)
    end = latest_gfs_day()
    init = aifs_init()
    log(f"GFS through {end}, AIFS init {init}")
    if not os.environ.get("FORCE"):
        try:
            prev = requests.get(SUMMARY_URL, timeout=20).json()
            if prev.get("obs_end") == end.isoformat() and prev.get("init") == init.isoformat():
                log("Already published for this GFS day and AIFS run.")
                (OUT.parent / "SKIP").write_text("1")
                return
        except Exception:  # noqa: BLE001
            pass

    summary = {"generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
               "obs_end": end.isoformat(), "init": init.isoformat(), "maps": {}}

    days, u, v = observed(end)
    cu, cv = climo_for(days)
    net, thr, nb = plot(u - cu, v - cv, "200 mb wind anomaly: past 5 days (observed)",
                        f"{span(days)}, 5-day mean from GFS analyses", OUT / "obs.png", "Data: NOAA GFS analyses.")
    summary["maps"]["obs"] = {"label": "Past 5 days", "span": span(days), "net": round(net, 2)}
    log(f"obs {span(days)} net {net:+.2f}")

    for key, d0, label in (("d1_5", 0, "Days 1-5"), ("d6_10", 5, "Days 6-10")):
        try:
            days, u, v, nmem = aifs_mean(init, d0)
        except RuntimeError as e:
            # ECMWF's server sometimes drops connections; keep the last published maps and try next run
            log(f"AIFS download failed, keeping the published maps: {str(e)[:160]}")
            (OUT.parent / "SKIP").write_text("1")
            return
        cu, cv = climo_for(days)
        net, thr, nb = plot(u - cu, v - cv, f"200 mb wind anomaly forecast: {label.lower()}",
                            f"{span(days)}, 5-day mean of the ECMWF AIFS ensemble ({nmem} members), run {init:%b} {init.day} 00Z",
                            OUT / f"{key}.png", "Contains modified ECMWF AIFS-ENS data (CC BY 4.0).")
        summary["maps"][key] = {"label": label, "span": span(days), "net": round(net, 2), "members": nmem}
        log(f"{key} {span(days)} net {net:+.2f}")

    (OUT / "summary.json").write_text(json.dumps(summary, indent=1))
    log(json.dumps(summary))


if __name__ == "__main__":
    main()
