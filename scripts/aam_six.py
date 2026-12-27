#!/usr/bin/env python3
"""Six-week angular momentum chart from our AIFS-SUBS ensemble (Global Wind Oscillation page).

  aam_six.py part Y1 Y2           one-time ERA5 reference, every fifth day (ARCO-ERA5) -> base_Y1.npz
  aam_six.py join DIR             -> aam_base.npz
  aam_six.py drift DIR STORE      past-year runs (h*.npz) in DIR -> aam_drift_MMDD.npz, and a skill check
  aam_six.py plot RUNS STORE OUT  members in RUNS -> aam_six.png, aam_six.json in OUT

Same units and 1980-2010 normal as the rest of the page (scripts/aam_core.py), and the same scales, 5-day
means and stages as the GWO diagram (scripts/gwo_forecast.py). The model's drift, its past-year error at each
lead time, is taken out, and so is the small difference between a midnight-UTC wind and a daily average.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aam_core as core  # noqa: E402

LEV = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 70, 50, 30, 10, 5, 2]
G73 = np.arange(-90, 90.1, 2.5)
CLIM, STD, LATS = core.load_climo()
DPHI = np.abs(np.gradient(np.deg2rad(LATS)))
C2 = np.cos(np.deg2rad(LATS)) ** 2
MPH = 2.23694 / ((2 * np.pi / core.G) * core.A ** 3 * core.OMEGA * core._ERA5_DP.sum() * np.maximum(C2, 1e-3))     # AAM at a latitude -> average wind, mph
SIG_M, SIG_T = 1.2e25, 1.8e19
BACK, DAY = 45, timedelta(days=1)
log = lambda m: print(m, flush=True)                          # noqa: E731
glob = lambda a: (a * DPHI).sum(-1) / core.OMEGA / SIG_M      # noqa: E731


def d8(n):
    n = int(n)
    return date(n // 10000, n // 100 % 100, n % 100)


def column(uz):
    """Wind [level, 73 latitudes] -> angular momentum at each latitude."""
    return core.aam_column(G73, LEV, np.asarray(uz, float)[:, :, None], LATS)


# ── reference ──
def part(y1, y2):
    import xarray as xr
    ds = xr.open_zarr("gs://gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3", chunks=None, storage_options={"token": "anon"}, consolidated=True)
    U = ds["u_component_of_wind"]
    days = [(datetime(y, 1, 1) + timedelta(days=5 * i), i % 4 == 0) for y in range(y1, y2 + 1) for i in range(73)]

    def read(t):
        for _ in range(4):
            try:
                a = U.sel(time=t).load().mean("longitude")
                la = a.latitude.values[::-1]
                f = lambda q: np.array([np.interp(G73, la, a.sel(level=v).values[::-1]) for v in q])      # noqa: E731
                return column(f(LEV)), core.aam_column(G73, core.ERA5_LEVELS_HPA, f(core.ERA5_LEVELS_HPA)[:, :, None], LATS)
            except Exception as e:  # noqa: BLE001
                log(f"{t} {str(e)[:100]}")
        raise SystemExit(f"could not read {t}")

    def one(j):
        d, full = j
        a, b = read(d)
        gap = a - np.mean([b] + [read(d + timedelta(hours=h))[1] for h in (6, 12, 18)], 0) if full else np.full(len(LATS), np.nan)
        return f"{d:%Y%m%d}", a, gap

    with ThreadPoolExecutor(3) as ex:
        R = list(ex.map(one, days))
    np.savez_compressed(f"base_{y1}.npz", day=[r[0] for r in R], aam=np.array([r[1] for r in R]), gap=np.array([r[2] for r in R]))


def join(folder):
    f = [np.load(x) for x in sorted(Path(folder).rglob("base_*.npz"))]
    z = {k: np.concatenate([x[k] for x in f]) for k in ("day", "aam", "gap")}
    np.savez_compressed("aam_base.npz", **z)
    d = [d8(v) for v in z["day"]]
    g = glob(np.array([a - CLIM[core.doy_index(q)] for a, q in zip(z["aam"], d)]))
    log(f"{len(d)} days; global anomaly mean {g.mean():+.2f}, spread {g.std():.2f}; midnight less daily mean {np.nanmean(glob(z['gap'])):+.3f} (spread {np.nanstd(glob(z['gap'])):.3f})")


def waves(n, nh):
    w = 2 * np.pi * np.asarray(n, float) / 365.25
    return np.stack([np.ones_like(w)] + [f(k * w) for k in range(1, nh + 1) for f in (np.cos, np.sin)], -1)


def midnight(store, days):
    z = np.load(Path(store) / "aam_base.npz")
    ok = np.isfinite(z["gap"][:, 0])
    n = [d8(d).timetuple().tm_yday for d in z["day"][ok]]
    c = np.linalg.lstsq(waves(n, 2), z["gap"][ok], rcond=None)[0]
    return waves([d.timetuple().tm_yday for d in days], 2) @ c


# ── model ──
def load(folder, pat, last=False):
    out, seen = [], set()
    for f in sorted(Path(folder).rglob(pat)):
        z = np.load(f)
        if "uz" not in z or f.stem in seen or len(z["uz"]) < 43 or not np.isfinite(z["uz"]).all():
            continue
        seen.add(f.stem)
        out.append((d8(str(z["start"])), np.array([column(u) for u in z["uz"]])))
    if last and out:
        new = max(s for s, _ in out)
        out = [q for q in out if q[0] == new]
    return out


def corr(a, b):
    a, b = np.ravel(a), np.ravel(b)
    return float(np.corrcoef(a, b)[0, 1])


def drift(folder, store):
    z = np.load(Path(store) / "aam_base.npz")
    truth = {d8(d): a for d, a in zip(z["day"], z["aam"])}
    runs = [r for r in load(folder, "h[12]*.npz") if 1991 <= r[0].year <= 2020]
    if len(runs) < 25:
        raise SystemExit(f"only {len(runs)} past years")
    nd = min(len(a) for _, a in runs)
    leads = [k for k in range(nd) if sum(s + k * DAY in truth for s, _ in runs) >= 25]
    err = np.array([np.mean([a[k] - truth[s + k * DAY] for s, a in runs if s + k * DAY in truth], 0) for k in leads])
    X = lambda k: np.stack([np.asarray(k, float) / nd, (np.asarray(k, float) / nd) ** 2], -1)      # noqa: E731  (starts from ERA5, so no error at day 0)
    D = X(np.arange(nd)) @ np.linalg.lstsq(X(leads), err, rcond=None)[0]
    D[:, 1:-1] = 0.25 * D[:, :-2] + 0.5 * D[:, 1:-1] + 0.25 * D[:, 2:]
    log("drift of global AAM, days 7/21/42: " + ", ".join(f"{glob(D[i]):+.2f}" for i in (7, 21, 42)) + " sigma")
    P = {w: {"f": [], "o": [], "df": [], "do": []} for w in range(6)}
    for s, a in runs:
        a = a - D
        for k in range(1, nd):
            v = s + k * DAY
            w = (k - 1) // 7
            if v not in truth or w > 5:
                continue
            c = CLIM[core.doy_index(v)]
            P[w]["f"].append(a[k] - c)
            P[w]["o"].append(truth[v] - c)
            if k >= 5 and v - 5 * DAY in truth:
                dc = c - CLIM[core.doy_index(v - 5 * DAY)]
                P[w]["df"].append(a[k] - a[k - 5] - dc)
                P[w]["do"].append(truth[v] - truth[v - 5 * DAY] - dc)
    skill, band = [], np.abs(LATS) <= 80
    W = np.sqrt(DPHI)[band]                                    # every bit of angular momentum counts the same
    for w in range(6):
        q = {k: np.array(v) for k, v in P[w].items()}
        m = lambda x: x - x.mean(0)                             # noqa: E731  only year-to-year skill counts
        sk = [corr(m(glob(q["f"])), m(glob(q["o"]))), corr(m(glob(q["df"])), m(glob(q["do"]))), corr(m(q["f"])[:, band] * W, m(q["o"])[:, band] * W), corr(m(q["df"])[:, band] * W, m(q["do"])[:, band] * W)]
        skill.append(sk)
        log(f"week {w + 1}: {len(q['f'])} checks; global AAM {sk[0]:.2f}, its 5-day change {sk[1]:.2f}; by latitude: AAM {sk[2]:.2f}, change {sk[3]:.2f}; "
            f"spread of global AAM {glob(q['f']).std():.2f} vs real {glob(q['o']).std():.2f}; mean {glob(q['f']).mean():+.2f} vs {glob(q['o']).mean():+.2f}")
    np.savez_compressed(f"aam_drift_{runs[0][0]:%m%d}.npz", drift=D, skill=np.array(skill), years=[s.year for s, _ in runs])


def drift_for(start, store):
    doy = lambda d: d.timetuple().tm_yday                     # noqa: E731
    c = [((doy(date(2001, int(f.stem[-4:-2]), int(f.stem[-2:]))) - doy(start) + 182) % 365 - 182, f) for f in sorted(Path(store).glob("aam_drift_*.npz"))]
    if not c:
        raise SystemExit("no drift file")
    lo, hi = max([g for g in c if g[0] <= 0], default=None), min([g for g in c if g[0] > 0], default=None)
    pick = [g for g in (lo, hi) if g and abs(g[0]) <= 40] or [min(c, key=lambda g: abs(g[0]))]
    t = [1.0] if len(pick) == 1 else [pick[1][0] / (pick[1][0] - pick[0][0]), -pick[0][0] / (pick[1][0] - pick[0][0])]
    log("drift: " + ", ".join(f"{g[1].stem} x {w:.2f}" for g, w in zip(pick, t)))
    z = [np.load(g[1]) for g in pick]
    return sum(w * q["drift"] for w, q in zip(t, z)), sum(w * q["skill"] for w, q in zip(t, z))


def five(a, ax):
    return np.apply_along_axis(lambda v: np.convolve(v, np.ones(5) / 5, "valid"), ax, a)


STAGE = ["Low", "Rising", "High", "Falling", "Near normal"]
SCOL = ["#41609f", "#e3b25f", "#b8482f", "#7fa9a0", "#e4e4d8"]


def stages(m, t):
    s = np.where(np.abs(m) >= np.abs(t), np.where(m > 0, 2, 0), np.where(t > 0, 1, 3))
    return np.where(np.hypot(m, t) < 1, 4, s)


def compute(runs, store):
    R = load(runs, "m[0-9]*.npz", True)
    ne = len(R)
    if ne < 15:
        raise SystemExit(f"only {ne} members with winds by latitude")
    start = R[0][0]
    D, skill = drift_for(start, store)
    nd = min(min(len(a) for _, a in R), len(D))
    A = np.array([a[:nd] for _, a in R]) - D[:nd]              # like ERA5 at 00 UTC
    A = (A[:, :-1] + A[:, 1:]) / 2                             # daily means, starting with the start day
    fd = [start + i * DAY for i in range(nd - 1)]
    A = A - midnight(store, fd) - np.array([CLIM[core.doy_index(d)] for d in fd])
    obs, _ = core.read_obs()
    obs = {d: v * STD[core.doy_index(d)] for d, v in obs.items() if d < start}
    last = max(obs)
    if (start - last).days > 5:
        raise SystemExit(f"observations end {last}")
    have = [d for d in sorted(obs) if d >= start - (BACK + 3) * DAY]
    # line the forecast up with the observed track; the shift fades out over the first two weeks
    est = obs[last] + (obs[last] - obs[last - DAY]) * 0.5
    off = est - A[:, 0].mean(0)
    log(f"start less observed: global {-glob(off):+.2f} sigma, by latitude {np.abs(off * MPH)[np.abs(LATS) < 80].mean():.2f} mph")
    A = A + off * np.exp(-np.arange(nd - 1) / 5)[:, None]
    days = [have[0] + i * DAY for i in range((fd[-1] - have[0]).days + 1)]
    past = np.array([np.interp([d.toordinal() for d in days if d < start], [d.toordinal() for d in have], np.array([obs[d][j] for d in have])) for j in range(len(LATS))]).T
    full = five(np.concatenate([np.repeat(past[None], ne, 0), A], 1), 1)
    return ne, start, days[2:-2], full, skill


def plot(runs, store, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from scipy.ndimage import gaussian_filter
    from subs_maps import INK, OURS, PAPER, QUIET, fig_text
    plt.rcParams.update({"font.family": "DejaVu Sans", "figure.facecolor": PAPER, "savefig.dpi": 120})
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    ne, start, days, F, skill = compute(runs, store)
    W = F * MPH                                                # average wind, mph from normal
    T = np.gradient(W, axis=1) * 7                             # change, mph per week
    GM = glob(F)
    GT = np.gradient(GM, axis=1) * SIG_M / 86400 / SIG_T
    k0 = days.index(start)
    lead = np.array([(d - start).days for d in days])
    log("skill by week (global level, global change, level by latitude, change by latitude): " + "; ".join(" ".join(f"{v:.2f}" for v in s) for s in skill))
    good = 0
    while good < 6 and skill[good][0] >= 0.5:
        good += 1
    fine = 0                                                   # the shading: change at each latitude
    while fine < 6 and skill[fine][3] >= 0.5:
        fine += 1

    H = 12.6
    fig = plt.figure(figsize=(12, H))
    fig_text(fig, "Where the westerlies are speeding up and slowing down",
             f"Observed, then {ne} forecasts from AIFS-SUBS, ECMWF's AI sub-seasonal model, run by us on {start:%B} {start.day}, {start.year}. 5-day averages.",
             OURS + " Observed: ERA5 and GFS. Normal: 1980-2010.")
    yy = lambda la: np.deg2rad(la) / 2 + np.sin(2 * np.deg2rad(la)) / 4      # noqa: E731  equal height = equal say in the global total
    ax = fig.add_axes([0.075, 0.485, 0.905, 0.428])
    m, se = T.mean(0), T.std(0, ddof=1) * np.sqrt(1 / ne + 1 / 30)
    clear = np.where(lead[:, None] < 0, 9, np.abs(m) / np.maximum(1.64 * se, 1e-6))
    m = gaussian_filter(m, (0.5, 0.5))
    show = np.where(gaussian_filter(np.minimum(clear, 3), (1, 0.7)) > 1, m, 0)
    lv = [-8, -5, -3, -2, -1, -0.5, 0.5, 1, 2, 3, 5, 8]
    cols = ["#123f3c", "#1f5f5b", "#3c837d", "#6ea9a2", "#a4cdc6", "#d5e8e3", "#fffefa", "#f8e6c4", "#efc887", "#e0a04c", "#c67526", "#984d17", "#632e0f"]
    cm = ListedColormap(cols[1:-1])
    cm.set_under(cols[0])
    cm.set_over(cols[-1])
    im = ax.contourf(days, yy(LATS), show.T, levels=lv, cmap=cm, norm=BoundaryNorm(lv, 11), extend="both")
    lvl = gaussian_filter(W.mean(0), (0.7, 0.7))
    ax.contour(days, yy(LATS), lvl.T, levels=[3, 8], colors="#b3261e", linewidths=[1.1, 2])
    ax.contour(days, yy(LATS), lvl.T, levels=[-8, -3], colors="#27418c", linewidths=[2, 1.1], linestyles="solid")
    tk = [-60, -45, -30, -15, 0, 15, 30, 45, 60]
    ax.set_yticks(yy(np.array(tk)), [f"{abs(v)}{'N' if v > 0 else 'S'}" if v else "Equator" for v in tk], fontsize=10.5)
    ax.set_ylim(yy(-70), yy(70))
    ax.axhline(0, color="#8d978c", lw=0.7, ls=":")
    ax.axhline(yy(40), color=QUIET, lw=0.9, ls="--")
    ax.text(days[2], yy(40.6), "Philadelphia", fontsize=9.5, color=INK, va="bottom", bbox=dict(fc="#fffefa", ec="none", pad=1.5, alpha=0.85))
    cb = fig.colorbar(im, cax=fig.add_axes([0.30, 0.442, 0.40, 0.012]), orientation="horizontal", ticks=lv)
    cb.ax.set_xticklabels([f"{v:+g}" for v in lv], fontsize=9.5, color=INK)
    cb.ax.tick_params(length=0)
    cb.outline.set_edgecolor("#aeb8a8")
    fig.text(0.29, 0.448, "Slowing", ha="right", va="center", fontsize=11, weight="bold", color="#1f5f5b")
    fig.text(0.71, 0.448, "Speeding up", ha="left", va="center", fontsize=11, weight="bold", color="#984d17")
    fig.text(0.79, 0.448, "mph per week", ha="left", va="center", fontsize=9.5, color=QUIET, transform=fig.transFigure).set_position((0.83, 0.448))
    fig.text(0.075, 0.413, "Lines: winds already faster (red) or slower (blue) than normal by 3 mph (thin) and 8 mph (thick). White: no clear signal. Taller bands count more in the global total.", fontsize=9.6, color=INK)

    bx = fig.add_axes([0.075, 0.195, 0.905, 0.18])
    o = lead <= 0
    p = lead >= 0
    q = np.percentile(GM, [10, 25, 50, 75, 90], axis=0)
    dd = np.array(days)
    bx.axhline(0, color="#8d978c", lw=1)
    bx.fill_between(dd[p], q[0][p], q[4][p], color="#c9b48d", alpha=0.35, lw=0)
    bx.fill_between(dd[p], q[1][p], q[3][p], color="#c9b48d", alpha=0.65, lw=0)
    bx.plot(dd[p], q[2][p], color="#8a5a1c", lw=2.6)
    bx.plot(dd[lead <= 0], np.r_[GM[0][lead < 0], q[2][lead == 0]], color=INK, lw=2.4)
    every = np.r_[q[0], q[4], GM[0][o]]
    top, bot = max(1.5, every.max() + 0.5), min(-1.5, every.min() - 0.5)
    bx.set_ylim(bot, top)
    bx.set_yticks(range(int(np.ceil(bot)), int(top) + 1), [f"{v:+d}" if v else "Normal" for v in range(int(np.ceil(bot)), int(top) + 1)], fontsize=10)
    bx.set_title("Global angular momentum: how strong the westerlies are overall, compared with normal", loc="left", fontsize=12, weight="bold", color=INK, pad=5)

    cx = fig.add_axes([0.075, 0.082, 0.905, 0.055])
    S = stages(GM, GT)
    share = np.array([(S == k).mean(0) for k in range(5)])
    order = [0, 1, 4, 2, 3]
    b = np.zeros(len(days))
    for k in order:
        cx.bar(dd, share[k] * 100, 1.0, bottom=b, color=SCOL[k], lw=0, align="center")
        b += share[k] * 100
    cx.set_ylim(0, 100)
    cx.set_yticks([0, 50, 100], ["0%", "50%", "100%"], fontsize=10)
    cx.set_title("GWO stage each day: observed, then the share of forecasts in each", loc="left", fontsize=12, weight="bold", color=INK, pad=5)
    x = 0.075
    for k, t in zip([0, 1, 2, 3, 4], ["1 Low (La Niña-like)", "2 Rising", "3 High (El Niño-like)", "4 Falling", "Near normal"]):
        fig.patches.append(plt.Rectangle((x, 0.0335), 0.013, 0.0095, transform=fig.transFigure, color=SCOL[k], lw=0))
        fig.text(x + 0.018, 0.038, t, fontsize=10.5, color=INK, va="center", weight="bold")
        x += 0.018 + 0.0098 * len(t) + 0.012
    for a in (ax, bx, cx):
        a.set_facecolor("#fffefa")
        a.set_xlim(start - BACK * DAY, days[-1])
        a.axvline(start - 0.5 * DAY, color=INK, lw=1.5)
        a.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=start.weekday(), interval=2))
        a.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
        a.tick_params(length=0, colors=INK)
        for s in a.spines.values():
            s.set_edgecolor("#aeb8a8")
    if good < 6:
        for a in (bx, cx):
            a.axvline(start + (7 * good - 0.5) * DAY, color=INK, lw=1.2, ls=(0, (2, 3)))
        bx.text(start + (7 * good) * DAY, bot + 0.04 * (top - bot), "Little skill past here in tests", fontsize=9.5, color=INK, va="bottom")
    if 0 < fine < 6:
        ax.axvline(start + (7 * fine - 0.5) * DAY, color=INK, lw=1.2, ls=(0, (2, 3)))
        ax.text(start + (7 * fine) * DAY, yy(-69), "Shading has little skill past here in tests", fontsize=9.5, color=INK, va="bottom",
                bbox=dict(fc="#fffefa", ec="none", pad=1.5, alpha=0.85))
    ax.text(start - 1.2 * DAY, yy(70) + 0.008, "Observed", ha="right", va="bottom", fontsize=11, weight="bold", color=INK)
    ax.text(start + 0.4 * DAY, yy(70) + 0.008, "Average forecast", ha="left", va="bottom", fontsize=11, weight="bold", color=INK)
    fig.savefig(out / "aam_six.png")
    plt.close(fig)

    # ── words ──
    wk = [np.where((lead >= 7 * w) & (lead < 7 * w + 7))[0] for w in range(6)]
    span = lambda i: f"{days[i[0]]:%b} {days[i[0]].day} - {days[i[-1]]:%b} {days[i[-1]].day}"      # noqa: E731
    J = {"start": f"{start:%Y-%m-%d}", "run_text": f"{start:%B} {start.day}, {start.year}", "members": ne, "trusted_weeks": good, "trusted_weeks_by_latitude": fine, "now": round(float(GM[:, k0].mean()), 2),
         "weeks": [{"dates": span(i), "aam": [round(float(v), 2) for v in np.percentile(GM[:, i].mean(1), [10, 50, 90])], "stages": {n: round(float((S[:, i] == k).mean()), 2) for k, n in enumerate(STAGE)}} for i in wk]}
    (out / "aam_six.json").write_text(json.dumps(J, indent=1))
    log(json.dumps(J))


if __name__ == "__main__":
    a = sys.argv
    {"part": lambda: part(int(a[2]), int(a[3])), "join": lambda: join(a[2]), "drift": lambda: drift(a[2], a[3]), "plot": lambda: plot(*a[2:5])}[a[1]]()
