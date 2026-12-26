#!/usr/bin/env python3
"""Weekly outlook maps, Philadelphia odds and the "what it takes" chart from our AIFS-SUBS ensemble.

  subs_maps.py normals DIR          past-year runs (h*.npz) in DIR -> normals_MMDD.npz
  subs_maps.py plot RUNS STORE OUT  members in RUNS, normals in STORE, rmm_members.npz in OUT (from mjo_ai.py)

"Normal" is the model's own average for 1991-2020 at the same lead time, so its habits cancel out.
"""
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
INK, QUIET, PAPER = "#1e302b", "#56645a", "#fdfbf4"
LAT, LON = np.arange(15.0, 78.1, 1.0), np.arange(170.0, 350.1, 1.0)
PHL = (39.95, 360 - 75.17)
VARS = {"2t": "wk_2t", "tp": "wk_tp", "sf": "wk_sf", "z": "wk_z_500"}
UNIT = {"2t": lambda a: (a - 273.15) * 1.8 + 32, "tp": lambda a: a * 39.3701, "sf": lambda a: a * 393.701, "z": lambda a: a / 9.80665}      # F, in, in of snow at 10:1, m
log = lambda m: print(m, flush=True)                          # noqa: E731


def d8(n):
    n = int(n)
    return date(n // 10000, n // 100 % 100, n % 100)


def weights(la, lo):
    """Sparse interpolation from the model's grid to ours, plus Philadelphia as the last row."""
    from scipy.sparse import csr_matrix
    from scipy.spatial import Delaunay
    use = np.where((la > 10) & (la < 83) & (lo > 164) & (lo < 356))[0]
    tri = Delaunay(np.c_[lo[use], la[use]])
    X, Y = np.meshgrid(LON, LAT)
    p = np.r_[np.c_[X.ravel(), Y.ravel()], [[PHL[1], PHL[0]]]]
    s = tri.find_simplex(p)
    T = tri.transform[s]
    b = np.einsum("nij,nj->ni", T[:, :2], p - T[:, 2])
    w = np.c_[b, 1 - b.sum(1)]
    return csr_matrix((w.ravel(), (np.repeat(np.arange(len(p)), 3), use[tri.simplices[s]].ravel())), shape=(len(p), len(la)))


def load(folder, pat, only=None):
    fs, out, P, st = [], {k: [] for k in VARS}, None, []
    for f in sorted(Path(folder).rglob(pat)):
        z = np.load(f)
        if "start" not in z or "wk_z_500" not in z or len(z["wk_z_500"]) < 6 or f.stem in [q.stem for q in fs]:
            continue
        if P is None:
            P = weights(z["lat_o96"], z["lon_o96"])
        for k, n in VARS.items():
            out[k].append(UNIT[k](P @ z[n].T.astype(float)).T)
        fs.append(f)
        st.append(d8(str(z["start"])))
    keep = [i for i, s in enumerate(st) if only is None or s == (only if only != "last" else max(st))]
    return [fs[i] for i in keep], [st[i] for i in keep], {k: np.stack([v[i] for i in keep]) for k, v in out.items()}     # member, week, point


def normals(folder):
    fs, st, d = load(folder, "h[12]*.npz")
    sel = [i for i, s in enumerate(st) if 1991 <= s.year <= 2020]
    log(f"normals from {len(sel)} years, {st[sel[0]]} to {st[sel[-1]]}")
    if len(sel) < int(__import__("os").environ.get("MIN_YEARS", 25)):
        raise SystemExit("too few years")
    np.savez_compressed(f"normals_{st[0]:%m%d}.npz", years=[st[i].year for i in sel], **{k: v[sel].astype(np.float32) for k, v in d.items()})


def season():
    """One-time: how temperature and 500 mb height change through the year (ERA5, 1990-2019), as a few
    smooth waves -> season.npz. Used to move the normals from the date they were made for to today's."""
    import xarray as xr
    ds = xr.open_zarr("gs://weatherbench2/datasets/era5-hourly-climatology/1990-2019_6h_240x121_equiangular_with_poles_conservative.zarr", storage_options={"token": "anon"}, consolidated=True)
    pts = dict(latitude=xr.DataArray(np.r_[np.repeat(LAT, len(LON)), PHL[0]], dims="p"), longitude=xr.DataArray(np.r_[np.tile(LON, len(LAT)), PHL[1]], dims="p"))
    out = {}
    for k, v in (("2t", ds["2m_temperature"].sel(hour=0)), ("z", ds["geopotential"].sel(hour=0, level=500))):
        a = v.transpose("dayofyear", "latitude", "longitude").load().sortby("latitude").interp(**pts).values
        a = a * 1.8 if k == "2t" else a / 9.80665
        out[k] = np.linalg.lstsq(waves(np.arange(1, len(a) + 1)), a, rcond=None)[0].astype(np.float32)
        log(f"{k}: Philadelphia Jan 1 {(waves([1]) @ out[k])[0, -1]:.1f}, Jul 1 {(waves([182]) @ out[k])[0, -1]:.1f}")
    np.savez_compressed("season.npz", **out)


def waves(doy, nh=3):
    w = 2 * np.pi * (np.asarray(doy, float) - 1) / 365.25
    return np.stack([np.ones_like(w)] + [f(h * w) for h in range(1, nh + 1) for f in (np.cos, np.sin)], 1)


def normal_for(start, store):
    doy = lambda x: x.timetuple().tm_yday                      # noqa: E731
    c = []
    for f in sorted(Path(store).glob("normals_*.npz")):
        m = f.stem[-4:]
        c.append(((doy(date(2001, int(m[:2]), int(m[2:]))) - doy(start) + 182) % 365 - 182, f))
    lo, hi = max([g for g in c if g[0] <= 0], default=None), min([g for g in c if g[0] > 0], default=None)
    pick = [g for g in (lo, hi) if g and abs(g[0]) <= 40] or [min(c, key=lambda g: abs(g[0]))]
    t = [1.0] if len(pick) == 1 else [pick[1][0] / (pick[1][0] - pick[0][0]), -pick[0][0] / (pick[1][0] - pick[0][0])]
    log("normals: " + ", ".join(f"{g[1].stem} ({g[0]:+d} days) x {w:.2f}" for g, w in zip(pick, t)))
    z = [np.load(g[1]) for g in pick]
    sea = np.load(Path(store) / "season.npz")
    mid = doy(start) + 7 * np.arange(6) + 3.5
    move = {k: [(waves(mid) - waves(mid + g[0])) @ sea[k] for g in pick] for k in sea.files}       # normal for today's weeks less normal for the weeks the file was made for
    log("season: moved Philadelphia's normal by " + ", ".join(f"{v:+.1f}" for v in sum(w * m[:, -1] for w, m in zip(t, move["2t"]))) + " F")
    N = {}
    for k in VARS:
        mean = sd = 0
        for i, (w, q) in enumerate(zip(t, z)):
            a = q[k].astype(float) + (move[k][i] if k in move else 0)
            x = np.c_[np.ones(6), np.arange(6) - 2.5]
            m = x @ np.linalg.lstsq(x, a.mean(0), rcond=None)[0]          # straight line through the six weeks: steadier than each week alone
            mean, sd = mean + w * m, sd + w * np.sqrt(((a - m) ** 2).mean((0, 1)))
        N[k] = (mean, sd, np.concatenate([q[k] for q in z]))
    return N


def span(a, b):
    return f"{a:%b} {a.day} - {b:%b} {b.day}"


def sharp(x, n, nyears):
    """Ensemble-mean anomaly, blank where it is not distinguishable from normal."""
    mean, sd, _ = n
    an = x.mean(0) - mean
    se = np.sqrt(x.var(0, ddof=1) / len(x) + sd ** 2 / (nyears * 3))
    return an, np.abs(an) / (1.64 * se)                        # above 1: a real signal


def fine(a, order=1):
    """Four times finer grid, so the edges of the masked areas are smooth."""
    from scipy.ndimage import zoom
    return zoom(a, (((len(LAT) - 1) * 4 + 1) / len(LAT), ((len(LON) - 1) * 4 + 1) / len(LON)), order=order, grid_mode=False)


FLAT, FLON = np.linspace(LAT[0], LAT[-1], (len(LAT) - 1) * 4 + 1), np.linspace(LON[0], LON[-1], (len(LON) - 1) * 4 + 1)


def fig_text(fig, title, sub, foot):
    h = fig.get_figheight()
    fig.text(0.02, 1 - 0.18 / h, title, fontsize=18, weight="bold", color=INK, va="top")
    fig.text(0.02, 1 - 0.58 / h, sub, fontsize=11, color=QUIET, va="top")
    fig.text(0.02, 0.1 / h, "Philadelphia Weather Authority  |  " + foot, fontsize=8.3, color=QUIET)


def base_map(ax, states=True):
    import cartopy.crs as ccrs
    import cartopy.feature as cf
    ax.add_feature(cf.LAKES.with_scale("50m"), facecolor="none", edgecolor="#6b776d", linewidth=0.4, zorder=4)
    if states:
        ax.add_feature(cf.STATES.with_scale("50m"), edgecolor="#8d978c", linewidth=0.4, zorder=4)
    ax.add_feature(cf.BORDERS.with_scale("50m"), edgecolor="#4c5a50", linewidth=0.6, zorder=4)
    ax.coastlines("50m", color="#33423a", linewidth=0.7, zorder=4)
    ax.plot(PHL[1], PHL[0], "o", ms=7, mfc="#ecc784", mec=INK, mew=1.4, transform=ccrs.PlateCarree(), zorder=6)
    ax.spines["geo"].set_edgecolor("#aeb8a8")


GOLD = "Gold dot: Philadelphia. "
OURS = "Our own run of AIFS-SUBS v0.1 (ECMWF, CC BY 4.0), not an official ECMWF forecast. Experimental."


def main(runs, store, out):
    import matplotlib
    matplotlib.use("Agg")
    import cartopy.crs as ccrs
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from scipy.ndimage import gaussian_filter
    plt.rcParams.update({"font.family": "DejaVu Sans", "figure.facecolor": PAPER, "savefig.dpi": 120, "hatch.linewidth": 0.5})
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fs, st, E = load(runs, "m[0-9]*.npz", "last")
    start, ne = st[0], len(fs)
    if ne < 15:
        raise SystemExit(f"only {ne} members")
    N = normal_for(start, store)
    ny = len(N["2t"][2])
    wk = [(start + timedelta(days=7 * w), start + timedelta(days=7 * w + 6)) for w in range(6)]
    lab = [span(*w) for w in wk]
    pc = ccrs.PlateCarree()
    us = ccrs.LambertConformal(central_longitude=-95, central_latitude=39, standard_parallels=(33, 50))
    sub = f"{ne} forecasts from AIFS-SUBS, ECMWF's AI sub-seasonal model, run by us on {start:%B} {start.day}, {start.year}"
    shape = (len(LAT), len(LON))

    def six(name, title, note, field, cols, levels, ticks, unit, foot, proj=us, ext=(-122, -71, 23.5, 51), states=True, over=None, size=(12, 14.6)):
        fig = plt.figure(figsize=size)
        fig_text(fig, title, sub, foot)
        cm = ListedColormap(cols[1:-1])
        cm.set_under(cols[0])
        cm.set_over(cols[-1])
        nm = BoundaryNorm(levels, len(cols) - 2)
        ph = (1 - 2.05 / size[1]) / 3
        im = None
        for w in range(6):
            ax = fig.add_axes([0.02 + (w % 2) * 0.485, 1 - 1.12 / size[1] - ph * (w // 2 + 1) + 0.012, 0.475, ph - 0.03], projection=proj)
            ax.set_extent(ext, pc)
            ax.set_facecolor("#fffefa")
            f, ok = field(w)
            im = ax.contourf(FLON, FLAT, np.where(fine(ok) > 1, fine(f), np.nan) if ok is not None else fine(f), levels=levels, cmap=cm, norm=nm, extend="both", transform=pc)
            if over is not None:
                over(ax, w)
            base_map(ax, states)
            ax.set_title(lab[w], loc="left", fontsize=13, weight="bold", color=INK, pad=5)
        cb = fig.colorbar(im, cax=fig.add_axes([0.2, 0.62 / size[1], 0.6, 0.17 / size[1]]), orientation="horizontal", ticks=ticks[0])
        cb.ax.set_xticklabels(ticks[1], fontsize=10, color=INK)
        cb.ax.tick_params(length=0)
        cb.outline.set_edgecolor("#aeb8a8")
        fig.text(0.815, 0.70 / size[1], unit, fontsize=10, color=INK, va="center")
        fig.text(0.02, 0.27 / size[1], note, fontsize=9.6, color=INK)
        fig.savefig(out / f"{name}.png")
        plt.close(fig)

    def grid(a):
        return a[..., :-1].reshape(a.shape[:-1] + shape)

    def anom(k, smooth):
        an, ok = sharp(E[k], N[k], ny)
        a = grid(an)
        return np.stack([gaussian_filter(q, smooth) for q in a]), np.stack([gaussian_filter(q, 1.2) for q in grid(ok)])

    sg = lambda v: [f"{x:+g}" if x else "0" for x in v]        # noqa: E731
    ta, tok = anom("2t", 0.7)
    lv = [-16, -12, -9, -6, -4, -2, 0, 2, 4, 6, 9, 12, 16]
    six("ai_temp", "Temperature, week by week, compared with normal", "White: no clear signal. " + GOLD, lambda w: (ta[w], tok[w]),
        ["#1b2a5e", "#27458c", "#3a6bb0", "#5f97c9", "#8fbddd", "#bcd8e8", "#dfebef", "#fae6d3", "#f6c9a4", "#eda071", "#dd704c", "#c0423a", "#93232f", "#5c1220"],
        lv, ([-12, -6, -2, 0, 2, 6, 12], sg([-12, -6, -2, 0, 2, 6, 12])), "degrees F", OURS + " Normal: 1991-2020.")
    pa, pok = anom("tp", 0.7)
    lv = [-1.5, -1, -0.7, -0.4, -0.2, 0, 0.2, 0.4, 0.7, 1, 1.5]
    six("ai_precip", "Rain and melted snow, week by week, compared with normal", "White: no clear signal. " + GOLD, lambda w: (pa[w], pok[w]),
        ["#5a3414", "#83501f", "#a97238", "#cb9b62", "#e2c397", "#f2e3ca", "#dbeadb", "#b0d3b6", "#7db78d", "#4a9468", "#236f4b", "#0e4a31"],
        lv, ([-1, -0.4, 0, 0.4, 1], sg([-1, -0.4, 0, 0.4, 1])), "inches", OURS + " Normal: 1991-2020.")
    so = grid((E["sf"] >= 1).mean(0) * 100)
    so = np.stack([gaussian_filter(q, 0.7) for q in so])
    six("ai_snow", "Chance of at least 1 inch of snow in the week", "Assumes 10 inches of snow per inch of liquid. A coarse model: it blurs mountains, lake-effect bands and the rain-snow line. " + GOLD, lambda w: (so[w], None),
        ["#fffefa", "#e6eef4", "#c9dcea", "#a5c5de", "#7fa9cf", "#5f88bb", "#4f66a3", "#4a4688", "#46286a", "#2f1147"],
        [5, 10, 20, 30, 40, 50, 60, 75, 90], ([10, 30, 50, 75, 90], ["10%", "30%", "50%", "75%", "90%"]), "of forecasts", OURS)
    za, zok = anom("z", 1.0)
    zm = grid(E["z"].mean(0)) / 10
    npole = ccrs.LambertConformal(central_longitude=-100, central_latitude=50, standard_parallels=(35, 65))
    RB = ["#2a3a80", "#41609f", "#6c93c0", "#a0bfd8", "#d0e0e8", "#f9e7cf", "#f2c596", "#e39a5f", "#c96a3c", "#97401f"]

    def flow(ax, w):
        c = ax.contour(LON, LAT, gaussian_filter(zm[w], 1), levels=np.arange(480, 600, 6), colors="#33423a", linewidths=0.8, transform=pc, zorder=5)
        ax.clabel(c, c.levels[::2], fontsize=7, fmt="%d")

    six("ai_z500", "The pattern: ridges and troughs, week by week", "Orange: ridge, higher pressure aloft than normal. Blue: trough. Lines: average 500 mb flow. White: no clear signal. " + GOLD, lambda w: (za[w], zok[w]),
        RB, [-120, -80, -50, -25, 0, 25, 50, 80, 120], ([-80, -25, 0, 25, 80], sg([-80, -25, 0, 25, 80])), "meters", OURS + " Normal: 1991-2020.",
        proj=npole, ext=(-165, -38, 24, 72), states=False, over=flow, size=(12, 11.4))

    # ── Philadelphia ──
    q = lambda a: np.percentile(a, [10, 25, 50, 75, 90], axis=0)                # noqa: E731
    P = {}
    for k in ("2t", "tp"):
        m, sd, _ = N[k]
        hist = np.concatenate([np.load(f)[k][:, :, -1] for f in sorted(Path(store).glob("normals_*.npz"))])
        resid = (hist - hist.mean(0)).ravel()
        P[k] = (E[k][:, :, -1] - m[:, -1], np.percentile(resid, [10, 90]))
    snow = E["sf"][:, :, -1]
    usual = N["sf"][2][:, :, -1]
    odds = {t: ((snow >= t).mean(0), float((usual >= t).mean())) for t in (1, 3)}
    fig = plt.figure(figsize=(12, 12.4))
    fig_text(fig, "Philadelphia, week by week", sub, OURS + " Normal: 1991-2020.")
    x = np.arange(6)
    for n, (k, ttl, u, hot, cold) in enumerate([("2t", "Temperature, degrees F from normal", " F", "#c4483a", "#3f6fb5"), ("tp", "Rain and melted snow, inches from normal", " in", "#2f8a55", "#b07a35")]):
        ax = fig.add_axes([0.07, 0.665 - n * 0.295, 0.9, 0.225])
        a, (n1, n9) = P[k]
        Q = q(a)
        ax.axhspan(n1, n9, color="#e9e9dc", lw=0)
        ax.axhline(0, color=INK, lw=1)
        lo, hi = min(Q[0].min(), n1), max(Q[4].max(), n9)
        for i in x:
            c = hot if Q[2, i] >= 0 else cold
            ax.plot([i, i], [Q[0, i], Q[4, i]], color=c, lw=5, alpha=0.4, solid_capstyle="round")
            ax.plot([i, i], [Q[1, i], Q[3, i]], color=c, lw=17, solid_capstyle="butt")
            ax.plot(i, Q[2, i], "o", ms=9, mfc=PAPER, mec=INK, mew=1.6, zorder=5)
            v = f"{Q[2, i]:+.0f}" if n == 0 else f"{Q[2, i]:+.1f}"
            v = "0" if float(v) == 0 else v
            ax.text(i + 0.13, Q[2, i] + (0.05 * (hi - lo) if abs(Q[2, i]) < 0.03 * (hi - lo) else 0), v + u, fontsize=12, weight="bold", color=INK, va="center")
        ax.set_ylim(lo - 0.08 * (hi - lo), hi + 0.08 * (hi - lo))
        ax.set_title(ttl, loc="left", fontsize=12.5, weight="bold", color=INK, pad=6)
        dress(ax, x, lab)
    ax = fig.add_axes([0.07, 0.115, 0.9, 0.185])
    top = max(0.3, 1.25 * max(odds[1][0].max(), odds[1][1])) * 100
    for i in x:
        ax.bar(i - 0.17, odds[1][0][i] * 100, 0.3, color="#5f88bb")
        ax.bar(i + 0.17, odds[3][0][i] * 100, 0.3, color="#46286a")
        ax.text(i - 0.17, odds[1][0][i] * 100 + top * 0.02, f"{odds[1][0][i] * 100:.0f}%", ha="center", fontsize=11, weight="bold", color=INK)
        ax.text(i + 0.17, odds[3][0][i] * 100 + top * 0.02, f"{odds[3][0][i] * 100:.0f}%", ha="center", fontsize=11, weight="bold", color=INK)
    ax.axhline(odds[1][1] * 100, color="#5f88bb", lw=1.6, ls="--")
    ax.axhline(odds[3][1] * 100, color="#46286a", lw=1.6, ls="--")
    ax.set_ylim(0, top)
    ax.set_title("Chance of a week with snow, percent", loc="left", fontsize=12.5, weight="bold", color=INK, pad=6)
    dress(ax, x, lab)
    fig.text(0.07, 0.069, "Snow: light blue is 1 inch or more, purple is 3 inches or more. Dashed lines are the usual chances for the season in this model.", fontsize=10, color=INK)
    fig.text(0.07, 0.048, "Above: dot is the middle forecast, thick bar half of the forecasts, thin bar 8 in 10. Gray band: how much a typical week varies.", fontsize=10, color=INK)
    fig.savefig(out / "ai_philly.png")
    plt.close(fig)

    takes = what_it_takes(E, N, snow, usual, fs, wk, out, sub, plt, ccrs, grid, gaussian_filter)
    from subs_words import words
    W = []
    for i in range(6):
        t, p = ({f"p{a}": float(v) for a, v in zip((10, 25, 50, 75, 90), q(P[k][0])[:, i])} for k in ("2t", "tp"))
        s = f" Chance of an inch of snow: {round(odds[1][0][i] * 100)}% (usually {round(odds[1][1] * 100)}%)." if odds[1][1] >= 0.05 or odds[1][0][i] >= 0.05 else ""
        W.append({"dates": lab[i], "temp_f": t, "precip_in": p, "snow1": round(float(odds[1][0][i]), 2), "snow3": round(float(odds[3][0][i]), 2), "text": words(t, p) + s})
    J = {"start": f"{start:%Y-%m-%d}", "run_text": f"{start:%B} {start.day}, {start.year}", "members": ne, "generated": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%MZ}", "usual_snow": [odds[1][1], odds[3][1]], "weeks": W, "takes": takes}
    (out / "ai.json").write_text(json.dumps(J, indent=1))
    log(json.dumps(J, indent=1))


def dress(ax, x, lab):
    ax.set_xlim(-0.5, len(x) - 0.35)
    ax.set_xticks(x, lab, fontsize=11, weight="bold", color=INK)
    ax.tick_params(length=0, colors=INK)
    ax.set_facecolor(PAPER)
    for z in ax.spines.values():
        z.set_visible(False)
    ax.grid(axis="y", color="#d9dccf", lw=0.7)
    ax.set_axisbelow(True)


# where the pattern is measured: name, box (south, north, west, east), sign that counts, field
SPOTS = [("Trough over the East", (33, 46, 272, 288), -1, "z"), ("Ridge over the West", (40, 58, 232, 250), 1, "z"), ("Ridge near Alaska", (55, 70, 195, 225), 1, "z"),
         ("Blocking high near Greenland", (58, 72, 300, 335), 1, "z"), ("Low near Newfoundland", (42, 53, 300, 318), -1, "z"), ("Cold air in Quebec and Ontario", (45, 56, 275, 292), -1, "2t")]


def what_it_takes(E, N, snow, usual, fs, wk, out, sub, plt, ccrs, grid, smooth):
    """Split the forecasts by whether Philadelphia gets snow that week, and show what differs."""
    ws = [1, 2, 3, 4, 5]                                      # weeks 2-6: week 1 is a forecast, not a question of patterns
    hit = snow[:, ws] >= 1
    if (usual >= 1).mean() >= 0.08 and hit.sum() >= 12:
        kind, name, rest = "snow", "snowy", "Philadelphia gets at least 1 inch of snow"
        title = "What it takes to snow in Philadelphia"
    else:
        an = E["2t"][:, ws, -1] - N["2t"][0][ws, -1]
        hit = an >= np.percentile(an, 67, axis=0)
        kind, name, rest = "warm", "warm", "Philadelphia runs warmest"
        title = "What it takes to warm up in Philadelphia"
    z = E["z"][:, ws] - E["z"][:, ws].mean(0)                 # each forecast against the others in the same week
    A, B = z[hit], z[~hit]
    n1, n0 = len(A), len(B)
    dif = A.mean(0) - B.mean(0)
    se = np.sqrt(A.var(0, ddof=1) / n1 + B.var(0, ddof=1) / n0)
    d, ok = smooth(grid(dif), 1), smooth(grid(np.abs(dif) / (1.64 * se)), 1.2)
    full, cold = grid(z), grid(E["2t"][:, ws] - E["2t"][:, ws].mean(0))
    rows = []
    for nm, (s, n, w, e), sg, k in SPOTS:
        j, i = (LAT >= s) & (LAT <= n), (LON >= w) & (LON <= e)
        cw = np.cos(np.radians(LAT[j]))[:, None]
        v = ((full if k == "z" else cold)[..., j, :][..., i] * cw).sum((-1, -2)) / (cw.sum() * i.sum()) * sg
        rows.append((nm, float((v[hit] > 0).mean()), float((v[~hit] > 0).mean())))
    r = np.load(out / "rmm_members.npz") if (out / "rmm_members.npz").exists() else None
    if r is not None:
        ids = list(r["member"])
        ph = np.stack([r["rmm"][ids.index(int(f.stem[1:]))] for f in fs])
        day = [7 * w + 3 - 8 for w in ws]                     # about eight days before the middle of the week
        sec = lambda t: np.where(np.hypot(ph[:, t, 0], ph[:, t, 1]) < 1, 0, np.floor((np.degrees(np.arctan2(ph[:, t, 1], ph[:, t, 0])) + 180) / 45).astype(int) % 8 + 1)      # noqa: E731
        m = np.stack([np.isin(sec(max(t, 0)), [8, 1, 2]) for t in day], 1)
        rows.append(("MJO in phase 8, 1 or 2 a week earlier*", float(m[hit].mean()), float(m[~hit].mean())))
    noise = lambda a, b: 1.64 * np.sqrt(a * (1 - a) / n1 + b * (1 - b) / n0)      # noqa: E731
    rows = [(a, b, c, abs(b - c) > noise(b, c)) for a, b, c in rows]
    H = 13.6
    fig = plt.figure(figsize=(12, H))
    fig_text(fig, title, sub, OURS)
    fig.text(0.02, 1 - 0.98 / H, f"We sorted every forecast week from {span(wk[1][0], wk[5][1])} into those where {rest} ({n1} of {n1 + n0}) and those where\nit doesn't. The map is the difference between the two groups.",
             fontsize=11.5, color=INK, va="top", linespacing=1.4)
    pc = ccrs.PlateCarree()
    ax = fig.add_axes([0.02, 0.425, 0.96, 0.455], projection=ccrs.LambertConformal(central_longitude=-95, central_latitude=50, standard_parallels=(35, 65)))
    ax.set_extent((-168, -30, 22, 74), pc)
    ax.set_facecolor("#fffefa")
    from matplotlib.colors import BoundaryNorm, ListedColormap
    lv = [-75, -50, -30, -15, 0, 15, 30, 50, 75]
    cols = ["#2a3a80", "#41609f", "#6c93c0", "#a0bfd8", "#d0e0e8", "#f9e7cf", "#f2c596", "#e39a5f", "#c96a3c", "#97401f"]
    cm = ListedColormap(cols[1:-1])
    cm.set_under(cols[0])
    cm.set_over(cols[-1])
    im = ax.contourf(FLON, FLAT, np.where(fine(ok) > 1, fine(d), np.nan), levels=lv, cmap=cm, norm=BoundaryNorm(lv, 8), extend="both", transform=pc)
    ax.contour(LON, LAT, d, levels=[v for v in lv if v], colors="#8d978c", linewidths=0.6, transform=pc, zorder=3)
    base_map(ax, False)
    cb = fig.colorbar(im, cax=fig.add_axes([0.25, 0.402, 0.5, 0.011]), orientation="horizontal", ticks=[-50, -15, 0, 15, 50])
    cb.ax.set_xticklabels(["-50", "-15", "0", "+15", "+50 m"], fontsize=10, color=INK)
    cb.ax.tick_params(length=0)
    cb.outline.set_edgecolor("#aeb8a8")
    fig.text(0.24, 0.4075, "Lower pressure", ha="right", va="center", fontsize=11, weight="bold", color="#41609f")
    fig.text(0.76, 0.4075, "Higher pressure", ha="left", va="center", fontsize=11, weight="bold", color="#c96a3c")
    fig.text(0.02, 0.345, f"Which pieces are stronger than the average forecast, and how often", fontsize=13.5, weight="bold", color=INK, va="center")
    bx = fig.add_axes([0.36, 0.068, 0.6, 0.252])
    bx.axvline(50, color="#c9cfc0", lw=1.2, ls=":", zorder=1)
    for i, (nm, a, b, big) in enumerate(rows):
        y = len(rows) - 1 - i
        bx.plot([b * 100, a * 100], [y, y], color="#5f88bb" if big else "#d3d8cc", lw=7, solid_capstyle="butt", zorder=2)
        bx.scatter(b * 100, y, s=130, color="#c4cabd", ec=INK, lw=1.3, zorder=3)
        bx.scatter(a * 100, y, s=150, color="#2b5f9e" if kind == "snow" else "#c4483a", ec=INK, lw=1.3, zorder=4)
        L, R = min(a, b) * 100, max(a, b) * 100
        bx.text(L - 2.2, y, f"{L:.0f}%", ha="right", va="center", fontsize=11, color=INK, weight="bold" if a < b else "normal")
        bx.text(R + 2.2, y, f"{R:.0f}%", ha="left", va="center", fontsize=11, color=INK, weight="bold" if a >= b else "normal")
        bx.text(-4, y, nm, ha="right", va="center", fontsize=11.5, color=INK, weight="bold" if big else "normal")
    bx.set_xlim(0, 100)
    bx.set_ylim(-0.6, len(rows) - 0.4)
    bx.axis("off")
    fig.text(0.02, 0.047, f"Filled dot: {name} weeks. Gray dot: all other weeks. 50% means no help either way. Bold: too big a difference to be chance.", fontsize=10, color=INK)
    fig.text(0.02, 0.028, "*MJO: how often it was in those phases at all. This describes these forecasts, not a rule for every storm.", fontsize=10, color=INK)
    fig.savefig(out / "ai_takes.png")
    plt.close(fig)
    return {"kind": kind, "hits": int(n1), "total": int(n1 + n0), "rows": [{"name": a, "with": round(b, 2), "without": round(c, 2), "clear": bool(k)} for a, b, c, k in rows]}


if __name__ == "__main__":
    if sys.argv[1] == "normals":
        normals(sys.argv[2])
    elif sys.argv[1] == "season":
        season()
    else:
        main(*sys.argv[2:5])
