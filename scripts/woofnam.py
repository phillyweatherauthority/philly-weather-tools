#!/usr/bin/env python3
"""WOOF-NAM charts for phillyweatherauthority.com.

WOOF-NAM is Recast's GPU port of the retired NOAA NAM 12 km model (CC BY 4.0,
"WOOF-NAM by Recast"; not an official NOAA/NWS forecast). Files are fetched field by
field with HTTP Range requests from woof-nam.recastsystems.com.

Uses the newest complete 00Z or 12Z run (twice a day). Outputs to out/woofnam:
  philly.png         84-hour Philadelphia chart: temperature aloft (time-height, 0 C line),
                     2 m temperature and dew point, hourly precipitation by type,
                     running snowfall (10:1) and liquid totals
  f{HH}.png          Mid-Atlantic map every 3 hours: simulated radar colored by
                     precipitation type, sea-level pressure, 32 F line
  snow.png, qpf.png  84-hour snowfall (10:1) and total liquid maps
  summary.json       numbers for the scheduled tasks
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from wind200_map import get, log  # noqa: E402

BASE = "https://woof-nam.recastsystems.com"
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/woofnam/"
OUT = Path("out/woofnam")
PHL = (39.95, -75.17)
ET = ZoneInfo("America/New_York")
HOURS = 84
BOX = (36.0, 45.0, -82.5, -69.0)                       # lat0, lat1, lon0, lon1 for maps
LEVELS = list(range(1000, 475, -25))                    # 1000..500 mb for the time-height panel
CREDIT = ("Philadelphia Weather Authority  |  Model: WOOF-NAM by Recast (CC BY 4.0), a GPU port of the "
          "retired NOAA NAM 12 km. Not an official NOAA/NWS forecast.")

SFC = {
    "t2": ":TMP:2 m above ground:",
    "td2": ":DPT:2 m above ground:",
    "u10": ":UGRD:10 m above ground:",
    "v10": ":VGRD:10 m above ground:",
    "snow": ":CSNOW:surface:",
    "ip": ":CICEP:surface:",
    "zr": ":CFRZR:surface:",
    "rain": ":CRAIN:surface:",
}
MAPF = {"refc": ":REFC:entire atmosphere", "mslp": ":MSLET:mean sea level:"}


# ── helpers ───────────────────────────────────────────────────────────────────
def latest_cycle():
    st = get(f"{BASE}/status.json", timeout=30).json()
    cyc = [c for c in st.get("cycles", []) if c.get("state") == "complete"
           and c["cycle"][11:13] in ("00", "12") and int(c.get("final_hour", 0)) >= HOURS]
    if not cyc:
        raise RuntimeError("no complete 00Z/12Z WOOF-NAM run")
    c = max(cyc, key=lambda x: x["cycle"])
    return datetime.strptime(c["cycle"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc), c["path"]


def file_url(path, init, fh):
    return f"{BASE}/{path}woof-nam.t{init:%H}z.awphys{fh:02d}.tm00.grib2"


def parse_idx(text):
    rows = []
    for ln in text.splitlines():
        p = ln.split(":")
        if len(p) > 5:
            rows.append((int(p[1]), ":" + ":".join(p[3:6]) + ":"))
    return rows


def byte_range(rows, match, k=None):
    for n, (off, key) in enumerate(rows):
        if match in key and (k is None or k == n):
            end = rows[n + 1][0] - 1 if n + 1 < len(rows) else ""
            return f"bytes={off}-{end}"
    return None


def acc_match(rows, var, fh):
    """Idx key of var's accumulation over the current 12-hour bucket (start = last multiple of 12)."""
    s = ((fh - 1) // 12) * 12
    want = f":{var}:surface:{s}-{fh} hour acc fcst"
    for _, key in rows:
        if key.startswith(want):
            return key
    return None


class Grid:
    lat = lon = None
    jj = ii = None       # crop slices for the map box
    pj = pi = None       # Philadelphia grid point


def decode(blob):
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        v = eccodes.codes_get_values(h).reshape(ny, nx)
        if Grid.lat is None:
            lat = eccodes.codes_get_array(h, "latitudes").reshape(ny, nx)
            lon = eccodes.codes_get_array(h, "longitudes").reshape(ny, nx)
            lon = np.where(lon > 180, lon - 360, lon)
            Grid.lat, Grid.lon = lat, lon
            m = (lat >= BOX[0] - 1.5) & (lat <= BOX[1] + 1.5) & (lon >= BOX[2] - 2) & (lon <= BOX[3] + 2)
            js, is_ = np.where(m)
            Grid.jj, Grid.ii = slice(js.min(), js.max() + 1), slice(is_.min(), is_.max() + 1)
            d = (lat - PHL[0]) ** 2 + ((lon - PHL[1]) * np.cos(np.radians(PHL[0]))) ** 2
            Grid.pj, Grid.pi = np.unravel_index(int(np.argmin(d)), d.shape)
    finally:
        eccodes.codes_release(h)
    return v


def fetch_hour(path, init, fh):
    """Point values at Philadelphia (+ the temperature profile every 3 h) and cropped map fields."""
    url = file_url(path, init, fh)
    rows = parse_idx(get(url + ".idx", timeout=60).text)
    want = dict(SFC)
    if fh % 3 == 0:
        want.update(MAPF)
        for p in LEVELS:
            want[f"t{p}"] = f":TMP:{p} mb:"
    if fh > 0:
        for var, k in (("APCP", "apcp"), ("WEASD", "sacc")):
            key = acc_match(rows, var, fh)
            if key:
                want[k] = key
    out, crop = {"fh": fh}, {}
    sess = requests.Session()
    for k, m in want.items():
        rng = byte_range(rows, m)
        if not rng:
            continue
        for t in range(4):
            try:
                r = sess.get(url, headers={"Range": rng}, timeout=90)
                if r.status_code in (200, 206):
                    break
            except Exception:  # noqa: BLE001
                pass
        else:
            continue
        v = decode(r.content)
        out[k] = float(v[Grid.pj, Grid.pi])
        if k in ("refc", "mslp", "t2", "snow", "ip", "zr", "rain", "apcp", "sacc"):
            crop[k] = v[Grid.jj, Grid.ii].astype(np.float32)
    return out, crop


def bucket_to_hourly(series):
    """Hourly amounts from 12-hour-bucket running totals (bucket restarts after 12, 24, ...)."""
    hr = np.zeros(len(series))
    for n, fh in enumerate(range(len(series))):
        if fh == 0 or np.isnan(series[n]):
            continue
        prev = 0.0 if (fh - 1) % 12 == 0 else series[n - 1]
        hr[n] = max(0.0, series[n] - (0.0 if np.isnan(prev) else prev))
    return hr


def ptype_code(d):
    """0 none, 1 rain, 2 snow, 3 sleet, 4 freezing rain (priority: ZR > IP > SN > RA)."""
    if d.get("zr", 0) >= 0.5:
        return 4
    if d.get("ip", 0) >= 0.5:
        return 3
    if d.get("snow", 0) >= 0.5:
        return 2
    if d.get("rain", 0) >= 0.5:
        return 1
    return 0


# ── charts ────────────────────────────────────────────────────────────────────
def _mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


PT_COL = {1: "#16a34a", 2: "#2563eb", 3: "#c026d3", 4: "#dc2626"}
PT_NAME = {1: "Rain", 2: "Snow", 3: "Sleet", 4: "Freezing rain"}


def plot_philly(init, pts, prof, path):
    plt = _mpl()
    import matplotlib.dates as mdates
    t = [init + timedelta(hours=p["fh"]) for p in pts]
    te = [x.astimezone(ET).replace(tzinfo=None) for x in t]
    f = lambda k: (np.array([p.get(k, np.nan) for p in pts]) - 273.15) * 1.8 + 32  # noqa: E731
    t2, td2 = f("t2"), f("td2")
    qpf = bucket_to_hourly(np.array([p.get("apcp", np.nan) for p in pts])) / 25.4
    swe = bucket_to_hourly(np.array([p.get("sacc", np.nan) for p in pts])) / 25.4
    snow = np.cumsum(swe * 10)
    pt = np.array([ptype_code(p) if q >= 0.005 else 0 for p, q in zip(pts, qpf)])

    fig = plt.figure(figsize=(12, 12.4), dpi=100)
    a1 = fig.add_axes([0.08, 0.63, 0.80, 0.27])
    a2 = fig.add_axes([0.08, 0.36, 0.80, 0.23], sharex=a1)
    a3 = fig.add_axes([0.08, 0.10, 0.80, 0.22], sharex=a1)

    # time-height temperature over Philadelphia
    tp = [init + timedelta(hours=fh) for fh in prof["fh"]]
    tpe = [x.astimezone(ET).replace(tzinfo=None) for x in tp]
    T = (np.array(prof["T"]).T - 273.15)  # (levels, times) in C
    lev = np.arange(-30, 21, 2)
    cf = a1.contourf(tpe, LEVELS, T, levels=lev, cmap="RdBu_r", extend="both")
    a1.contour(tpe, LEVELS, T, levels=[0], colors="k", linewidths=2.4)
    cs = a1.contour(tpe, LEVELS, T, levels=[-10, -5, 5, 10], colors="#333", linewidths=0.6, linestyles="--")
    a1.clabel(cs, fmt="%d", fontsize=7)
    a1.set_ylim(1000, 500)
    a1.set_yticks([1000, 925, 850, 700, 600, 500])
    a1.set_ylabel("Pressure (mb)")
    a1.set_title("Temperature above Philadelphia (C). Bold line = 0 C: any part of the column above it "
                 "melts snow.", fontsize=10.5, loc="left")
    cax = fig.add_axes([0.90, 0.63, 0.013, 0.27])
    fig.colorbar(cf, cax=cax).set_label("C", fontsize=9)

    a2.plot(te, t2, color="#dc2626", lw=2.2, label="Temperature")
    a2.plot(te, td2, color="#16a34a", lw=1.8, label="Dew point")
    a2.axhline(32, color="#2563eb", lw=1, ls="--")
    a2.text(te[0], 32.3, "32 F", color="#2563eb", fontsize=8)
    a2.set_ylabel("F")
    a2.legend(loc="upper left", ncol=2, fontsize=9, framealpha=0.85)
    a2.set_title("Temperature and dew point at 2 m", fontsize=10.5, loc="left")
    a2.grid(alpha=0.3)

    for code in (1, 2, 3, 4):
        m = pt == code
        if m.any():
            a3.bar(np.array(te)[m], qpf[m], width=1 / 24 * 0.9, color=PT_COL[code], label=PT_NAME[code], align="edge")
    m0 = (pt == 0) & (qpf > 0)
    if m0.any():
        a3.bar(np.array(te)[m0], qpf[m0], width=1 / 24 * 0.9, color="#9ca3af", align="edge")
    a3.set_ylabel("Liquid per hour (in)")
    a3.set_ylim(0, max(0.1, float(np.nanmax(qpf)) * 1.25))
    a3r = a3.twinx()
    a3r.plot(te, snow, color="#1e3a8a", lw=2.2, label="Snowfall total (10:1)")
    a3r.plot(te, np.cumsum(qpf), color="#6b7280", lw=1.6, ls="--", label="Liquid total")
    a3r.set_ylim(0, max(1.0, float(max(snow.max(), np.cumsum(qpf).max())) * 1.2))
    a3r.set_ylabel("Running total (in)")
    h1, l1 = a3.get_legend_handles_labels()
    h2, l2 = a3r.get_legend_handles_labels()
    a3.legend(h1 + h2, l1 + l2, loc="upper left", ncol=3, fontsize=9, framealpha=0.85)
    a3.set_title(f"Precipitation by type. 84-hour totals: {snow[-1]:.1f} in snow (10:1), "
                 f"{np.sum(qpf):.2f} in liquid", fontsize=10.5, loc="left")
    a3.grid(alpha=0.3)
    a3.xaxis.set_major_locator(mdates.HourLocator(byhour=[0, 12]))
    a3.xaxis.set_major_formatter(mdates.DateFormatter("%a\n%-I %p"))
    a3.xaxis.set_minor_locator(mdates.HourLocator(byhour=[6, 18]))
    a3.set_xlim(te[0], te[-1])
    for a in (a1, a2):
        plt.setp(a.get_xticklabels(), visible=False)
        a.grid(alpha=0.25, axis="x")
    fig.text(0.48, 0.965, "WOOF-NAM 12 km: the next 84 hours in Philadelphia", ha="center", fontsize=15, weight="bold")
    fig.text(0.48, 0.942, f"Run {init:%b} {init.day} {init:%H}Z ({init.astimezone(ET):%-I %p} ET). "
             "Times Eastern. Snowfall uses a 10:1 snow-to-liquid ratio.", ha="center", fontsize=10.5, color="#333")
    fig.text(0.08, 0.02, CREDIT, fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)
    return t2, td2, qpf, snow, pt, te


def _map_ax(fig, rect):
    import cartopy.crs as ccrs
    import cartopy.feature as cfeature
    ax = fig.add_axes(rect, projection=ccrs.LambertConformal(central_longitude=-76, central_latitude=40,
                                                             standard_parallels=(33, 45)))
    ax.set_extent([BOX[2], BOX[3], BOX[0], BOX[1]], ccrs.PlateCarree())
    ax.add_feature(cfeature.STATES.with_scale("50m"), linewidth=0.6, edgecolor="#333", facecolor="none", zorder=7)
    ax.coastlines("50m", linewidth=0.8, color="#222", zorder=7)
    ax.plot(PHL[1], PHL[0], marker="*", ms=12, mfc="#ffd400", mec="#111", transform=ccrs.PlateCarree(), zorder=9)
    return ax


def plot_frame(init, fh, c, path):
    plt = _mpl()
    import cartopy.crs as ccrs
    from matplotlib.colors import ListedColormap, BoundaryNorm
    pc = ccrs.PlateCarree()
    lat, lon = Grid.lat[Grid.jj, Grid.ii], Grid.lon[Grid.jj, Grid.ii]
    fig = plt.figure(figsize=(10, 8.6), dpi=100)
    ax = _map_ax(fig, [0.02, 0.12, 0.96, 0.78])
    lev = [10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 70]
    cmaps = {
        1: ["#b7f0b1", "#7ddc7a", "#3fbf3f", "#1e9e2a", "#0f7a1f", "#f2e33a", "#f5a623", "#e8590c", "#c92a2a", "#862e9c"],
        2: ["#cfe3ff", "#a5c8ff", "#79a9f7", "#4f86eb", "#2f63d6", "#1d47b8", "#15338f", "#0e2470", "#0a1a52", "#060f33"],
        3: ["#f3d1f7", "#e7a8ef", "#d97fe5", "#c856d6", "#a73bb8", "#86299a", "#681c7a", "#4f135c", "#3a0d44", "#25072b"],
        4: ["#ffd1d1", "#ffa3a3", "#ff7575", "#f04848", "#d62828", "#b31b1b", "#8f1212", "#6e0c0c", "#520808", "#350404"],
    }
    refc = c.get("refc")
    if refc is not None:
        code = np.zeros_like(refc, dtype=np.int8)
        code[c.get("rain", 0 * refc) >= 0.5] = 1
        code[c.get("snow", 0 * refc) >= 0.5] = 2
        code[c.get("ip", 0 * refc) >= 0.5] = 3
        code[c.get("zr", 0 * refc) >= 0.5] = 4
        code[(code == 0) & (refc >= 10)] = 1
        for k in (1, 2, 3, 4):
            z = np.where((code == k) & (refc >= 10), refc, np.nan)
            if np.isfinite(z).any():
                ax.contourf(lon, lat, z, levels=lev, cmap=ListedColormap(cmaps[k]),
                            norm=BoundaryNorm(lev, 10), transform=pc, zorder=3)
    if "mslp" in c:
        cs = ax.contour(lon, lat, c["mslp"] / 100, levels=np.arange(960, 1052, 4), colors="#111", linewidths=0.8,
                        transform=pc, zorder=5)
        ax.clabel(cs, fmt="%d", fontsize=7)
    if "t2" in c:
        ax.contour(lon, lat, c["t2"], levels=[273.15], colors="#2563eb", linewidths=1.6, linestyles="--",
                   transform=pc, zorder=6)
    v = init + timedelta(hours=fh)
    ve = v.astimezone(ET)
    fig.text(0.02, 0.955, f"WOOF-NAM simulated radar and precipitation type: {ve:%a %b} {ve.day}, {ve:%-I %p} ET",
             fontsize=13.5, weight="bold")
    fig.text(0.02, 0.928, f"Run {init:%b} {init.day} {init:%H}Z, hour {fh}. Green rain, blue snow, purple sleet, "
             "red freezing rain. Black lines: pressure (mb). Dashed blue: 32 F.", fontsize=9.5, color="#333")
    fig.text(0.02, 0.03, CREDIT, fontsize=7.8, color="#555")
    fig.savefig(path)
    plt.close(fig)


def plot_total(init, field, title, sub, levels, colors, unit, path):
    plt = _mpl()
    import cartopy.crs as ccrs
    from matplotlib.colors import ListedColormap, BoundaryNorm
    lat, lon = Grid.lat[Grid.jj, Grid.ii], Grid.lon[Grid.jj, Grid.ii]
    fig = plt.figure(figsize=(10, 8.9), dpi=100)
    ax = _map_ax(fig, [0.02, 0.15, 0.96, 0.75])
    cmap = ListedColormap(colors)
    cf = ax.contourf(lon, lat, field, levels=levels, cmap=cmap, norm=BoundaryNorm(levels, len(colors)),
                     extend="max", transform=ccrs.PlateCarree(), zorder=3)
    cax = fig.add_axes([0.12, 0.085, 0.76, 0.022])
    cb = fig.colorbar(cf, cax=cax, orientation="horizontal")
    cb.set_label(unit, fontsize=9)
    fig.text(0.02, 0.955, title, fontsize=14, weight="bold")
    fig.text(0.02, 0.928, sub, fontsize=9.5, color="#333")
    fig.text(0.02, 0.025, CREDIT, fontsize=7.8, color="#555")
    fig.savefig(path)
    plt.close(fig)


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    init, path = latest_cycle()
    log(f"WOOF-NAM run {init:%Y-%m-%d %H}Z")
    if not os.environ.get("FORCE"):
        try:
            prev = requests.get(RAW + "summary.json", timeout=30).json()
            if prev.get("run") == init.strftime("%Y-%m-%dT%HZ"):
                log("already published")
                Path("out/SKIP").write_text("")
                return
        except Exception:  # noqa: BLE001
            pass
    # first file alone so the grid is set up before threads start
    first = fetch_hour(path, init, 0)
    with ThreadPoolExecutor(6) as ex:
        res = [first] + list(ex.map(lambda fh: fetch_hour(path, init, fh), range(1, HOURS + 1)))
    pts = [r[0] for r in res]
    crops = {r[0]["fh"]: r[1] for r in res}
    log(f"fetched {len(pts)} hours")

    prof = {"fh": [], "T": []}
    for p in pts:
        if p["fh"] % 3 == 0 and all(f"t{l}" in p for l in LEVELS):
            prof["fh"].append(p["fh"])
            prof["T"].append([p[f"t{l}"] for l in LEVELS])
    t2, td2, qpf, snow, pt, te = plot_philly(init, pts, prof, OUT / "philly.png")

    # map frames every 3 hours
    for fh in range(0, HOURS + 1, 3):
        if "refc" in crops.get(fh, {}):
            plot_frame(init, fh, crops[fh], OUT / f"f{fh:02d}.png")

    # 84-hour totals from bucketed accumulations: sum the bucket end values at 12, 24, ... and the last partial bucket
    def total(k):
        tot = None
        for fh in list(range(12, HOURS + 1, 12)) + ([HOURS] if HOURS % 12 else []):
            a = crops.get(fh, {}).get(k)
            if a is None:
                continue
            tot = a.copy() if tot is None else tot + a
        return tot
    qpf_map, swe_map = total("apcp"), total("sacc")
    vt = (init + timedelta(hours=HOURS)).astimezone(ET)
    span = f"Run {init:%b} {init.day} {init:%H}Z, through {vt:%a %b} {vt.day} {vt:%-I %p} ET (84 hours)."
    if swe_map is not None:
        plot_total(init, swe_map / 25.4 * 10, "WOOF-NAM snowfall (10:1 ratio)", span + " Sleet and freezing rain not counted as snow.",
                   [0.1, 0.5, 1, 2, 3, 4, 6, 8, 10, 12, 15, 18, 24],
                   ["#dbeafe", "#bfdbfe", "#93c5fd", "#60a5fa", "#3b82f6", "#2563eb", "#1d4ed8", "#6d28d9", "#9333ea",
                    "#c026d3", "#db2777", "#e11d48"], "inches", OUT / "snow.png")
    if qpf_map is not None:
        plot_total(init, qpf_map / 25.4, "WOOF-NAM total precipitation (liquid)", span,
                   [0.01, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 2.5, 3, 4, 5],
                   ["#d9f99d", "#a3e635", "#65a30d", "#15803d", "#0e7490", "#1d4ed8", "#6d28d9", "#a21caf", "#be123c",
                    "#ea580c", "#f59e0b"], "inches", OUT / "qpf.png")

    # summary for the scheduled tasks
    periods = []
    cur = None
    for n, code in enumerate(pt):
        if code and (cur is None or cur["type"] != PT_NAME[code] or n - cur["_n"] > 1):
            if cur:
                periods.append(cur)
            cur = {"type": PT_NAME[code], "start_et": te[n].strftime("%a %b %-d %-I %p"), "_n": n, "liquid_in": 0.0}
        if code:
            cur["end_et"] = te[n].strftime("%a %b %-d %-I %p")
            cur["liquid_in"] = round(cur["liquid_in"] + float(qpf[n]), 2)
            cur["_n"] = n
    if cur:
        periods.append(cur)
    for p in periods:
        p.pop("_n", None)
    warm_nose = []
    for fh, col in zip(prof["fh"], prof["T"]):
        col = np.array(col) - 273.15
        if col[0] <= 1.0 and np.nanmax(col[(np.array(LEVELS) <= 900) & (np.array(LEVELS) >= 650)]) > 0:
            warm_nose.append((init + timedelta(hours=fh)).astimezone(ET).strftime("%a %-I %p"))
    s = {
        "model": "WOOF-NAM 12 km (Recast, CC BY 4.0)",
        "run": init.strftime("%Y-%m-%dT%HZ"),
        "hours": HOURS,
        "philadelphia": {
            "snow_10to1_in": round(float(snow[-1]), 1),
            "liquid_in": round(float(np.sum(qpf)), 2),
            "max_hourly_liquid_in": round(float(np.max(qpf)), 2),
            "temp_f_min": round(float(np.nanmin(t2)), 1), "temp_f_max": round(float(np.nanmax(t2)), 1),
            "freezing_rain_hours": int(np.sum(pt == 4)), "sleet_hours": int(np.sum(pt == 3)),
            "snow_hours": int(np.sum(pt == 2)), "rain_hours": int(np.sum(pt == 1)),
            "precip_periods": periods,
            "warm_layer_aloft_with_surface_near_freezing": warm_nose,
        },
        "frames": sorted(f.name for f in OUT.glob("f*.png")),
        "note": "WOOF-NAM, like the old NAM, tends to run wet and warm aloft in winter storms; use as one input.",
    }
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s["philadelphia"])[:800])


if __name__ == "__main__":
    main()
