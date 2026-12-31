#!/usr/bin/env python3
"""Six-week angular momentum chart from our AIFS-SUBS ensemble (Global Wind Oscillation page).

  aam_six.py part Y1 Y2           one-time ERA5 reference, every fifth day (ARCO-ERA5) -> base_Y1.npz
  aam_six.py join DIR             -> aam_base.npz
  aam_six.py drift DIR STORE      past-year runs (h*.npz) in DIR -> aam_drift_MMDD.npz, and a skill check
  aam_six.py plot RUNS STORE OUT  members in RUNS -> aam_six_grid.json (drawn by aam_six.html), aam_six.json (summary) and
                                  gwo_six.png (the same forecasts on the GWO phase diagram) in OUT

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
BACK, DAY = 60, timedelta(days=1)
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
    return ne, start, days, np.concatenate([np.repeat(past[None], ne, 0), A], 1), skill


def plot(runs, store, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    ne, start, days, F, skill = compute(runs, store)
    # standard deviations at each latitude and the cos2-weighted global mean, as on the page's other two charts
    Z = F / np.array([STD[core.doy_index(d)] for d in days])
    Z[:, :, np.abs(LATS) > 89] = 0                             # no angular momentum at the poles themselves
    w = C2 * DPHI / (C2 * DPHI).sum()
    Z5, F5 = five(Z, 1), five(F, 1)                            # change: 5-day means, so single storms do not swamp it
    days, Z = days[2:-2], Z[:, 2:-2]
    T = np.gradient(Z5, axis=1)
    lead = np.array([(d - start).days for d in days])
    k0 = days.index(start)
    log("skill by week (global level, global change, level by latitude, change by latitude): " + "; ".join(" ".join(f"{v:.2f}" for v in s) for s in skill))

    def good(c):
        n = 0
        while n < 6 and skill[n][c] >= 0.5:
            n += 1
        return n

    rnd = lambda a, n=2: np.round(np.asarray(a, float), n).tolist()      # noqa: E731
    view = lambda X, lat, gl: {"z": rnd(X.mean(0)), "global": rnd((X @ w).mean(0), 3), "spread": rnd((X @ w).std(0, ddof=1), 3), "weeks_by_latitude": good(lat), "weeks_global": good(gl)}      # noqa: E731
    G = {"start": f"{start:%Y-%m-%d}", "last_observed": f"{start - DAY:%Y-%m-%d}", "members": ne, "lats": rnd(LATS, 1), "dates": [f"{d:%Y-%m-%d}" for d in days], "anomaly": view(Z, 2, 0), "tendency": view(T, 3, 1)}
    (out / "aam_six_grid.json").write_text(json.dumps(G, separators=(",", ":")))

    GM = glob(F5)                                              # GWO scale, for the stages
    GT = np.gradient(GM, axis=1) * SIG_M / 86400 / SIG_T
    S = stages(GM, GT)
    # ── words ──
    wk = [np.where((lead >= 7 * w) & (lead < 7 * w + 7))[0] for w in range(6)]
    span = lambda i: f"{days[i[0]]:%b} {days[i[0]].day} - {days[i[-1]]:%b} {days[i[-1]].day}"      # noqa: E731
    J = {"start": f"{start:%Y-%m-%d}", "run_text": f"{start:%B} {start.day}, {start.year}", "members": ne, "trusted_weeks": good(0), "now": round(float(GM[:, k0].mean()), 2),
         "weeks": [{"dates": span(i), "aam": [round(float(v), 2) for v in np.percentile(GM[:, i].mean(1), [10, 50, 90])], "stages": {n: round(float((S[:, i] == k).mean()), 2) for k, n in enumerate(STAGE)}} for i in wk]}
    (out / "aam_six.json").write_text(json.dumps(J, indent=1))
    log(json.dumps(J))
    gwo(out / "gwo_six.png", ne, start, days, GM, GT, min(good(0), good(1)))


def gwo(path, ne, start, days, GM, GT, trust):
    """Every forecast on the GWO phase diagram, week by week, in the look of the page's 15-day one."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patheffects import withStroke
    import gwo_forecast as G
    obs = {d: v for d, v in G.observed().items() if d < start}
    track = [p for p in G.smooth_track(obs) if p[0] >= max(obs) - timedelta(days=90)]
    k0 = days.index(track[-1][0])
    trust = max(trust, 1)
    ends = [days.index(start + (7 * w + 7) * DAY) for w in range(6) if start + (7 * w + 7) * DAY in days]
    mean = [(days[k], float(GM[:, k].mean()), float(GT[:, k].mean())) for k in range(k0, ends[-1] + 1)]
    cut = ends[min(trust, len(ends)) - 1]
    col = ["#c4483a", "#e08a3c", "#c9a227", "#4f9a63", "#3f7fb5", "#6b4fa0"]
    fig, ax = plt.subplots(figsize=(8, 8.95), dpi=120)
    shown = [[(days[k], a[k], b[k]) for k in range(k0, cut + 1)] for a, b in zip(GM, GT)]
    G.frame(ax, G.limit([track, mean, *shown], 99.8))
    first = G.draw_observed(ax, track)
    a0 = k0
    for w, e in enumerate(ends[:trust]):
        for a, b in zip(GM, GT):
            ax.plot(b[a0:e + 1], a[a0:e + 1], color=col[w], lw=0.7, alpha=0.3, zorder=3)
        ax.scatter(GT[:, e], GM[:, e], s=13, color=col[w], alpha=0.75, lw=0, zorder=5)
        a0 = e
    m = np.array([(p[2], p[1]) for p in mean])
    n = cut - k0 + 1
    ax.plot(m[:n, 0], m[:n, 1], color="white", lw=5, zorder=6)
    ax.plot(m[:n, 0], m[:n, 1], color="#d62728", lw=2.4, zorder=7)
    ax.plot(m[n - 1:, 0], m[n - 1:, 1], color="#d62728", lw=1.4, ls=(0, (2, 1.6)), zorder=7)
    keys = [ax.plot([], [], color="#d62728", lw=2.4, label=f"AIFS-SUBS mean ({ne} members)")[0]]
    if len(ends) > trust:
        keys.append(ax.plot([], [], color="#d62728", lw=1.4, ls=(0, (2, 1.6)), label="Mean, little skill in tests")[0])
    for w, e in enumerate(ends):
        i = e - k0
        ax.plot(*m[i], "o", ms=9 if w < trust else 6, color=col[w], mec="black", mew=1.2 if w < trust else 0.7, zorder=8)
        keys.append(ax.plot([], [], "o", ms=6, color=col[w], label=f"{days[e]:%b} {days[e].day}")[0])
    last = ends[min(trust, len(ends)) - 1] - k0
    ax.annotate(f"{days[last + k0]:%b} {days[last + k0].day}", m[last], xytext=(8, 7), textcoords="offset points", color="#d62728", fontsize=10, zorder=10, path_effects=[withStroke(linewidth=2.5, foreground="white")])
    ax.legend(handles=first + keys, loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=4, fontsize=8.5, frameon=False)
    ax.set_title(f"Global Wind Oscillation, next six weeks, init {start:%Y-%m-%d} 00Z (5-day means)\nPhiladelphia Weather Authority", fontsize=11)
    word = ["one", "two", "three", "four", "five", "six"][trust - 1]
    fig.text(0.02, 0.01, f"Thin lines and small dots: each forecast through week {word}, dots at the end of each week. Past that, only the mean is drawn.\n"
             "Our own run of AIFS-SUBS v0.1 (ECMWF, CC BY 4.0), corrected for the model's drift. Experimental, not an official ECMWF forecast.\n"
             "Observed: ERA5 (Copernicus) + GFS. Standardized with NOAA PSL GWO scales.", fontsize=7.3, va="bottom")
    fig.subplots_adjust(bottom=0.225, top=0.925)
    fig.savefig(path)
    plt.close(fig)


if __name__ == "__main__":
    a = sys.argv
    {"part": lambda: part(int(a[2]), int(a[3])), "join": lambda: join(a[2]), "drift": lambda: drift(a[2], a[3]), "plot": lambda: plot(*a[2:5])}[a[1]]()
