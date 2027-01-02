#!/usr/bin/env python3
"""Every Philadelphia snowstorm of a foot or more since 1940, rebuilt hour by hour from ERA5 and archived radar.

  storms.py KEY        one storm -> out/storms/KEY/

For each layer, 37 hourly frames packed into one file (LAYER.bin, plus a small LAYER-s.bin for the
side-by-side view) with frame sizes in storm.json; and totals.webp, the measured snowfall.
Sources: ERA5 (Copernicus, via Google's ARCO-ERA5), NEXRAD composites (Iowa Environmental Mesonet),
station snowfall (ACIS). One-time build; js/pwa-storms.js is the player.
"""
import io
import json
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import requests

import matplotlib
matplotlib.use("Agg")
import cartopy.crs as ccrs  # noqa: E402
import cartopy.feature as cf  # noqa: E402
import matplotlib.patheffects as pe  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import BoundaryNorm, ListedColormap  # noqa: E402
from PIL import Image  # noqa: E402
from scipy.ndimage import gaussian_filter, map_coordinates  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer_build as V  # noqa: E402

#        first hour searched for the start of the snow, days measured, title
STORMS = {
    "1996": ("1996-01-06T18", ("1996-01-07", "1996-01-08"), "January 7-8, 1996"),
    "2010": ("2010-02-05T15", ("2010-02-05", "2010-02-06"), "February 5-6, 2010"),
    "2009": ("2009-12-18T21", ("2009-12-19", "2009-12-20"), "December 19-20, 2009"),
    "2016": ("2016-01-22T15", ("2016-01-22", "2016-01-23"), "January 22-23, 2016"),
    "1983": ("1983-02-10T21", ("1983-02-11", "1983-02-12"), "February 11-12, 1983"),
    # the rest of the storms of a foot or more since ERA5 begins (1940); None = find the snowiest 33 hours
    "2003": (None, ("2003-02-16", "2003-02-17"), "February 16-17, 2003"),
    "2010b": (None, ("2010-02-09", "2010-02-10"), "February 9-10, 2010"),
    "2011": (None, ("2011-01-26", "2011-01-27"), "January 26-27, 2011"),
    "1960": (None, ("1960-12-11", "1960-12-12"), "December 11-12, 1960"),
    "1979": (None, ("1979-02-18", "1979-02-19"), "February 18-19, 1979"),
    "2026": (None, ("2026-02-22", "2026-02-23"), "February 22-23, 2026"),
    "1978b": (None, ("1978-02-06", "1978-02-07"), "February 6-7, 1978"),
    "2014": (None, ("2014-01-21", "2014-01-21"), "January 21, 2014"),
    "1961": (None, ("1961-01-19", "1961-01-20"), "January 19-20, 1961"),
    "1978": (None, ("1978-01-19", "1978-01-20"), "January 19-20, 1978"),
    "1958": (None, ("1958-02-15", "1958-02-16"), "February 15-16, 1958"),
    "1966": (None, ("1966-12-24", "1966-12-25"), "December 24-25, 1966"),
    "2005": (None, ("2005-01-22", "2005-01-23"), "January 22-23, 2005"),
    "2010c": (None, ("2010-12-26", "2010-12-27"), "December 26-27, 2010"),
    "1993": (None, ("1993-03-13", "1993-03-14"), "March 13-14, 1993"),
    "2006": (None, ("2006-02-11", "2006-02-12"), "February 11-12, 2006"),
}
PHL = (39.87, -75.24)
NF = 37                                                     # 4 hours before the snow to 32 after
INK, QUIET, PAPER, OCHRE = "#1e302b", "#56645a", "#fdfbf4", "#ecc784"
LEVS = [1000, 975, 950, 925, 900, 875, 850, 825, 800, 775, 750, 700, 650, 600, 550, 500, 450, 400, 350, 300, 250]
plt.rcParams.update({"font.family": "DejaVu Sans", "figure.facecolor": PAPER, "hatch.linewidth": 0.6})
PC = ccrs.PlateCarree()
S = requests.Session()
log = lambda m: print(m, flush=True)                        # noqa: E731


class Grid:
    lats, lons = np.arange(56, 20.9, -0.25), np.arange(-118, -51.9, 0.25)
    g = {"step": 0.25}
    LAT, LON = np.meshgrid(lats, lons, indexing="ij")


T = Grid()
A0, B0 = (42.6, -80.6), (37.3, -70.2)                       # side view: Lake Erie to the open Atlantic, through Philadelphia


def era():
    import xarray as xr
    return xr.open_zarr("gs://gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3", chunks=None, storage_options={"token": "anon"}, consolidated=True)


def cut(a):
    return a.sel(latitude=slice(56, 21), longitude=slice(242, 308))


def at(a, la=PHL[0], lo=PHL[1]):
    return float(map_coordinates(a, [[(56 - la) / 0.25], [(lo + 118) / 0.25]], order=1)[0])


def hour(ds, t):
    """Everything needed for one hour."""
    sf = {"mslp": "mean_sea_level_pressure", "t2": "2m_temperature", "u10": "10m_u_component_of_wind", "v10": "10m_v_component_of_wind", "tp": "total_precipitation", "sf": "snowfall", "ps": "surface_pressure"}
    pl = {"z": "geopotential", "t": "temperature", "u": "u_component_of_wind", "v": "v_component_of_wind", "w": "vertical_velocity", "q": "specific_humidity"}
    get = lambda n, **k: cut(ds[n].sel(time=t, **k)).values.astype(np.float64)      # noqa: E731
    with ThreadPoolExecutor(6) as ex:
        a = {k: ex.submit(get, n) for k, n in sf.items()}
        b = {k: ex.submit(lambda n=n: cut(ds[n].sel(time=t).load().sel(level=LEVS)).values.astype(np.float64)) for k, n in pl.items()}
        d = {k: f.result() for k, f in {**a, **b}.items()}
    d["tp"], d["sf"] = np.maximum(d["tp"], 0) * 39.3701, np.maximum(d["sf"], 0) * 39.3701        # inches of liquid in the hour
    d["mslp"] /= 100
    d["ps"] /= 100
    return d


# ── radar ─────────────────────────────────────────────────────────────────────
RB = (-83.0, -69.0, 36.0, 44.2)                             # west, east, south, north


def radar(t):
    if t.year < 1995:
        return None
    kind = "n0q" if t >= datetime(2010, 11, 14) else "n0r"
    for k in (0, -5, 5, -10, 10):
        q = t + timedelta(minutes=k)
        base = f"https://mesonet.agron.iastate.edu/archive/data/{q:%Y/%m/%d}/GIS/uscomp/{kind}_{q:%Y%m%d%H%M}"
        try:
            r, w = S.get(base + ".png", timeout=90), S.get(base + ".wld", timeout=60)
            if r.status_code != 200 or w.status_code != 200:
                continue
            Image.MAX_IMAGE_PIXELS = None
            i = np.array(Image.open(io.BytesIO(r.content)))
            dx, _, _, dy, x0, y0 = [float(v) for v in w.text.split()]
            dbz = np.where(i == 0, np.nan, i * 0.5 - 32.5 if kind == "n0q" else i * 5.0 - 35.0)
            la, lo = y0 + dy * np.arange(i.shape[0]), x0 + dx * np.arange(i.shape[1])
            j, k2 = (la >= RB[2]) & (la <= RB[3]), (lo >= RB[0]) & (lo <= RB[1])
            return la[j], lo[k2], dbz[j][:, k2]
        except (requests.RequestException, OSError, ValueError) as e:
            log(f"  radar {q}: {str(e)[:80]}")
    return None


# ── drawing ───────────────────────────────────────────────────────────────────
WIDE = ccrs.LambertConformal(central_longitude=-82, central_latitude=40, standard_parallels=(30, 50))
NEAR = ccrs.LambertConformal(central_longitude=-75.5, central_latitude=40, standard_parallels=(37, 43))
EXT = {"wide": (WIDE, (-102, -61.5, 25, 51.5)), "near": (NEAR, (-81.8, -69.4, 36.4, 43.6)), "mid": (NEAR, (-88, -64, 31, 46.5))}
halo = [pe.withStroke(linewidth=2.6, foreground=PAPER)]


def frame(kind, title, legend, stamp, sub, foot):
    fig = plt.figure(figsize=(9, 7.9))
    fig.text(0.022, 0.977, title, fontsize=15, weight="bold", color=INK, va="top")
    fig.text(0.978, 0.977, stamp, fontsize=13, weight="bold", color=INK, va="top", ha="right")
    fig.text(0.022, 0.938, sub, fontsize=9.6, color=QUIET, va="top")
    fig.text(0.022, 0.012, "Philadelphia Weather Authority  |  " + foot, fontsize=7.4, color=QUIET)
    if kind == "side":
        return fig, fig.add_axes([0.075, 0.155, 0.865, 0.735])
    proj, ext = EXT[kind]
    ax = fig.add_axes([0.022, 0.1, 0.956, 0.8], projection=proj)
    ax.set_extent(ext, PC)
    ax.set_aspect("auto")
    ax.add_feature(cf.LAND.with_scale("50m"), facecolor="#f3f0e2", zorder=0)
    ax.add_feature(cf.OCEAN.with_scale("50m"), facecolor="#e4ebea", zorder=0)
    ax.add_feature(cf.LAKES.with_scale("50m"), facecolor="#e4ebea", edgecolor="#66746a", linewidth=0.5, zorder=3)
    ax.add_feature(cf.STATES.with_scale("50m"), edgecolor="#75827a", linewidth=0.6, zorder=3, facecolor="none")
    ax.coastlines("50m", color="#33423a", linewidth=0.9, zorder=3)
    ax.plot(PHL[1], PHL[0], "o", ms=8 if kind != "wide" else 6.5, mfc=OCHRE, mec=INK, mew=1.6, transform=PC, zorder=9)
    ax.spines["geo"].set_edgecolor("#aeb8a8")
    return fig, ax


def bar(fig, im, ticks, labels, unit, x=(0.25, 0.5)):
    cb = fig.colorbar(im, cax=fig.add_axes([x[0], 0.067, x[1], 0.016]), orientation="horizontal", ticks=ticks)
    cb.ax.set_xticklabels(labels, fontsize=8.6, color=INK)
    cb.ax.tick_params(length=0, pad=2)
    cb.outline.set_edgecolor("#aeb8a8")
    fig.text(x[0] + x[1] + 0.02, 0.075, unit, fontsize=8.8, color=INK, va="center")


def scale(cols, lv):
    cm = ListedColormap(cols[1:-1])
    cm.set_under(cols[0])
    cm.set_over(cols[-1])
    return dict(levels=lv, cmap=cm, norm=BoundaryNorm(lv, len(cols) - 2), extend="both")


def isobars(ax, d, wide=False):
    p = gaussian_filter(d["mslp"], 2)
    c = ax.contour(T.lons, T.lats, p, levels=np.arange(940, 1064, 4), colors=INK, linewidths=1.05, transform=PC, zorder=5)
    ax.clabel(c, fontsize=8.5, fmt="%d", inline_spacing=2)
    return p


def lows(ax, p, ext):
    """L on the deepest low in view."""
    m = (T.LAT > ext[2] + 1) & (T.LAT < ext[3] - 1) & (T.LON > ext[0] + 1) & (T.LON < ext[1] - 1)
    q = np.where(m, p, 9999)
    j, i = np.unravel_index(q.argmin(), q.shape)
    edge = min(abs(T.lats[j] - ext[2]), abs(T.lats[j] - ext[3]), abs(T.lons[i] - ext[0]), abs(T.lons[i] - ext[1]))
    if q.min() < 1012 and edge > 1.4:
        ax.text(T.lons[i], T.lats[j], "L", fontsize=25, weight="bold", color="#b4322b", ha="center", va="center", transform=PC, zorder=10, path_effects=halo)
        ax.text(T.lons[i], T.lats[j] - (ext[3] - ext[2]) * 0.035, f"{p[j, i]:.0f}", fontsize=10.5, weight="bold", color="#b4322b", ha="center", va="center", transform=PC, zorder=10, path_effects=halo)


def barbs(ax, u, v, n, size=5.2):
    k = 1.94384
    ax.barbs(T.lons[::n], T.lats[::n], u[::n, ::n] * k, v[::n, ::n] * k, length=size, linewidth=0.55, color="#33423a", transform=PC, zorder=6)


SNOW = ["#d6e6f3", "#b3d0e8", "#87b3d9", "#5c92c6", "#3b6eae", "#2c4a91", "#3a2f7a", "#5a2371"]
WET = ["#d9ecd2", "#b4d9a8", "#83bf7c", "#4e9f58", "#2c7d45", "#dcb93c", "#d98032", "#b93a2c"]
ERA = "Data: ERA5 (Copernicus Climate Change Service)."


def draw(name, d, t, stamp, tag, foot_extra=""):
    if name in ("radar", "surface"):
        kind = "near" if name == "radar" else "mid"
        frac = gaussian_filter(d["sf"], 1) / np.maximum(gaussian_filter(d["tp"], 1), 1e-5)
        cold = np.where(d["tp"] > 0.002, frac, np.where(gaussian_filter(d["t2"], 1) < 274.2, 1.0, 0.0))
        real = d.get("radar")
        if name == "radar":
            title = "Radar" if real is not None else "Radar estimate"
            sub = "Blue: snow. Green to red: rain. Darker is heavier. Lines: sea-level pressure (mb)"
            foot = ("Radar: NEXRAD composite, Iowa Environmental Mesonet, colored with ERA5 temperatures. " if real is not None else "No national radar archive reaches back this far, so this is ERA5 hourly precipitation. ") + ("" if real is None else "Pressure: ERA5.")
        else:
            title, sub, foot = "Surface map", "Shading: rain and snow falling this hour. Lines: sea-level pressure (mb). Barbs: wind (knots)", ERA
        fig, ax = frame(kind, title, None, stamp, tag + sub, foot)
        if name == "radar" and real is not None:
            la, lo, z = real
            z = gaussian_filter(np.where(np.isfinite(z), z, -20), 0.8)
            jj, ii = np.meshgrid((56 - la) / 0.25, (lo + 118) / 0.25, indexing="ij")
            c = map_coordinates(cold, [jj, ii], order=1)
            lv, X, Y = [5, 12, 18, 24, 30, 35, 40, 47], lo, la
        else:
            z = 10 * np.log10(np.maximum(200 * np.maximum(d["tp"] * 25.4, 1e-4) ** 1.6, 1e-3))
            c, X, Y = cold, T.lons, T.lats
            lv = [5, 12, 18, 24, 28, 32, 36, 41]
            from scipy.ndimage import zoom
            c, z = zoom(c, 5, order=1, grid_mode=False), zoom(z, 5, order=1, grid_mode=False)
            X, Y = np.linspace(T.lons[0], T.lons[-1], c.shape[1]), np.linspace(T.lats[0], T.lats[-1], c.shape[0])
        for cols, m in ((WET, c < 0.5), (SNOW, c >= 0.5)):
            zz = np.where(m & (z >= lv[0]), z, np.nan)
            ax.pcolormesh(X, Y, zz, cmap=ListedColormap(cols), norm=BoundaryNorm(lv + [80], 8), transform=PC, zorder=2, shading="nearest", rasterized=True)
        p = isobars(ax, d)
        if name == "surface":
            barbs(ax, d["u10"], d["v10"], 9)
        lows(ax, p, EXT[kind][1])
        for x, cols, w in ((0.2, SNOW, "Snow"), (0.6, WET, "Rain")):
            a = fig.add_axes([x, 0.067, 0.24, 0.016])
            a.imshow([range(8)], cmap=ListedColormap(cols), aspect="auto")
            a.axis("off")
            fig.text(x - 0.012, 0.075, w, fontsize=9.5, weight="bold", color=INK, ha="right", va="center")
            fig.text(x, 0.052, "light", fontsize=8, color=QUIET, va="center")
            fig.text(x + 0.24, 0.052, "heavy", fontsize=8, color=QUIET, va="center", ha="right")
        return fig
    k = {p: i for i, p in enumerate(LEVS)}
    if name == "h500":
        fig, ax = frame("wide", "500 mb: the trough", None, stamp, tag + "Shading: spin (vorticity). Lines: height of the 500 mb surface (dam). Barbs: wind (knots)", ERA)
        vo = gaussian_filter(V.abs_vort(d["u"][k[500]], d["v"][k[500]], T) * 1e5, 1.5)
        im = ax.contourf(T.lons, T.lats, vo, transform=PC, zorder=1, **{**scale(["#f3f0e2", "#f7e6b8", "#f2cd84", "#e9ab58", "#dc8440", "#c65b34", "#a53a35", "#7a2440", "#4c1846"], [14, 17, 20, 24, 28, 34, 40, 48])})
        c = ax.contour(T.lons, T.lats, gaussian_filter(d["z"][k[500]] / 98.0665, 2), levels=np.arange(480, 600, 6), colors=INK, linewidths=1.2, transform=PC, zorder=5)
        ax.clabel(c, fontsize=8.5, fmt="%d")
        barbs(ax, d["u"][k[500]], d["v"][k[500]], 14)
        bar(fig, im, [14, 20, 28, 40], ["14", "20", "28", "40"], "vorticity")
        return fig
    if name == "jet":
        fig, ax = frame("wide", "250 mb: the jet stream", None, stamp, tag + "Shading: wind speed (knots). Lines: height of the 250 mb surface (dam)", ERA)
        s = np.hypot(d["u"][k[250]], d["v"][k[250]]) * 1.94384
        im = ax.contourf(T.lons, T.lats, gaussian_filter(s, 1), transform=PC, zorder=1, **scale(["#f3f0e2", "#dfe9d2", "#b9d8bd", "#86bfa6", "#4f9f93", "#2c7a80", "#25557a", "#33356f", "#4d1d5c"], [70, 90, 110, 130, 150, 170, 185, 200]))
        c = ax.contour(T.lons, T.lats, gaussian_filter(d["z"][k[250]] / 98.0665, 2), levels=np.arange(900, 1120, 12), colors=INK, linewidths=1.1, transform=PC, zorder=5)
        ax.clabel(c, fontsize=8.5, fmt="%d")
        barbs(ax, d["u"][k[250]], d["v"][k[250]], 14)
        bar(fig, im, [70, 110, 150, 185], ["70", "110", "150", "185"], "knots")
        return fig
    up = gaussian_filter(-d["w"][k[700]] * 10, 1)             # microbar/s, up positive
    if name == "qg":
        fig, ax = frame("mid", "QG forcing at 700 mb", None, stamp, tag + "Red: the large-scale pattern forces air up. Blue: down. Green lines: air actually rising. Gray: 700 mb heights (dam)", ERA)
        q = V.qvec_forcing(d["z"][k[700]] / 9.80665, d["t"][k[700]], T)
        im = ax.contourf(T.lons, T.lats, q, transform=PC, zorder=1, **scale(["#2a4d8f", "#5c86bd", "#9fbfdc", "#dbe6ea", "#f3f0e2", "#f7ddc4", "#efb086", "#da7750", "#b0402f", "#742035"], [-24, -14, -7, -2.5, 2.5, 7, 14, 24, 40]))
        ax.contour(T.lons, T.lats, gaussian_filter(d["z"][k[700]] / 98.0665, 2), levels=np.arange(240, 340, 3), colors="#6d7a71", linewidths=0.9, transform=PC, zorder=4)
        ax.contour(T.lons, T.lats, up, levels=[5, 10, 20, 35, 50], colors="#17663a", linewidths=[1, 1.4, 1.9, 2.3, 2.7], transform=PC, zorder=5)
        bar(fig, im, [-14, -2.5, 2.5, 14, 40], ["-14", "-2.5", "+2.5", "+14", "+40"], "forcing")
        return fig
    if name == "bands":
        fig, ax = frame("near", "Snow bands: frontogenesis", None, stamp, tag + "Purple: air masses squeezed together, 700 to 850 mb. Green lines: rising air at 700 mb. Blue: 850 mb freezing line", ERA)
        f = np.mean([V.frontogenesis(d["t"][k[p]], d["u"][k[p]], d["v"][k[p]], T, p * 100.0) for p in (700, 750, 800, 850)], 0)
        im = ax.contourf(T.lons, T.lats, f, transform=PC, zorder=1, **scale(["#f3f0e2", "#f3dbe6", "#e7b3cf", "#d685b4", "#bf5899", "#97357f", "#6a1f64", "#3f1045"], [1, 2, 3.5, 5, 7, 10, 14]))
        ax.contour(T.lons, T.lats, up, levels=[5, 10, 20, 35, 50, 70], colors="#17663a", linewidths=[1, 1.4, 1.9, 2.3, 2.7, 3], transform=PC, zorder=5)
        ax.contour(T.lons, T.lats, gaussian_filter(d["t"][k[850]] - 273.15, 1.5), levels=[0], colors="#1f5fa8", linewidths=2, transform=PC, zorder=5)
        u, v = (np.mean([d[c][k[p]] for p in (850, 800, 750)], 0) for c in "uv")
        barbs(ax, u, v, 5)
        bar(fig, im, [1, 3.5, 7, 14], ["1", "3.5", "7", "14"], "K/100 km/3 h")
        return fig
    # side view
    n = 121
    la, lo = np.linspace(A0[0], B0[0], n), np.linspace(A0[1], B0[1], n)
    j, i = (56 - la) / 0.25, (lo + 118) / 0.25
    lev = [p for p in LEVS if p >= 300]
    sec = lambda a: np.stack([map_coordinates(a[k[p]], [j, i], order=1) for p in lev])      # noqa: E731
    fg = np.stack([map_coordinates(V.frontogenesis(d["t"][k[p]], d["u"][k[p]], d["v"][k[p]], T, p * 100.0), [j, i], order=1) for p in lev])
    tc, w, q = sec(d["t"]) - 273.15, sec(np.stack([gaussian_filter(x, 0.8) for x in d["w"]])) * -10, sec(d["q"])
    P = np.array(lev, float)[:, None]
    rh = 100 * q * P / (0.622 + 0.378 * q) / (6.112 * np.exp(17.67 * tc / (tc + 243.5)))
    ps = map_coordinates(d["ps"], [j, i], order=1)
    fig, ax = frame("side", "Side view: Lake Erie to the Atlantic", None, stamp, tag + "Purple: frontogenesis. Green lines: rising air. Gray: moist air (cloud). Blue: freezing line. Dotted: snow-growth zone", ERA)
    x = np.linspace(0, 1, n)
    ax.set_facecolor("#fffefa")
    ax.contourf(x, lev, rh, levels=[85, 95, 200], colors=["#eceee8", "#dde2dc"], zorder=1)
    sc = scale(["#f3f0e2", "#f3dbe6", "#e7b3cf", "#d685b4", "#bf5899", "#97357f", "#6a1f64", "#3f1045"], [1, 2, 3.5, 5, 7, 10, 14])
    sc["extend"] = "max"
    sc["cmap"], sc["norm"] = ListedColormap(["#f3dbe6", "#e7b3cf", "#d685b4", "#bf5899", "#97357f", "#6a1f64"]), BoundaryNorm(sc["levels"], 6)
    sc["cmap"].set_over("#3f1045")
    im = ax.contourf(x, lev, fg, zorder=2, **sc)
    ax.contour(x, lev, w, levels=[5, 10, 20, 35, 50, 70], colors="#17663a", linewidths=[1, 1.4, 1.9, 2.3, 2.7, 3], zorder=4)
    ax.contour(x, lev, tc, levels=[-18, -12], colors="#6b4fa0", linewidths=1.3, linestyles=":", zorder=4)
    ax.contour(x, lev, tc, levels=[0], colors="#1f5fa8", linewidths=2.2, zorder=5)
    ax.fill_between(x, np.minimum(ps, 1025), 1025, color="#8d7350", zorder=6)
    ax.set_ylim(1025, 300)
    ax.set_xlim(0, 1)
    hts = [(2, 942), (5, 843), (10, 697), (15, 572), (20, 466), (25, 376)]
    ax.set_yticks([p for _, p in hts], [f"{h},000 ft" for h, _ in hts], fontsize=8.6, color=INK)
    fx = float(np.argmin((la - PHL[0]) ** 2 + (lo - PHL[1]) ** 2) / (n - 1))
    ax.axvline(fx, color=INK, lw=1, ls=(0, (4, 4)), zorder=5, alpha=0.6)
    ax.plot(fx, 1.0, "o", ms=9, mfc=OCHRE, mec=INK, mew=1.6, transform=ax.get_xaxis_transform(), clip_on=False, zorder=10)
    ax.set_xticks([0.0, fx, 1.0], ["Lake Erie", "Philadelphia", "Atlantic"], fontsize=10, weight="bold", color=INK)
    ax.get_xticklabels()[0].set_ha("left")
    ax.get_xticklabels()[-1].set_ha("right")
    ax.plot(fx, 0.0, "o", ms=9, mfc=OCHRE, mec=INK, mew=1.6, transform=ax.get_xaxis_transform(), clip_on=False, zorder=10)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_color("#aeb8a8")
    bar(fig, im, [1, 3.5, 7, 14], ["1", "3.5", "7", "14"], "K/100 km/3 h")
    return fig


LAYERS = ["radar", "surface", "h500", "qg", "bands", "side", "jet"]


def webp(fig):
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=110)
    plt.close(fig)
    im = Image.open(b).convert("RGB")
    big, small = io.BytesIO(), io.BytesIO()
    im.save(big, "WEBP", quality=80, method=5)
    im.resize((int(im.width * 0.5), int(im.height * 0.5)), Image.LANCZOS).save(small, "WEBP", quality=74, method=5)
    return big.getvalue(), small.getvalue()


def stations(key, days):
    """What people measured: station snowfall over the storm, from ACIS."""
    d0, d1 = datetime.fromisoformat(days[0]), datetime.fromisoformat(days[1])
    r = S.post("https://data.rcc-acis.org/MultiStnData", json={"bbox": [-80.5, 37.0, -71.0, 43.0], "sdate": days[0], "edate": f"{d1 + timedelta(days=1):%Y-%m-%d}", "meta": "name,ll,sids", "elems": [{"name": "snow"}]}, timeout=180).json()["data"]
    pts = []
    for s in r:
        v, miss = 0.0, 0
        for x in s["data"]:
            q = str(x[0])
            if q == "M":
                miss += 1
            elif q in ("T", "S"):
                pass
            else:
                try:
                    v += float(q.rstrip("A"))
                except ValueError:
                    miss += 1
        if miss == 0 and "ll" in s["meta"]:
            pts.append((*s["meta"]["ll"], v, s["meta"]["name"]))
    P = np.array([p[:3] for p in pts])
    # drop readings far out of line with their neighbours
    keep = []
    for a in P:
        dd = np.hypot((P[:, 0] - a[0]) * 0.77, P[:, 1] - a[1])
        nb = np.sort(dd)[1:9]
        med = np.median(P[np.isin(dd, nb), 2])
        keep.append(abs(a[2] - med) < max(7, 0.55 * med))
    names = [p[3] for p, k in zip(pts, keep) if k]
    P = P[np.array(keep)]
    log(f"{key}: {len(P)} stations")
    return P, names


def totals(key, days, out):
    P, names = stations(key, days)
    gx, gy = np.meshgrid(np.arange(-80.2, -71.2, 0.05), np.arange(37.2, 42.9, 0.05))
    num = den = 0
    for lo, la, v in P:
        w = np.exp(-(((gx - lo) * 0.77) ** 2 + (gy - la) ** 2) / (2 * 0.16 ** 2))
        num, den = num + w * v, den + w
    g = np.where(den > 0.03, num / np.maximum(den, 1e-6), np.nan)
    fig = plt.figure(figsize=(9, 7.9))
    # sorted nearest first, so the city's own neighbours win the space
    fig.text(0.022, 0.977, f"Measured snowfall: {STORMS[key][2]}", fontsize=15, weight="bold", color=INK, va="top")
    fig.text(0.022, 0.938, f"Inches, from {len(P)} weather stations. Shading fills in between them.", fontsize=9.6, color=QUIET, va="top")
    fig.text(0.022, 0.012, "Philadelphia Weather Authority  |  Data: National Weather Service and cooperative observers (ACIS).", fontsize=7.4, color=QUIET)
    ax = fig.add_axes([0.022, 0.1, 0.956, 0.8], projection=NEAR)
    ax.set_extent((-79.2, -72.4, 37.9, 42.3), PC)
    ax.set_aspect("auto")
    ax.add_feature(cf.LAND.with_scale("50m"), facecolor="#f3f0e2", zorder=0)
    lv = [1, 4, 8, 12, 16, 20, 25, 30]
    im = ax.contourf(gx, gy, g, transform=PC, zorder=1, **scale(["#f3f0e2", "#dfe9ee", "#bdd5e6", "#93b8d8", "#6594c4", "#406dab", "#38478c", "#4b2b76", "#6b1f5e"], lv))
    ax.add_feature(cf.OCEAN.with_scale("50m"), facecolor="#e4ebea", zorder=2)
    ax.add_feature(cf.LAKES.with_scale("50m"), facecolor="#e4ebea", edgecolor="#66746a", linewidth=0.5, zorder=3)
    ax.add_feature(cf.STATES.with_scale("50m"), edgecolor="#4c5a50", linewidth=0.8, zorder=3, facecolor="none")
    ax.coastlines("50m", color="#33423a", linewidth=1, zorder=3)
    used = []
    for lo, la, v in sorted(P.tolist(), key=lambda p: (p[0] - PHL[1]) ** 2 + (p[1] - PHL[0]) ** 2):
        if not (-79.0 < lo < -72.6 and 38.05 < la < 42.15) or any(abs(lo - a) < 0.44 and abs(la - b) < 0.24 for a, b in used):
            continue
        near = abs(lo - PHL[1]) < 0.05 and abs(la - PHL[0]) < 0.05
        if not near and -0.44 < lo - PHL[1] < 0.95 and abs(la - PHL[0]) < 0.24:
            continue
        used.append((lo, la))
        if not near:
            ax.text(lo, la, f"{v:.0f}", fontsize=10, color=INK, weight="bold", ha="center", va="center", transform=PC, zorder=6, path_effects=halo)
    ax.spines["geo"].set_edgecolor("#aeb8a8")
    ax.plot(PHL[1], PHL[0], "o", ms=9, mfc=OCHRE, mec=INK, mew=1.6, transform=PC, zorder=9)
    ax.text(PHL[1] + 0.09, PHL[0] - 0.02, f"{OFFICIAL[key]:.1f}", fontsize=14, weight="bold", color="#8c1d18", ha="left", va="center", transform=PC, zorder=10, path_effects=halo)
    bar(fig, im, lv, [str(v) for v in lv], "inches")
    big, _ = webp(fig)
    (out / "totals.webp").write_bytes(big)
    o = P[:, 2].argsort()[::-1][:6]
    return {"stations": len(P), "top": [[names[i], round(float(P[i, 2]), 1)] for i in o]}


OFFICIAL = {"1996": 30.7, "2010": 28.5, "2009": 23.2, "2016": 22.4, "1983": 21.3, "2003": 18.7, "2010b": 15.8, "2011": 15.1, "1960": 14.6, "1979": 14.3, "2026": 14.0,
            "1978b": 13.6, "2014": 13.5, "1961": 13.2, "1978": 13.2, "1958": 13.0, "1966": 12.7, "2005": 12.6, "2010c": 12.4, "1993": 12.0, "2006": 12.0}


def main(key):
    t0 = time.time()
    first, days, title = STORMS[key]
    out = Path("out/storms") / key
    out.mkdir(parents=True, exist_ok=True)
    ds = era()
    # when the snow began here, in ERA5
    a = datetime.fromisoformat(first + ":00") if first else datetime.fromisoformat(days[0]) - timedelta(hours=12)
    s = ds["snowfall"].sel(time=slice(a, a + timedelta(hours=60) if first else datetime.fromisoformat(days[1]) + timedelta(hours=34)))
    sn = np.array([at(np.maximum(cut(s.isel(time=i)).values, 0) * 39.3701) for i in range(s.sizes["time"])])
    if not np.isfinite(sn).all() or sn.sum() < 0.1:
        sys.exit(f"{key}: ERA5 has no usable snow here: {np.round(sn, 2)}")
    if first:
        i0 = next(i for i in range(len(sn)) if sn[i] >= 0.01 and sn[i:i + 3].min() >= 0.005)
    else:
        w = int(np.argmax([sn[i:i + 33].sum() for i in range(max(1, len(sn) - 20))]))
        i0 = next(i for i in range(w, len(sn)) if sn[i] >= 0.01)
    on = a + timedelta(hours=i0)
    log(f"{key}: snow starts {on}Z; hourly liquid {np.round(sn[max(0, i0 - 3):i0 + 40], 2)}")
    start = on - timedelta(hours=4)
    off = 5
    packs = {(n, z): [] for n in LAYERS for z in ("", "-s")}
    facts, times = [], []
    for f in range(NF):
        t = start + timedelta(hours=f)
        d = hour(ds, t)
        r = radar(t)
        if r is not None:
            d["radar"] = r
        loc = t - timedelta(hours=off)
        h12 = loc.hour % 12 or 12
        stamp = f"{loc:%a %b} {loc.day}, {loc.year}, {h12} {'AM' if loc.hour < 12 else 'PM'}"
        times.append({"t": f"{t:%Y-%m-%dT%HZ}", "label": f"{loc:%a %b} {loc.day}, {h12} {'AM' if loc.hour < 12 else 'PM'}", "hour": f - 4})
        for n in LAYERS:
            for z, b in zip(("", "-s"), webp(draw(n, d, t, stamp, ""))):
                packs[(n, z)].append(b)
        p = gaussian_filter(d["mslp"], 1)
        m = (T.LAT > 32) & (T.LAT < 45) & (T.LON > -82) & (T.LON < -62)
        q = np.where(m, p, 9999)
        j, i = np.unravel_index(q.argmin(), q.shape)
        k5, k25, k7 = LEVS.index(500), LEVS.index(250), LEVS.index(700)
        box = (abs(T.LAT - PHL[0]) < 1) & (abs(T.LON - PHL[1]) < 1.2)
        fg = np.max([V.frontogenesis(d["t"][LEVS.index(c)], d["u"][LEVS.index(c)], d["v"][LEVS.index(c)], T, c * 100.0) for c in (700, 800, 850)], 0)
        facts.append({"t": times[-1]["t"], "low": round(float(p[j, i])), "low_at": [float(T.lats[j]), float(T.lons[i])], "phl_t2": round((at(d["t2"]) - 273.15) * 1.8 + 32), "phl_wind": round(float(np.hypot(at(d["u10"]), at(d["v10"])) * 2.237)),
                      "phl_liq": round(at(d["tp"]), 3), "phl_snow_liq": round(at(d["sf"]), 3), "phl_t850": round(at(d["t"][LEVS.index(850)]) - 273.15, 1), "lift700": round(float((-d["w"][k7] * 10)[box].max())), "fg": round(float(fg[box].max()), 1),
                      "qg700": round(float(V.qvec_forcing(d["z"][k7] / 9.80665, d["t"][k7], T)[box].max()), 1), "jet": round(float(np.hypot(d["u"][k25], d["v"][k25])[(T.LAT > 28) & (T.LON > -95)].max() * 1.944)),
                      "u850_east": round(float((-d["u"][LEVS.index(850)])[(abs(T.LAT - 39.9) < 1.5) & (T.LON > -76) & (T.LON < -71)].max() * 1.944)),
                      "z500_min": round(float((d["z"][k5] / 98.0665)[(T.LAT > 30) & (T.LAT < 44) & (T.LON > -92) & (T.LON < -66)].min()))})
        if f % 6 == 0:
            log(f"  frame {f} {t} {time.time() - t0:.0f} s, radar {'yes' if r is not None else 'no'}")
    size = {}
    for (n, z), fr in packs.items():
        (out / f"{n}{z}.bin").write_bytes(b"".join(fr))
        size[n + z] = [len(b) for b in fr]
    J = {"key": key, "title": title, "official": OFFICIAL[key], "times": times, "layers": LAYERS, "sizes": size, "radar": start.year >= 1995, "totals": totals(key, days, out), "facts": facts}
    (out / "storm.json").write_text(json.dumps(J, separators=(",", ":")))
    log(f"{key}: done, {sum(f.stat().st_size for f in out.iterdir()) / 1e6:.0f} MB, {time.time() - t0:.0f} s")
    log(json.dumps(J["totals"]))
    for x in facts[::3]:
        log(json.dumps(x))


if __name__ == "__main__":
    main(sys.argv[1])
