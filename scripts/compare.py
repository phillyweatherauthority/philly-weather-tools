#!/usr/bin/env python3
"""Storm against storm: every snowstorm drawn with the same fields, map edges, contours and colors, and
lined up by stage of development.

  compare.py KEY     e.g. 1996 (ERA5), or 2016h (the same storm from the HRRR archive) -> out/compare/KEY/

Six maps an hour: surface pressure and 850 mb temperature, 500 mb heights and vorticity, 700 mb frontogenesis,
850-500 mb QG forcing, 250 mb jet, and measured snow so far. storm.json holds the track of the low and the three
hours two storms can be lined up by. The player is pwa-compare.js. A forecast model can be added as another source.
"""
import json
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from scipy.ndimage import binary_erosion, gaussian_filter, map_coordinates, minimum_filter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import storms as S  # noqa: E402
import viewer_build as V  # noqa: E402
from storm_list import STORMS as MORE  # noqa: E402

for _k, (_a, _b, _v, _t) in MORE.items():
    S.STORMS[_k], S.OFFICIAL[_k] = (None, (_a, _b), _t), _v

warnings.filterwarnings("ignore")
PC, PHL, INK, log = S.PC, S.PHL, S.INK, S.log
LAYER = [850, 800, 750, 700, 650, 600, 550, 500]
LAYERS = ["sfc", "h500", "fgen", "qg", "jet", "snow"]
KNOT = 1.94384


class Grid:
    def __init__(self, n, s, w, e, step):
        self.lats, self.lons = np.arange(n, s - step / 2, -step), np.arange(w, e + step / 2, step)
        self.g = {"step": step}
        self.LAT, self.LON = np.meshgrid(self.lats, self.lons, indexing="ij")

    def at(self, a, la, lo):
        st = self.g["step"]
        return map_coordinates(a, [np.atleast_1d((self.lats[0] - la) / st), np.atleast_1d((lo - self.lons[0]) / st)], order=1, cval=np.nan)


def smooth(a, deg, G):
    """Gaussian smoothing by distance in degrees that ignores blank areas."""
    s, m = deg / G.g["step"], np.isfinite(a)
    if m.all():
        return gaussian_filter(a, s)
    w = gaussian_filter(m.astype(float), s)
    return np.where(m, gaussian_filter(np.where(m, a, 0), s) / np.maximum(w, 1e-6), np.nan)


# ── sources ───────────────────────────────────────────────────────────────────
class Era:
    G = Grid(56, 21, -118, -52, 0.25)
    C, fine = G, None
    foot = "Data: ERA5 (Copernicus Climate Change Service), about a 20-mile grid."

    def __init__(self):
        self.ds = S.era()

    def sf(self, n, t):
        return S.cut(self.ds[n].sel(time=t)).values.astype(np.float64)

    def hour(self, t):
        names = {"z": "geopotential", "t": "temperature", "u": "u_component_of_wind", "v": "v_component_of_wind", "w": "vertical_velocity"}
        lv = [*LAYER, 250]
        with ThreadPoolExecutor(6) as ex:
            p = ex.submit(self.sf, "mean_sea_level_pressure", t)
            f = {k: ex.submit(lambda n=n: S.cut(self.ds[n].sel(time=t).load().sel(level=lv)).values.astype(np.float64)) for k, n in names.items()}
            d = {k: {q: x.result()[i] for i, q in enumerate(lv)} for k, x in f.items()}
            d["mslp"] = p.result() / 100
        d["z"] = {q: a / 9.80665 for q, a in d["z"].items()}
        return d


class Hrrr:
    G, C = Grid(52, 24, -103, -60, 0.05), Grid(52, 24, -103, -60, 0.25)
    foot = "Data: HRRR analysis (NOAA), about a 2-mile grid; rising air from its 1-hour forecast. Blank: outside the HRRR map."
    fg_smooth = 0.2
    B = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.{0:%Y%m%d}/conus/hrrr.t{0:%H}z.wrf{1}.grib2"

    def __init__(self):
        r, rad = 6371229.0, np.radians
        n, lat1 = np.sin(rad(38.5)), 21.138123
        rho = lambda la: r * np.cos(rad(38.5)) / n * (np.tan(np.pi / 4 + rad(38.5) / 2) / np.tan(np.pi / 4 + rad(la) / 2)) ** n      # noqa: E731
        xy = lambda la, lo: (rho(la) * np.sin(n * rad(lo + 97.5)), -rho(la) * np.cos(n * rad(lo + 97.5)))      # noqa: E731
        x0, y0 = xy(lat1, -122.719528)
        x, y = xy(self.G.LAT, self.G.LON)
        self.ij = [(y - y0) / 3000, (x - x0) / 3000]
        self.a = n * rad(self.G.LON + 97.5)
        m = np.isfinite(self.put(np.zeros((1059, 1799))))
        self.ok = lambda deg: binary_erosion(m, iterations=int(deg / 0.05), border_value=1)

    def put(self, a):
        return map_coordinates(a, self.ij, order=1, cval=np.nan)

    def msgs(self, t, kind, want):
        """{name: field on G} for the GRIB messages asked for, read by byte range."""
        import eccodes as ec
        u = self.B.format(t, kind)
        for n in range(5):
            try:
                r = S.S.get(u + ".idx", timeout=60)
                if r.status_code in (200, 404):
                    break
            except S.requests.RequestException as e:
                log(f"  retry index: {str(e)[:60]}")
            time.sleep(3 * n + 2)
        else:
            raise RuntimeError(f"no answer for {u}")
        if r.status_code != 200:
            return None
        L = [x.split(":") for x in r.text.strip().split("\n")]
        pos = sorted({int(x[1]) for x in L})
        todo = {}
        for x in L:
            k = f"{x[3]}:{x[4]}"
            if k in want and k not in todo:
                i = pos.index(int(x[1]))
                todo[k] = (pos[i], pos[i + 1] - 1 if i + 1 < len(pos) else "")

        def one(it):
            k, (a, b) = it
            for n in range(5):
                try:
                    q = S.requests.get(u, headers={"Range": f"bytes={a}-{b}"}, timeout=120)
                    if q.status_code == 206:
                        h = ec.codes_new_from_message(q.content)
                        v = ec.codes_get_values(h).reshape(1059, 1799)
                        ec.codes_release(h)
                        return k, self.put(v)
                except (S.requests.RequestException, ec.CodesInternalError) as e:
                    log(f"  retry {k}: {str(e)[:60]}")
                time.sleep(2 * n + 1)
            raise RuntimeError(f"{u} {k}")
        with ThreadPoolExecutor(6) as ex:
            return dict(ex.map(one, todo.items()))

    def wind(self, u, v):
        return np.cos(self.a) * u + np.sin(self.a) * v, -np.sin(self.a) * u + np.cos(self.a) * v

    def hour(self, t):
        want = {f"{n}:{p} mb" for p in LAYER for n in ("HGT", "TMP")} | {f"{n}:{p} mb" for p in (850, 700, 500, 250) for n in ("UGRD", "VGRD")} | {"HGT:250 mb", "MSLMA:mean sea level", "PRMSL:mean sea level"}
        m = self.msgs(t, "prsf00", want)
        if m is None:
            raise RuntimeError(f"no HRRR for {t}")
        if not any("MSL" in k for k in m):
            m.update(self.msgs(t, "sfcf00", want) or self.msgs(t - timedelta(hours=1), "sfcf01", want))
        # the analysis itself has almost no vertical motion yet, so that comes from the one-hour forecast for the same time
        lift = self.msgs(t - timedelta(hours=1), "prsf01", {"VVEL:700 mb"}) or {"VVEL:700 mb": np.full(self.G.LAT.shape, np.nan)}
        d = {"z": {}, "t": {}, "u": {}, "v": {}, "w": {700: lift["VVEL:700 mb"]}, "mslp": m.get("MSLMA:mean sea level", m.get("PRMSL:mean sea level")) / 100}
        for p in (*LAYER, 250):
            d["z"][p], d["t"][p] = m[f"HGT:{p} mb"], m.get(f"TMP:{p} mb")
            if f"UGRD:{p} mb" in m:
                d["u"][p], d["v"][p] = self.wind(m[f"UGRD:{p} mb"], m[f"VGRD:{p} mb"])
        return d


# ── the life of the storm ─────────────────────────────────────────────────────
def km(a, b):
    la1, lo1, la2, lo2 = map(np.radians, (*a[:2], *b[:2]))
    return 6371 * 2 * np.arcsin(np.sqrt(np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2))


def life(src, key):
    """Hourly snow here and the track of the coastal low, both from ERA5; and the three hours to line storms up by."""
    first, days, _ = S.STORMS[key]
    G, d0 = src.G, datetime.fromisoformat(days[0])
    a, b = d0 - timedelta(hours=36), datetime.fromisoformat(days[1]) + timedelta(hours=72)
    T = [a + timedelta(hours=i) for i in range(int((b - a).total_seconds() // 3600))]
    with ThreadPoolExecutor(8) as ex:
        P = list(ex.map(lambda t: gaussian_filter(src.sf("mean_sea_level_pressure", t) / 100, 1), T))
        sn = np.maximum(np.stack(list(ex.map(lambda t: src.sf("snowfall", t), T))), 0) * 39.3701
    sn[~np.isfinite(sn)] = 0
    here = np.array([float(G.at(x, *PHL)[0]) for x in sn])
    seen = here * np.array([d0 - timedelta(hours=6) <= t <= d0 + timedelta(hours=102) and t <= b - timedelta(hours=36) for t in T])
    low = min(0.01, 0.1 * seen.max())
    w = int(np.argmax([seen[i:i + 33].sum() for i in range(len(T) - 33)]))
    on = next(i for i in range(w, len(T)) if seen[i] >= low and seen[i:i + 3].min() >= low / 2)
    heavy = on + int(np.argmax(np.convolve(here[on:on + 33], np.ones(3) / 3, "same")))
    mins = []
    for p in P:
        m = (p == minimum_filter(p, size=13)) & (G.LAT > 26) & (G.LAT < 48) & (G.LON > -92) & (G.LON < -55)
        mins.append([(float(G.lats[j]), float(G.lons[i]), float(p[j, i])) for j, i in np.argwhere(m)])
    near = [c for c in mins[heavy] if 31 < c[0] < 42 and -79.5 < c[1] < -66]
    if not near:                                            # an inland or far-off low: the deepest one within reach
        near = [c for c in mins[heavy] if km(PHL, c) < 1300]
    tr = {heavy: min(near, key=lambda c: c[2] + km(PHL, c) / 100)} if near else {heavy: (*PHL, float(G.at(P[heavy], *PHL)[0]))}
    for way in (-1, 1):
        i, gap = heavy, 0
        while 0 <= i + way < len(T) and gap < 3:
            i += way
            last = tr[i - way * (gap + 1)]
            c = [c for c in mins[i] if km(c, last) < 230 + 90 * gap]
            if c:
                tr[i], gap = min(c, key=lambda c: c[2] + km(c, last) / 60), 0
            else:
                gap += 1
    ks = sorted(tr)
    x = np.arange(ks[0], ks[-1] + 1)
    la, lo, pr = (np.interp(x, ks, [tr[k][n] for k in ks]) for n in range(3))
    pr3 = np.convolve(np.pad(pr, 1, "edge"), np.ones(3) / 3, "valid")
    far = np.array([km(PHL, (la[i], lo[i])) for i in range(len(x))])
    best, when = 0, heavy
    for i in range(6, len(x) - 6):
        if far[i] < 1100 and abs(x[i] - heavy) <= 30:
            fall = (pr3[i - 6] - pr3[i + 6]) * np.sin(np.radians(60)) / np.sin(np.radians(la[i]))        # Sanders and Gyakum's latitude adjustment
            if fall > best:
                best, when = fall, int(x[i])
    close = int(x[np.argmin(np.where(np.abs(x - heavy) <= 30, far, 1e9))])
    mark = {"grow": when, "snow": on, "close": close}
    log(f"{key}: snow starts {T[on]}, heaviest {T[heavy]}, fastest strengthening {T[when]} ({best:.1f} mb in 12 h, latitude-adjusted), closest {T[close]} ({far[close - x[0]]:.0f} km)")
    log("  track " + " ".join(f"{T[k]:%d/%H}:{tr[k][2]:.0f}@{tr[k][0]:.1f},{tr[k][1]:.1f}" for k in ks[::3]))
    lo_i, hi_i = max(min(mark.values()) - 15, 0), min(max(max(mark.values()) + 24, on + 33), len(T) - 1)
    track = {int(k): (float(la[i]), float(lo[i]), float(pr[i]), float(far[i])) for i, k in enumerate(x)}
    return T, sn, here, mark, lo_i, hi_i, track, round(best, 1)


# ── drawing ───────────────────────────────────────────────────────────────────
COLD = ["#3b2a63", "#4d4a8c", "#5b73ad", "#7d9dc8", "#a6c1dc", "#cbdbe6", "#e6ebe6", "#f3e6cf", "#efcfa0", "#e5ad76", "#d68556", "#bd5b42"]
COLD_AT = [-24, -20, -16, -12, -8, -4, 0, 4, 8, 12, 16]


def mark_low(ax, src, d, tr):
    G, p = src.G, smooth(d["mslp"], 0.25, src.G)
    c = ax.contour(G.lons[::1], G.lats, smooth(d["mslp"], 0.5, G), levels=np.arange(940, 1064, 4), colors=INK, linewidths=1.05, transform=PC, zorder=5)
    ax.clabel(c, fontsize=8.5, fmt="%d", inline_spacing=2)
    if not tr:
        return None
    q = np.where((np.hypot(G.LAT - tr[0], (G.LON - tr[1]) * 0.78) < 1.6) & np.isfinite(p), p, 9999)
    j, i = np.unravel_index(q.argmin(), q.shape)
    if q.min() > 2000:
        return None
    la, lo = float(G.lats[j]), float(G.lons[i])
    if 32 < la < 45.5 and -87 < lo < -65.2:
        ax.text(lo, la, "L", fontsize=25, weight="bold", color="#b4322b", ha="center", va="center", transform=PC, zorder=10, path_effects=S.halo)
        ax.text(lo, la - 0.56, f"{p[j, i]:.0f}", fontsize=10.5, weight="bold", color="#b4322b", ha="center", va="center", transform=PC, zorder=10, path_effects=S.halo)
    return float(p[j, i])


def barbs(ax, G, u, v, deg, size=5.2):
    n = int(round(deg / G.g["step"]))
    ax.barbs(G.lons[::n], G.lats[::n], u[::n, ::n] * KNOT, v[::n, ::n] * KNOT, length=size, linewidth=0.55, color="#33423a", transform=PC, zorder=6)


def coarse(src, a):
    return a if src.C is src.G else smooth(a, 0.12, src.G)[::5, ::5]


def draw(name, src, d, tr, stamp):
    G, fill = src.G, lambda a: np.ma.masked_invalid(a)
    hr = src.C is not src.G
    lines = lambda ax, a, lv, c="#1e302b", w=1.2: ax.clabel(ax.contour(G.lons, G.lats, fill(smooth(a, 0.5, G)), levels=lv, colors=c, linewidths=w, transform=PC, zorder=5), fontsize=8.5, fmt="%d")      # noqa: E731
    low = None
    if name == "sfc":
        fig, ax = S.frame("mid", "Surface pressure and 850 mb temperature", None, stamp, "Shading: temperature about a mile up (C). Blue line: freezing up there. Lines: sea-level pressure (mb)", src.foot)
        t = smooth(d["t"][850] - 273.15, 0.25 if not hr else 0.08, G)
        im = ax.contourf(G.lons, G.lats, fill(t), transform=PC, zorder=1, **S.scale(COLD, COLD_AT))
        ax.contour(G.lons, G.lats, fill(t), levels=[0], colors="#1f5fa8", linewidths=2.2, transform=PC, zorder=4)
        low = mark_low(ax, src, d, tr)
        S.bar(fig, im, COLD_AT[::2], [str(x) for x in COLD_AT[::2]], "C")
    elif name == "h500":
        fig, ax = S.frame("wide", "500 mb heights and vorticity", None, stamp, "Shading: spin (vorticity). Lines: height of the 500 mb surface (dam). Barbs: wind (knots)", src.foot)
        C = src.C
        u, v = (coarse(src, d[c][500]) for c in "uv")
        vo = smooth(V.abs_vort(u, v, C) * 1e5, 0.375, C)
        im = ax.contourf(C.lons, C.lats, fill(vo), transform=PC, zorder=1, **S.scale(["#f3f0e2", "#f7e6b8", "#f2cd84", "#e9ab58", "#dc8440", "#c65b34", "#a53a35", "#7a2440", "#4c1846"], [14, 17, 20, 24, 28, 34, 40, 48]))
        lines(ax, d["z"][500] / 10, np.arange(480, 600, 6))
        barbs(ax, C, u, v, 3.5)
        S.bar(fig, im, [14, 20, 28, 40], ["14", "20", "28", "40"], "vorticity")
    elif name == "jet":
        fig, ax = S.frame("wide", "250 mb jet streaks", None, stamp, "Shading: wind speed (knots). Lines: height of the 250 mb surface (dam)", src.foot)
        im = ax.contourf(G.lons, G.lats, fill(smooth(np.hypot(d["u"][250], d["v"][250]) * KNOT, 0.25, G)), transform=PC, zorder=1, **S.scale(["#f3f0e2", "#dfe9d2", "#b9d8bd", "#86bfa6", "#4f9f93", "#2c7a80", "#25557a", "#33356f", "#4d1d5c"], [70, 90, 110, 130, 150, 170, 185, 200]))
        lines(ax, d["z"][250] / 10, np.arange(900, 1120, 12), w=1.1)
        barbs(ax, G, d["u"][250], d["v"][250], 3.5)
        S.bar(fig, im, [70, 110, 150, 185], ["70", "110", "150", "185"], "knots")
    elif name == "qg":
        fig, ax = S.frame("mid", "QG forcing, 850 to 500 mb", None, stamp, "Red: the large-scale pattern forces air up. Blue: down. Green lines: air actually rising. Gray: 700 mb heights (dam)", src.foot)
        C = src.C
        q = np.mean([V.qvec_forcing(coarse(src, d["z"][p]), coarse(src, d["t"][p]), C, p * 100.0) for p in LAYER], 0)
        if hr:
            q = np.where(src.ok(3.5)[::5, ::5], q, np.nan)
        im = ax.contourf(C.lons, C.lats, fill(q), transform=PC, zorder=1, **S.scale(["#2a4d8f", "#5c86bd", "#9fbfdc", "#dbe6ea", "#f3f0e2", "#f7ddc4", "#efb086", "#da7750", "#b0402f", "#742035"], [-24, -14, -7, -2.5, 2.5, 7, 14, 24, 40]))
        ax.contour(G.lons, G.lats, fill(smooth(d["z"][700] / 10, 0.5, G)), levels=np.arange(240, 340, 3), colors="#6d7a71", linewidths=0.9, transform=PC, zorder=4)
        ax.contour(G.lons, G.lats, fill(smooth(-d["w"][700] * 10, 0.25, G)), levels=[5, 10, 20, 35, 50], colors="#17663a", linewidths=[1, 1.4, 1.9, 2.3, 2.7], transform=PC, zorder=5)
        S.bar(fig, im, [-14, -2.5, 2.5, 14, 40], ["-14", "-2.5", "+2.5", "+14", "+40"], "forcing")
    elif name == "fgen":
        fig, ax = S.frame("mid", "700 mb frontogenesis", None, stamp, "Purple: air masses squeezed together, about 10,000 feet up. Green lines: rising air. Blue dashes: temperature (C). Barbs: wind", src.foot)
        f = fine_fg(src, d) if hr else V.frontogenesis(d["t"][700], d["u"][700], d["v"][700], G, 70000.0)
        im = ax.contourf(G.lons, G.lats, fill(f), transform=PC, zorder=1, **S.scale(["#f3f0e2", "#f3dbe6", "#e7b3cf", "#d685b4", "#bf5899", "#97357f", "#6a1f64", "#3f1045"], [1, 2, 3.5, 5, 7, 10, 14]))
        ax.contour(G.lons, G.lats, fill(smooth(-d["w"][700] * 10, 0.25, G)), levels=[5, 10, 20, 35, 50, 70], colors="#17663a", linewidths=[1, 1.4, 1.9, 2.3, 2.7, 3], transform=PC, zorder=5)
        c = ax.contour(G.lons, G.lats, fill(smooth(d["t"][700] - 273.15, 0.375, G)), levels=np.arange(-40, 12, 4), colors="#1f5fa8", linewidths=1, linestyles="--", transform=PC, zorder=4)
        ax.clabel(c, fontsize=8, fmt="%d")
        barbs(ax, G, d["u"][700], d["v"][700], 2)
        S.bar(fig, im, [1, 3.5, 7, 14], ["1", "3.5", "7", "14"], "K/100 km/3 h")
    return fig, low


def fine_fg(src, d):
    G = src.G
    th, u, v = (smooth(d[c][700], src.fg_smooth, G) for c in "tuv")
    th = th * (1000 / 700) ** 0.2857
    tx, ty = V.grads(th, G)
    (ux, uy), (vx, vy) = V.grads(u, G), V.grads(v, G)
    mag = np.hypot(tx, ty)
    f = -(tx * tx * ux + tx * ty * (vx + uy) + ty * ty * vy) / np.maximum(mag, 1e-9) * 1e5 * 10800
    return np.where(src.ok(0.6), f, np.nan)


def snow_maps(key, T, sn, here, steps):
    """Measured totals, spread over the hours with ERA5's timing. The last frame is the measured map."""
    P, _ = S.stations(key, S.STORMS[key][1])
    gx, gy = np.meshgrid(np.arange(-80.2, -71.2, 0.05), np.arange(37.2, 42.9, 0.05))
    num = den = 0
    for lo, la, v in P:
        w = np.exp(-(((gx - lo) * 0.77) ** 2 + (gy - la) ** 2) / (2 * 0.16 ** 2))
        num, den = num + w * v, den + w
    g = np.where(den > 0.03, num / np.maximum(den, 1e-6), np.nan)
    d0 = datetime.fromisoformat(S.STORMS[key][1][0])
    d1 = datetime.fromisoformat(S.STORMS[key][1][1]) + timedelta(hours=36)
    use = np.array([d0 <= t <= d1 for t in T])
    cum = np.cumsum(np.stack([gaussian_filter(x, 1) if k else x * 0 for x, k in zip(sn, use)]), 0)
    ph = np.cumsum(here * use)
    ph /= ph[-1]
    # Philadelphia's hours are scaled so each calendar day matches the official daily snowfall
    G, cal = Era.G, here * use
    day = np.array([(t - timedelta(hours=5)).date().isoformat() for t in T])
    try:
        z = S.S.post("https://data.rcc-acis.org/StnData", json={"sid": "PHLthr", "sdate": S.STORMS[key][1][0], "edate": S.STORMS[key][1][1], "elems": [{"name": "snow"}]}, timeout=60).json()["data"]
        for dd, v in z:
            k, v = day == dd, 0.0 if v in ("T", "M") else float(v)
            if cal[k].sum() > 0.01 and v > 0:
                cal[k] *= v / cal[k].sum()
            log(f"  official {dd}: {v}")
        cal[~np.isin(day, [x[0] for x in z])] = 0
        cal = np.cumsum(cal) / cal.sum()
    except (S.requests.RequestException, KeyError, ValueError) as e:
        log(f"  no daily snowfall: {e!r}")
        cal = ph
    wt = np.exp(-(((gx - PHL[1]) * 0.77) ** 2 + (gy - PHL[0]) ** 2) / (2 * 0.6 ** 2))
    tot = G.at(cum[-1], gy.ravel(), gx.ravel()).reshape(gx.shape)
    lv = [1, 4, 8, 12, 16, 20, 25, 30]
    for i in steps:
        c = G.at(cum[i], gy.ravel(), gx.ravel()).reshape(gx.shape)
        fr = np.where(tot > 0.05, c / np.maximum(tot, 0.05), ph[i]) + wt * (cal[i] - ph[i])
        loc = T[i] - timedelta(hours=5)
        fig = S.plt.figure(figsize=(9, 7.9))
        fig.text(0.022, 0.977, "Snow so far", fontsize=15, weight="bold", color=INK, va="top")
        fig.text(0.978, 0.977, stamp_of(loc), fontsize=13, weight="bold", color=INK, va="top", ha="right")
        fig.text(0.022, 0.938, f"Inches. Measured totals from {len(P)} stations, spread over the hours with ERA5's timing", fontsize=9.6, color=S.QUIET, va="top")
        fig.text(0.022, 0.012, "Philadelphia Weather Authority  |  Data: National Weather Service and cooperative observers (ACIS); hourly timing from ERA5.", fontsize=7.4, color=S.QUIET)
        ax = fig.add_axes([0.022, 0.1, 0.956, 0.8], projection=S.NEAR)
        ax.set_extent((-79.2, -72.4, 37.9, 42.3), PC)
        ax.set_aspect("auto")
        cf = S.cf
        ax.add_feature(cf.LAND.with_scale("50m"), facecolor="#f3f0e2", zorder=0)
        im = ax.contourf(gx, gy, g * np.clip(fr, 0, 1), transform=PC, zorder=1, **S.scale(["#f3f0e2", "#dfe9ee", "#bdd5e6", "#93b8d8", "#6594c4", "#406dab", "#38478c", "#4b2b76", "#6b1f5e"], lv))
        ax.add_feature(cf.OCEAN.with_scale("50m"), facecolor="#e4ebea", zorder=2)
        ax.add_feature(cf.LAKES.with_scale("50m"), facecolor="#e4ebea", edgecolor="#66746a", linewidth=0.5, zorder=3)
        ax.add_feature(cf.STATES.with_scale("50m"), edgecolor="#4c5a50", linewidth=0.8, zorder=3, facecolor="none")
        ax.coastlines("50m", color="#33423a", linewidth=1, zorder=3)
        ax.spines["geo"].set_edgecolor("#aeb8a8")
        ax.plot(PHL[1], PHL[0], "o", ms=9, mfc=S.OCHRE, mec=INK, mew=1.6, transform=PC, zorder=9)
        ax.text(PHL[1] + 0.09, PHL[0] - 0.02, f"{S.OFFICIAL[key] * cal[i]:.1f}", fontsize=14, weight="bold", color="#8c1d18", ha="left", va="center", transform=PC, zorder=10, path_effects=S.halo)
        S.bar(fig, im, lv, [str(v) for v in lv], "inches")
        yield fig
    main.ph = cal


def webp(fig):
    import io
    b, o = io.BytesIO(), io.BytesIO()
    fig.savefig(b, format="png", dpi=110)
    S.plt.close(fig)
    S.Image.open(b).convert("RGB").save(o, "WEBP", quality=66, method=6)
    return o.getvalue()


def stamp_of(loc):
    return f"{loc:%a %b} {loc.day}, {loc.year}, {loc.hour % 12 or 12} {'AM' if loc.hour < 12 else 'PM'}"


# ── which source is closer to what stations measured ─────────────────────────
def score(key, era, hr, T, mark):
    import csv
    a, b = mark["snow"] - 3, mark["snow"] + 30
    q = "&".join(f"network={s}_ASOS" for s in ("PA", "NJ", "DE", "MD", "NY", "VA", "CT"))
    r = S.S.get(f"https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?{q}&data=tmpf&data=sknt&data=mslp&year1={T[a]:%Y}&month1={T[a].month}&day1={T[a].day}&year2={T[b]:%Y}&month2={T[b].month}&day2={T[b].day + 1}&tz=Etc/UTC&format=onlycomma&latlon=yes&report_type=3", timeout=300).text
    obs = {}
    for x in csv.DictReader(r.splitlines()):
        t = datetime.fromisoformat(x["valid"])
        h = (t + timedelta(minutes=10)).replace(minute=0)
        la, lo = float(x["lat"]), float(x["lon"])
        if t.minute >= 50 and 37.5 < la < 42.5 and -79.5 < lo < -72:
            obs.setdefault(h, []).append((la, lo, *[float(x[c]) if x[c] not in ("M", "") else np.nan for c in ("tmpf", "sknt", "mslp")]))
    err = {n: [[], [], []] for n in ("ERA5", "HRRR")}
    for i in range(a, b + 1, 3):
        t = T[i]
        o = np.array(obs.get(t, []))
        m = hr.msgs(t, "sfcf00", {"TMP:2 m above ground", "UGRD:10 m above ground", "VGRD:10 m above ground", "PRMSL:mean sea level", "MSLMA:mean sea level"})
        if m is None or not len(o):
            continue
        H = (m["TMP:2 m above ground"], np.hypot(m["UGRD:10 m above ground"], m["VGRD:10 m above ground"]), m.get("MSLMA:mean sea level", m.get("PRMSL:mean sea level")))
        E = (era.sf("2m_temperature", t), np.hypot(era.sf("10m_u_component_of_wind", t), era.sf("10m_v_component_of_wind", t)), era.sf("mean_sea_level_pressure", t))
        for n, F, G in (("ERA5", E, era.G), ("HRRR", H, hr.G)):
            f = [G.at(x, o[:, 0], o[:, 1]) for x in F]
            for k, g in enumerate(((f[0] - 273.15) * 1.8 + 32, f[1] * KNOT, f[2] / 100)):
                err[n][k] += (g - o[:, 2 + k])[np.isfinite(g - o[:, 2 + k])].tolist()
    for n, e in err.items():
        log(f"SCORE {key} {n}: " + "; ".join(f"{w} avg miss {np.mean(np.abs(x)):.2f}, bias {np.mean(x):+.2f} (n={len(x)})" for w, x in zip(("temp F", "wind kt", "pressure mb"), e)))
    # storm-total liquid against gauges
    _, days, _ = S.STORMS[key]
    d0, d1 = datetime.fromisoformat(days[0]) + timedelta(hours=12), datetime.fromisoformat(days[1]) + timedelta(hours=36)
    hs = [d0 + timedelta(hours=i) for i in range(1, int((d1 - d0).total_seconds() // 3600) + 1)]
    e = sum(np.maximum(era.sf("total_precipitation", t), 0) for t in hs) * 39.3701
    h = 0
    for t in hs:
        m = hr.msgs(t - timedelta(hours=1), "sfcf01", {"APCP:surface"}) or hr.msgs(t - timedelta(hours=2), "sfcf01", {"APCP:surface"})
        h = h + np.maximum(m["APCP:surface"], 0) / 25.4
    z = S.S.post("https://data.rcc-acis.org/MultiStnData", json={"bbox": [-79.5, 37.8, -72.5, 42.3], "sdate": days[0], "edate": f"{d1:%Y-%m-%d}", "meta": "name,ll", "elems": [{"name": "pcpn"}]}, timeout=180).json()["data"]
    pts = []
    for s in z:
        try:
            pts.append((s["meta"]["ll"][1], s["meta"]["ll"][0], sum(0.0 if x[0] == "T" else float(x[0]) for x in s["data"])))
        except (ValueError, KeyError):
            pass
    o = np.array(pts)
    for n, a_, G in (("ERA5", e, era.G), ("HRRR", h, hr.G)):
        f = G.at(a_, o[:, 0], o[:, 1])
        log(f"SCORE {key} {n}: storm liquid avg miss {np.mean(np.abs(f - o[:, 2])):.2f} in, bias {np.mean(f - o[:, 2]):+.2f}, pattern match r={np.corrcoef(f, o[:, 2])[0, 1]:.2f} ({len(o)} gauges); Philadelphia {G.at(a_, *PHL)[0]:.2f}")


def main(name):
    t0 = time.time()
    key, hr = name.rstrip("h"), name.endswith("h")
    era = Era()
    T, sn, here, mark, a, b, track, rate = life(era, key)
    src = Hrrr() if hr else era
    every = 1 if S.OFFICIAL[key] >= 12 else 3
    a += (mark["grow"] - a) % every
    steps = range(a, b + 1, every)
    out = Path("out/compare") / name
    out.mkdir(parents=True, exist_ok=True)
    layers = [x for x in LAYERS if not (hr and x == "snow")]
    packs, hours = {n: [] for n in layers}, []
    if hr:
        try:
            score(key, era, src, T, mark)
        except Exception as e:                              # the maps matter more than the scorecard
            log(f'SCORE failed: {e!r}')
    for i in steps:
        d = src.hour(T[i])
        loc, tr = T[i] - timedelta(hours=5), track.get(i)
        low = None
        for n in layers:
            if n == "snow":
                continue
            fig, x = draw(n, src, d, tr, stamp_of(loc))
            low = x or low
            packs[n].append(webp(fig))
        u = smooth(np.hypot(d["u"][250], d["v"][250]) * KNOT, 0.25, src.G)
        hours.append({"label": f"{loc:%a %b} {loc.day}, {loc.hour % 12 or 12} {'AM' if loc.hour < 12 else 'PM'}", "low": round(low or tr[2]) if tr else None, "at": [round(x, 1) for x in tr[:2]] if tr else None, "mi": round(tr[3] * 0.6214) if tr else None,
                      "t850": round(float(src.G.at(d["t"][850], *PHL)[0]) - 273.15), "jet": round(float(np.nanmax(u[(src.G.LAT > 28) & (src.G.LAT < 48) & (src.G.LON > -95) & (src.G.LON < -65)])))})
        if (i - a) % 12 == 0:
            log(f"  {T[i]} {time.time() - t0:.0f} s {hours[-1]}")
    if not hr:
        for fig in snow_maps(key, T, sn, here, steps):
            packs["snow"].append(webp(fig))
        for i, h in zip(steps, hours):
            h["snow"] = round(S.OFFICIAL[key] * float(main.ph[i]), 1)
    size = {}
    for n, fr in packs.items():
        (out / f"{n}.bin").write_bytes(b"".join(fr))
        size[n] = [len(x) for x in fr]
    J = {"key": name, "title": S.STORMS[key][2], "official": S.OFFICIAL[key], "source": "HRRR" if hr else "ERA5", "mark": {k: v - a for k, v in mark.items()}, "fall12": rate, "every": every, "hours": hours, "sizes": size}
    (out / "storm.json").write_text(json.dumps(J, separators=(",", ":")))
    log(f"{name}: {len(hours)} hours, {sum(f.stat().st_size for f in out.iterdir()) / 1e6:.0f} MB, {time.time() - t0:.0f} s, {J['mark']}")


if __name__ == "__main__":
    main(sys.argv[1])
