#!/usr/bin/env python3
"""MJO phase forecast from our own AIFS-SUBS ensemble (scripts/aifs_subs.py).

  mjo_ai.py drift DIR            average error of the past-winter runs in DIR -> drift_MMDD.npz
  mjo_ai.py plot RUNS DATA OUT   members in RUNS, mjo_base.npz and drift_*.npz in DATA

The index is the standard RMM (Wheeler and Hendon 2004): 15S-15N cloud and wind anomalies, less the
previous 120 days (which removes El Nino), projected on the index's two patterns.
"""
import io
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
KEYS = ("olr", "u850", "u200")
INK, QUIET, PAPER = "#1e302b", "#56645a", "#fdfbf4"
log = lambda m: print(m, flush=True)                        # noqa: E731


def design(doy, nh=4):
    w = 2 * np.pi * (np.asarray(doy, float) - 1) / 365.25
    return np.stack([np.ones_like(w)] + [f(k * w) for k in range(1, nh + 1) for f in (np.cos, np.sin)], 1)


def clim(base, k, days):
    return design([d.timetuple().tm_yday for d in days]) @ base["clim_" + k]


def d8(n):
    n = int(n)
    return date(n // 10000, n // 100 % 100, n % 100)


def lowpass(a, sig=lambda j: min(5.0, 0.6 + j / 3), wn=8):
    """Smooth a (lead, lon) error field: broad waves only, and more smoothing at longer leads."""
    f = np.fft.rfft(a, axis=1)
    f[:, wn + 1:] = 0
    a = np.fft.irfft(f, a.shape[1], axis=1)
    j = np.arange(len(a))
    out = np.empty_like(a)
    for i in j:
        w = np.exp(-0.5 * ((j - i) / sig(i)) ** 2)
        X = np.stack([np.ones(len(j)), j - i], 1)            # local straight line, so the ends are not pulled in
        out[i] = np.linalg.solve(X.T @ (w[:, None] * X), X.T @ (w[:, None] * a))[0]
    return out


def drift(src, base_file):
    base = np.load(base_file)
    pos = {d8(n): i for i, n in enumerate(base["days"])}
    err = {k: [] for k in KEYS}
    mmdd = None
    for f in sorted(Path(src).rglob("h*.npz")):
        z = np.load(f)
        d = d8(str(z["start"]))
        mmdd = f"{d:%m%d}"
        idx = [pos.get(d + timedelta(days=i + 1), -1) for i in range(len(z["u850"]))]
        for k in KEYS:
            ob = base["obs_" + k][idx]
            if min(idx) >= 0 and np.isfinite(ob).all():
                err[k].append(z[k] - ob)
    out = {}
    if min(len(v) for v in err.values()) < 10:
        raise SystemExit("too few past years")
    for k in KEYS:
        e = np.stack(err[k])
        out[k] = lowpass(e.mean(0)).astype(np.float32)
        half = lowpass(e[::2].mean(0)) - lowpass(e[1::2].mean(0))
        log(f"{k}: {len(e)} years; drift rms week 1 {np.sqrt((out[k][:7] ** 2).mean()):.2f}, week 4 {np.sqrt((out[k][21:28] ** 2).mean()):.2f}, week 6 {np.sqrt((out[k][35:42] ** 2).mean()):.2f}; uncertainty {np.sqrt((half ** 2).mean()) / 2:.2f}")
    np.savez_compressed(f"drift_{mmdd}.npz", **out, years=len(err["u850"]))


def drift_for(d, folder):
    """Drift for a start date, from the nearest corrections before and after it."""
    fs = sorted(Path(folder).glob("drift_*.npz"))
    if not fs:
        raise SystemExit("no drift file")
    doy = lambda x: x.timetuple().tm_yday                    # noqa: E731
    gap = [((doy(date(2001, int(f.stem[6:8]), int(f.stem[8:10]))) - doy(d) + 182) % 365 - 182, f) for f in fs]
    lo = max([g for g in gap if g[0] <= 0], default=None, key=lambda g: g[0])
    hi = min([g for g in gap if g[0] > 0], default=None, key=lambda g: g[0])
    pick = [g for g in (lo, hi) if g and abs(g[0]) <= 40] or [min(gap, key=lambda g: abs(g[0]))]
    if len(pick) == 1:
        w = [1.0]
    else:
        t = -pick[0][0] / (pick[1][0] - pick[0][0])
        w = [1 - t, t]
    log("drift: " + ", ".join(f"{g[1].stem} ({g[0]:+d} days) x {q:.2f}" for g, q in zip(pick, w)))
    z = [np.load(g[1]) for g in pick]
    return {k: sum(q * a[k] for q, a in zip(w, z)) for k in KEYS}


def winds(days, cache):
    """850 and 200 mb zonal wind, 15S-15N, from ECMWF's own 00Z analyses. Only new days are fetched."""
    from concurrent.futures import ThreadPoolExecutor
    import eccodes
    import requests
    hosts = ("https://storage.googleapis.com/ecmwf-open-data", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com")
    got = {}
    if cache.exists():
        z = np.load(cache)
        got = {d8(n): r for n, r in zip(z["days"], z["u"])}
    S = requests.Session()

    def one(d):
        for t in range(6):
            base = f"{hosts[t % 2]}/{d:%Y%m%d}/00z/ifs/0p25/oper/{d:%Y%m%d}000000-0h-oper-fc"
            try:
                r = S.get(base + ".index", timeout=60)
                if r.status_code != 200:
                    continue
                ix = [json.loads(x) for x in r.text.splitlines()]
                out = []
                for lv in ("850", "200"):
                    q = next(x for x in ix if x["param"] == "u" and x.get("levelist") == lv)
                    b = S.get(base + ".grib2", headers={"Range": f"bytes={q['_offset']}-{q['_offset'] + q['_length'] - 1}"}, timeout=120)
                    if b.status_code != 206:
                        raise OSError(b.status_code)
                    h = eccodes.codes_new_from_message(b.content)
                    v = eccodes.codes_get_values(h).reshape(721, 1440)
                    x0 = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees")
                    eccodes.codes_release(h)
                    la = 90 - 0.25 * np.arange(721)
                    m = np.abs(la) <= 15
                    w = np.cos(np.radians(la[m]))
                    band = np.roll(w @ v[m] / w.sum(), int(round(x0 / 0.25)))
                    out.append(np.roll(band, 5)[:1440].reshape(144, 10).mean(1))       # 2.5 degree boxes centred on 0, 2.5, ...
                return d, np.array(out, np.float32)
            except (requests.RequestException, OSError, StopIteration, ValueError):
                pass
        return d, None

    todo = [d for d in days if d not in got]
    with ThreadPoolExecutor(8) as ex:
        for d, r in ex.map(one, todo):
            if r is not None:
                got[d] = r
    keep = sorted(got)[-260:]
    np.savez_compressed(cache, days=np.array([int(f"{d:%Y%m%d}") for d in keep]), u=np.stack([got[d] for d in keep]))
    log(f"winds: {len(todo)} new days, {sum(d in got for d in days)} of {len(days)} on hand")
    return got


def observed(base, last, folder, n=200):
    """Observed band anomalies for the n days up to `last`, gaps filled in time."""
    import pattern_drivers as pd
    js = pd.lat_slice(-15, 15)
    w = np.cos(np.radians(pd.LATS[js]))
    w /= w.sum()
    days = [last - timedelta(days=n - 1 - i) for i in range(n)]
    pos = {d: i for i, d in enumerate(days)}
    out, have = {}, {}
    got = winds(days, Path(folder) / "winds.npz")
    for i, k in enumerate(("u850", "u200")):
        out[k] = np.stack([got[d][i] if d in got else np.full(144, np.nan) for d in days]).astype(float)
    dd, a, src = pd.olr_recent()
    b = np.einsum("j,tjx->tx", w, a)
    an = b - clim(base, "olr", dd)
    calm = np.array([date(2024, 12, 1) <= d <= date(2026, 5, 31) for d in dd])
    if "olr_bias" in base:
        bias = base["olr_bias"]
    else:
        bias = an[calm].mean(0)                               # GFS cloud data against the NOAA record, over a stretch without a strong El Nino or La Nina
        log(f"OLR source {src}: offset {bias.mean():.1f} W/m2 from {calm.sum()} days")
    out["olr"] = np.full((n, 144), np.nan)
    for d, r in zip(dd, b - bias):
        if d in pos:
            out["olr"][pos[d]] = r
    t = np.arange(n)
    for k in KEYS:
        good = np.isfinite(out[k]).all(1)
        have[k] = max(d for d, g in zip(days, good) if g)
        for x in range(144):
            out[k][:, x] = np.interp(t, t[good], out[k][good, x])
        out[k] = out[k] - clim(base, k, days)
    log(f"observed through {have}")
    return days, out, have, bias


def index(base, obs, fc):
    """RMM1, RMM2 for the observed days (from day 120 on) and then the forecast days."""
    z = []
    for i, k in enumerate(KEYS):
        a = np.concatenate([obs[k], fc[k]]) if fc else obs[k]
        cs = np.concatenate([np.zeros((1, 144)), np.cumsum(a, 0)])
        z.append((a[120:] - (cs[120:-1] - cs[:-121]) / 120) / base["scale"][i])
    return (np.concatenate(z, 1) @ base["eof"].T) * base["amp"]


def phase(r):
    """1-8, or 0 where the MJO is weak."""
    p = (np.floor((np.degrees(np.arctan2(r[..., 1], r[..., 0])) + 180) / 45).astype(int) % 8) + 1
    return np.where(np.hypot(r[..., 0], r[..., 1]) < 1, 0, p)


def plot(runs, data, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap
    plt.rcParams.update({"font.family": "DejaVu Sans", "figure.facecolor": PAPER, "savefig.dpi": 130})
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    base = dict(np.load(Path(data) / "mjo_base.npz"))
    fs = list({f.stem: f for f in sorted(Path(runs).rglob("m[0-9]*.npz"))}.values())
    zs = [np.load(f) for f in fs]
    start = max(d8(str(z["start"])) for z in zs)
    fs, zs = zip(*[(f, z) for f, z in zip(fs, zs) if d8(str(z["start"])) == start])
    if len(zs) < 20:
        raise SystemExit(f"only {len(zs)} members")
    n = min(len(z["u850"]) for z in zs)
    valid = [start + timedelta(days=i + 1) for i in range(n)]
    dr = drift_for(start, data)
    odays, obs, have, bias = observed(base, start, data)
    M = []
    for z in zs:
        fc = {k: z[k][:n] - dr[k][:n] - clim(base, k, valid) for k in KEYS}
        M.append(index(base, obs, fc)[-n:])
    M = np.stack(M)                                           # member, day, 2
    np.savez_compressed(out / "rmm_members.npz", member=[int(f.stem[1:]) for f, z in zip(fs, zs)], rmm=M.astype(np.float32), start=f"{start:%Y%m%d}")
    keep = min(have.values())
    ob = index(base, obs, None)
    od = odays[120:]
    m = [i for i, d in enumerate(od) if d <= keep][-31:]
    ob, od = ob[m], [od[i] for i in m]
    mean = M.mean(0)
    path = np.vstack([ob[-1:], mean])
    P = phase(M)
    share = np.stack([(P == q).mean(0) for q in range(9)])    # rows: weak, 1..8

    H = 16.2
    fig = plt.figure(figsize=(11, H))
    Y = lambda f: f * 15.2 / H                                # noqa: E731
    fig.text(0.03, 1 - 0.2 / H, "MJO forecast, six weeks out", fontsize=19, weight="bold", color=INK, va="top")
    fig.text(0.03, 1 - 0.62 / H, f"AIFS-SUBS, ECMWF's AI sub-seasonal model, run by us: {len(M)} forecasts from {start:%B} {start.day}, {start.year}", fontsize=11.5, color=QUIET, va="top")
    ax = fig.add_axes([0.06, Y(0.352), 0.88, 0.88 * 11 / H])
    R = 3.6
    for a0 in range(0, 180, 45):
        c, s = np.cos(np.radians(a0)), np.sin(np.radians(a0))
        L = R / max(abs(c), abs(s))
        ax.plot([-L * c, -c], [-L * s, -s], color="#c9cfc0", lw=1)
        ax.plot([L * c, c], [L * s, s], color="#c9cfc0", lw=1)
    ax.add_patch(plt.Circle((0, 0), 1, fc="#efeee2", ec="#aeb8a8", lw=1.2, zorder=1))
    ax.text(0, 0, "Weak MJO", ha="center", va="center", fontsize=11, color="#a3ad9f", zorder=1.5)
    for q in range(1, 9):
        a = np.radians(-180 + 22.5 + 45 * (q - 1))
        ax.text(3.2 * np.cos(a), 3.2 * np.sin(a), str(q), fontsize=26, weight="bold", color="#b9c4b4", ha="center", va="center", zorder=1)
    kw = dict(fontsize=12, weight="bold", color=INK, ha="center", va="center")
    ax.text(0, -R + 0.17, "Storms over the Indian Ocean", **kw)
    ax.text(0, R - 0.17, "Storms over the western Pacific", **kw)
    ax.text(R - 0.17, 0, "Storms near Indonesia", rotation=270, **kw)
    ax.text(-R + 0.17, 0, "Storms over the Americas and Africa", rotation=90, **kw)
    col = ["#c4483a", "#e08a3c", "#c9a227", "#4f9a63", "#3f7fb5", "#6b4fa0", "#8b8b8b"]
    for r in M:
        for w in range(6):
            sl = slice(7 * w, min(7 * w + 8, n))
            ax.plot(r[sl, 0], r[sl, 1], color=col[w], lw=0.7, alpha=0.22, zorder=2)
    for w in range(6):
        i = 7 * w + 6
        ax.scatter(M[:, i, 0], M[:, i, 1], s=20, color=col[w], alpha=0.65, lw=0, zorder=3)
    ax.plot(ob[:, 0], ob[:, 1], color="#7d867c", lw=2.2, zorder=4)
    ax.scatter(ob[::-5, 0], ob[::-5, 1], s=26, color="#7d867c", zorder=4)
    ax.plot(path[:, 0], path[:, 1], color=PAPER, lw=6, zorder=5)
    ax.plot(path[:, 0], path[:, 1], color=INK, lw=3, zorder=6)
    ax.scatter(*ob[-1], s=120, marker="s", color=INK, zorder=8)
    ax.annotate(f"{od[-1]:%b} {od[-1].day}", ob[-1], xytext=(9, 9), textcoords="offset points", fontsize=11, weight="bold", color=INK, zorder=9)
    for w in range(6):
        i = 7 * w + 6
        ax.scatter(*mean[i], s=95, color=col[w], ec=INK, lw=1.6, zorder=7)
    ax.set_xlim(-R, R)
    ax.set_ylim(-R, R)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_facecolor("#fffefa")
    for s in ax.spines.values():
        s.set_color("#aeb8a8")
    for w in range(6):
        i = 7 * w + 6
        fig.text(0.075 + w * 0.146, Y(0.337), "\u25cf", fontsize=15, color=col[w], va="center")
        fig.text(0.097 + w * 0.146, Y(0.337), f"by {valid[i]:%b} {valid[i].day}", fontsize=11, color=INK, va="center")
    fig.text(0.06, Y(0.314), "Black line: average of all forecasts. Dots: where each forecast is at the end of that week. Gray: the last 30 days observed.", fontsize=10, color=QUIET, va="center")

    bx = fig.add_axes([0.24, Y(0.058), 0.62, Y(0.2)])
    order = [0, 8, 7, 6, 5, 4, 3, 2, 1]                       # weak at the bottom
    cm = LinearSegmentedColormap.from_list("s", ["#fffefa", "#cfe0cc", "#6fa886", "#1f6b52", "#0d3b2f"])
    im = bx.imshow(share[order[::-1]][::1] * 100, aspect="auto", cmap=cm, vmin=0, vmax=60, interpolation="nearest", extent=(0.5, n + 0.5, 8.5, -0.5))
    names = {0: "Weak MJO", 1: "Phase 1", 2: "Phase 2", 3: "Phase 3", 4: "Phase 4", 5: "Phase 5", 6: "Phase 6", 7: "Phase 7", 8: "Phase 8"}
    bx.set_yticks(range(9), [names[q] for q in order[::-1]], fontsize=10.5, color=INK)
    tk = [i for i in range(n) if valid[i].weekday() == 0]
    bx.set_xticks([i + 1 for i in tk], [f"{valid[i]:%b} {valid[i].day}" for i in tk], fontsize=10, color=INK)
    bx.tick_params(length=0)
    for s in bx.spines.values():
        s.set_color("#aeb8a8")
    fig.text(0.06, Y(0.281), "Which phase, day by day: share of the forecasts in each", fontsize=13.5, weight="bold", color=INK, va="center")
    cb = fig.colorbar(im, cax=fig.add_axes([0.885, Y(0.058), 0.018, Y(0.2)]), extend="max")
    cb.set_ticks([0, 20, 40, 60], labels=["0%", "20%", "40%", "60%"])
    cb.ax.tick_params(labelsize=9.5, colors=INK, length=0)
    cb.outline.set_edgecolor("#aeb8a8")
    fig.text(0.03, 0.008, "Philadelphia Weather Authority  |  Our own run of AIFS-SUBS v0.1 (ECMWF, CC BY 4.0), not an official ECMWF forecast. Index: Wheeler and Hendon (2004). Experimental.", fontsize=8.2, color=QUIET)
    fig.savefig(out / "mjo_ai.png")
    wk = []
    for w in range(6):
        sl = slice(7 * w, 7 * w + 7)
        s = share[:, sl].mean(1)
        wk.append({"dates": f"{valid[7 * w]:%b} {valid[7 * w].day} - {valid[7 * w + 6]:%b} {valid[7 * w + 6].day}", "weak": round(float(s[0]), 2), "phases": [round(float(q), 2) for q in s[1:]],
                   "mean_amp": round(float(np.hypot(*M[:, sl].mean((0, 1)))), 2)})
    J = {"start": f"{start:%Y-%m-%d}", "generated": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%MZ}", "members": len(M), "observed_to": f"{od[-1]:%Y-%m-%d}", "now": [round(float(q), 2) for q in ob[-1]],
         "mean": [[f"{d:%Y%m%d}", round(float(a), 2), round(float(b), 2)] for d, (a, b) in zip(valid, mean)], "observed": [[f"{d:%Y%m%d}", round(float(a), 2), round(float(b), 2)] for d, (a, b) in zip(od, ob)], "weeks": wk}
    (out / "mjo_ai.json").write_text(json.dumps(J, indent=0))
    log(json.dumps({k: J[k] for k in ("start", "members", "observed_to", "now", "weeks")}))


if __name__ == "__main__":
    if sys.argv[1] == "drift":
        drift(sys.argv[2], sys.argv[3])
    else:
        plot(*sys.argv[2:5])
