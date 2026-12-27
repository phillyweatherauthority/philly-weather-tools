#!/usr/bin/env python3
"""Six-week polar vortex charts from our AIFS-SUBS ensemble (Stratosphere page).

  strat_six.py drift DIR STORE       past-year runs (h*.npz) in DIR -> strat_drift_MMDD.npz, and a skill check
  strat_six.py plot RUNS STORE OUT   members in RUNS -> strat_u60.png, strat_drip.png, strat.json in OUT

STORE holds strat_base.npz (ERA5 every fifth day, 1991-2020, from strat_base.py), strat_drift_*.npz and
strat_hist.npz (recent polar-cap heights from GFS analyses, topped up here).
The model's drift is its past-year average less the ERA5 average for the same dates, and is taken out.
"""
import csv
import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from subs_maps import INK, OURS, PAPER, QUIET, d8, fig_text, span, waves  # noqa: E402

LEV = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 70, 50, 30, 10, 5, 2]
K10 = LEV.index(10)
BACK = 45
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/vortex/obs_history.csv"
log = lambda m: print(m, flush=True)                          # noqa: E731
doy = lambda d: d.timetuple().tm_yday                         # noqa: E731


class Normal:
    """ERA5 1991-2020 average and spread through the year, as smooth waves."""
    def __init__(self, store):
        z = np.load(Path(store) / "strat_base.npz")
        self.days = [d8(d) for d in z["day"]]
        n = np.array([doy(d) for d in self.days])
        self.raw = {k: z[k].astype(float) for k in ("u60", "pcz")}
        self.c, self.s = {}, {}
        for k, a in self.raw.items():
            self.c[k] = np.linalg.lstsq(waves(n, 5), a, rcond=None)[0]
            r = (a - waves(n, 5) @ self.c[k]) ** 2
            self.s[k] = np.linalg.lstsq(waves(n, 3), r, rcond=None)[0]

    def mean(self, k, days):
        return waves([doy(d) for d in days], 5) @ self.c[k]

    def sd(self, k, days):
        v = waves([doy(d) for d in days], 3) @ self.s[k]
        return np.sqrt(np.maximum(v, 0.15 * self.raw[k].var(0)))


def load(folder, pat, only_last=False):
    out, seen = [], set()
    for f in sorted(Path(folder).rglob(pat)):
        z = np.load(f)
        if "pcz" not in z or f.stem in seen or len(z["pcz"]) < 42 or not np.isfinite(z["pcz"]).all():
            continue
        seen.add(f.stem)
        out.append((d8(str(z["start"])), {k: z[k].astype(float) for k in ("u60", "pcz", "hf100")}))
    if only_last and out:
        last = max(s for s, _ in out)
        out = [q for q in out if q[0] == last]
    return out


def drift(folder, store):
    N, runs = Normal(store), [r for r in load(folder, "h[12]*.npz") if 1991 <= r[0].year <= 2020]
    if len(runs) < 25:
        raise SystemExit(f"only {len(runs)} past years")
    nd = min(len(r["pcz"]) for _, r in runs)
    lead = np.arange(1, nd + 1)
    X = np.c_[np.ones(nd), lead, lead ** 2] / [1, nd, nd ** 2]
    out = {}
    for k in ("u60", "pcz"):
        d = np.mean([r[k][:nd] - N.mean(k, [s + timedelta(days=int(i)) for i in lead]) for s, r in runs], 0)
        out[k] = (X @ np.linalg.lstsq(X, d, rcond=None)[0]).astype(np.float32)
    out["hf100"] = np.mean([r["hf100"][:nd] for _, r in runs], 0).astype(np.float32)
    log("drift of the 10 mb wind, days 7/21/42: " + ", ".join(f"{out['u60'][i, K10]:+.1f}" for i in (6, 20, 41)))
    truth = {d: i for i, d in enumerate(N.days)}
    P = {w: [] for w in range(6)}
    rev = [0, 0]
    for s, r in runs:
        for i in range(nd):
            v = s + timedelta(days=i + 1)
            if v in truth and i // 7 < 6:
                c = N.mean("u60", [v])[0, K10]
                f, o = r["u60"][i, K10] - out["u60"][i, K10] - c, N.raw["u60"][truth[v], K10] - c
                P[i // 7].append((f, o))
                rev[0] += f + c < 0
                rev[1] += o + c < 0
    skill = []
    for w in range(6):
        a = np.array(P[w])
        skill.append(round(float(np.corrcoef(a.T)[0, 1]), 2))
        log(f"week {w + 1}: {len(a)} checks, correlation {skill[-1]}, miss {np.abs(a[:, 0] - a[:, 1]).mean():.1f} m/s, normal's miss {np.abs(a[:, 1]).mean():.1f}, spread {a[:, 0].std():.1f} vs real {a[:, 1].std():.1f}")
    log(f"days with reversed wind: model {rev[0]}, real {rev[1]}")
    np.savez_compressed(f"strat_drift_{runs[0][0]:%m%d}.npz", skill=skill, years=[s.year for s, _ in runs], **out)


def drift_for(start, store):
    c = []
    for f in sorted(Path(store).glob("strat_drift_*.npz")):
        m = f.stem[-4:]
        c.append(((doy(date(2001, int(m[:2]), int(m[2:]))) - doy(start) + 182) % 365 - 182, f))
    if not c:
        raise SystemExit("no drift file")
    lo, hi = max([g for g in c if g[0] <= 0], default=None), min([g for g in c if g[0] > 0], default=None)
    pick = [g for g in (lo, hi) if g and abs(g[0]) <= 40] or [min(c, key=lambda g: abs(g[0]))]
    t = [1.0] if len(pick) == 1 else [pick[1][0] / (pick[1][0] - pick[0][0]), -pick[0][0] / (pick[1][0] - pick[0][0])]
    log("drift: " + ", ".join(f"{g[1].stem} x {w:.2f}" for g, w in zip(pick, t)))
    z = [np.load(g[1]) for g in pick]
    return {k: sum(w * q[k].astype(float) for w, q in zip(t, z)) for k in ("u60", "pcz", "hf100", "skill")}


def history(start, store):
    """Polar-cap height at each level, 00Z GFS analyses, last BACK days; kept in strat_hist.npz."""
    import requests
    from strat_vortex import decode, get
    from wind200_map import GFS, LATS
    f = Path(store) / "strat_hist.npz"
    have = {}
    if f.exists():
        z = np.load(f)
        have = {d8(d): v for d, v in zip(z["day"], z["pcz"])}
    cap = LATS >= 60
    w = np.cos(np.radians(LATS[cap]))

    def one(d):
        try:
            url = f"{GFS}/gfs.{d:%Y%m%d}/00/atmos/gfs.t00z.pgrb2.0p50.f000"
            L = [x.split(":") for x in get(url + ".idx", timeout=30).text.strip().split("\n")]
            out = []
            for q in LEV:
                i = next(i for i, p in enumerate(L) if p[3] == "HGT" and p[4] == f"{q} mb")
                a = decode(get(url, {"Range": f"bytes={L[i][1]}-{int(L[i + 1][1]) - 1}"}).content)
                out.append((a[cap].mean(1) * w).sum() / w.sum())
            return d, np.array(out)
        except Exception as e:  # noqa: BLE001
            log(f"  GFS {d}: {str(e)[:90]}")
            return d, None

    want = [start - timedelta(days=k) for k in range(BACK, -1, -1)]
    with ThreadPoolExecutor(6) as ex:
        for d, v in ex.map(one, [d for d in want if d not in have]):
            if v is not None:
                have[d] = v
    have = {d: v for d, v in sorted(have.items()) if d >= start - timedelta(days=120)}
    np.savez_compressed(f, day=[f"{d:%Y%m%d}" for d in have], pcz=np.float32(list(have.values())))
    obs = {}
    try:
        for r in csv.DictReader(io.StringIO(requests.get(RAW, timeout=30).text)):
            obs[date.fromisoformat(r["date"])] = float(r["u60"])
    except Exception as e:  # noqa: BLE001
        log(f"observed winds: {e}")
    return {d: v for d, v in have.items() if d in want}, {d: v for d, v in sorted(obs.items()) if want[0] <= d <= start}


def past_reversals(days):
    """Share of 1980-2010 winters with the 10 mb wind reversed on any of these days."""
    a = np.load(HERE.parent / "data" / "vortex_climo.npz")["u60"]
    ix = [doy(date(2000, d.month, d.day)) - 1 for d in days]
    turn = np.array(ix) < ix[0]                               # days past New Year belong to the next row
    if turn.any():
        b = np.concatenate([a[:-1][:, np.array(ix)[~turn]], a[1:][:, np.array(ix)[turn]]], 1)
    else:
        b = a[:, ix]
    return float((np.nanmin(b, 1) < 0).mean())


def plot(runs, store, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from scipy.ndimage import gaussian_filter
    plt.rcParams.update({"font.family": "DejaVu Sans", "figure.facecolor": PAPER, "savefig.dpi": 120})
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    R = load(runs, "m[0-9]*.npz", True)
    ne = len(R)
    if ne < 15:
        raise SystemExit(f"only {ne} members with stratosphere data")
    start, N, D = R[0][0], Normal(store), drift_for(R[0][0], store)
    nd = min(min(len(r["pcz"]) for _, r in R), len(D["pcz"]))
    fd = [start + timedelta(days=i) for i in range(1, nd + 1)]
    U = np.array([r["u60"][:nd, K10] for _, r in R]) - D["u60"][:nd, K10]
    Z = np.array([r["pcz"][:nd] for _, r in R]) - D["pcz"][:nd]
    cap, obs = history(start, store)
    now = list(obs.values())[-1] if obs else None
    season = start.month in (10, 11, 12, 1, 2) or (start.month == 3 and start.day <= 10)
    sub = f"{ne} forecasts from AIFS-SUBS, ECMWF's AI sub-seasonal model, run by us on {start:%B} {start.day}, {start.year}"

    # ── strength ──
    wk = [fd[7 * w:7 * w + 7] for w in range(6)]
    odds = [float((U[:, 7 * w:7 * w + 7].min(1) < 0).mean()) for w in range(6)]
    usual = [past_reversals(d) for d in wk]
    good = 3                                                  # last week whose past-year forecasts tracked the real vortex
    while good < 6 and D["skill"][good] >= 0.5:
        good += 1
    log(f"skill by week {np.round(D['skill'], 2).tolist()}: trusted through week {good}")
    ng = 7 * good
    any_, any_u = float((U[:, :ng].min(1) < 0).mean()), past_reversals(fd[:ng])
    x0 = start - timedelta(days=BACK)
    days = [x0 + timedelta(days=i) for i in range(BACK + nd + 1)]
    ix = [doy(date(2000, d.month, d.day)) - 1 for d in days]
    from strat_vortex import climo_stats
    cs = climo_stats()
    H = 9.6
    fig = plt.figure(figsize=(12, H))
    fig_text(fig, "Polar vortex strength, the next six weeks", sub, OURS)
    ax = fig.add_axes([0.07, 0.385, 0.91, 0.5])
    ax.set_facecolor(PAPER)
    ax.fill_between(days, cs["p10"][ix], cs["p90"][ix], color="#e9e9dc", lw=0)
    ax.plot(days, cs["mean"][ix], color="#8d978c", lw=1.4, ls="--")
    ax.axhline(0, color="#c4483a", lw=1.5)
    head = lambda a: np.r_[now, a] if now is not None else a          # noqa: E731
    fx = ([start] if now is not None else []) + fd
    for m in U:
        ax.plot(fx, head(m), color="#5f88bb", lw=0.7, alpha=0.4)
    q = np.percentile(U, [10, 50, 90], axis=0)
    ax.fill_between(fx, head(q[0]), head(q[2]), color="#5f88bb", alpha=0.22, lw=0)
    ax.plot(fx, head(q[1]), color="#1f3f77", lw=3)
    ax.plot(list(obs), list(obs.values()), color=INK, lw=2.6)
    lo, hi = min(-14, U.min() - 3), max(62, U.max() + 3, cs["p90"][ix].max() + 3)
    ax.set_ylim(lo, hi)
    ax.set_xlim(days[0], days[-1])
    ax.axvline(start, color="#aeb8a8", lw=1, ls=":")
    ax.text(days[1], lo + 0.02 * (hi - lo), "Below the red line the wind has reversed: a major vortex breakdown", color="#c4483a", fontsize=10.5, va="bottom")
    ax.set_title("Wind around 60 N at the 10 mb level, about 19 miles up, m/s", loc="left", fontsize=12.5, weight="bold", color=INK, pad=6)
    for t, y, c in (("Observed", 0.945, INK), ("Each forecast, and where 8 in 10 fall", 0.895, "#5f88bb"), ("Middle forecast", 0.845, "#1f3f77"), ("Normal, and its usual range (1980-2010)", 0.795, "#77806f")):
        ax.text(0.015, y, t, transform=ax.transAxes, fontsize=10.5, color=c, weight="bold", va="center")
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=start.weekday(), interval=2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
    bx = fig.add_axes([0.07, 0.115, 0.91, 0.19])
    bx.set_facecolor(PAPER)
    top = max(20, 125 * max(max(odds), max(usual)))
    for i in range(6):
        bx.bar(i, odds[i] * 100, 0.5, color="#c4483a" if i < good else "#e6bdb2")
        bx.plot([i - 0.36, i + 0.36], [usual[i] * 100] * 2, color=INK, lw=1.8, ls="--")
        bx.text(i, max(odds[i], usual[i]) * 100 + top * 0.03, f"{odds[i] * 100:.0f}%", ha="center", fontsize=12, weight="bold", color=INK)
    bx.set_ylim(0, top)
    bx.set_xlim(-0.5, 5.5)
    bx.set_xticks(range(6), [span(w[0], w[-1]) for w in wk], fontsize=11, weight="bold", color=INK)
    bx.set_title("Chance the wind is reversed at some point in the week, percent", loc="left", fontsize=12.5, weight="bold", color=INK, pad=6)
    for a in (ax, bx):
        a.tick_params(length=0, colors=INK)
        a.grid(axis="y", color="#d9dccf", lw=0.7)
        a.set_axisbelow(True)
        for s in a.spines.values():
            s.set_visible(False)
    fig.text(0.07, 0.048, "Dashed: how often it happened in the same week in 1980-2010." + (" Pale bars: in tests on 30 past winters, forecasts this far out had little skill." if good < 6 else ""), fontsize=10, color=INK)
    fig.savefig(out / "strat_u60.png")
    plt.close(fig)

    # ── from the top down ──
    A = (Z - N.mean("pcz", fd)) / N.sd("pcz", fd)
    m, se = A.mean(0), A.std(0, ddof=1) / np.sqrt(ne)
    clear = np.abs(m) / (1.64 * np.sqrt(se ** 2 + 1 / 60))    # above 1: more than chance (30 past years are a small sample too)
    pd_ = list(cap)
    past = (np.array([cap[d] for d in pd_]) - N.mean("pcz", pd_)) / N.sd("pcz", pd_)
    H = 7.6
    fig = plt.figure(figsize=(12, H))
    fig_text(fig, "Is the vortex reaching the ground?", sub, OURS + " Before the line: GFS analyses. Normal: ERA5 1991-2020.")
    fig.text(0.02, 1 - 0.92 / H, "Air pressure over the Arctic (north of 60 N) at every height, compared with normal. When orange spreads down to the bottom,\nthe weak vortex is reaching our weather, which tips the odds toward cold in the East.",
             fontsize=11, color=INK, va="top", linespacing=1.4)
    ax = fig.add_axes([0.075, 0.2, 0.835, 0.585])
    ax.set_facecolor("#fffefa")
    lv = [-3, -2, -1.5, -1, -0.5, -0.25, 0.25, 0.5, 1, 1.5, 2, 3]
    cols = ["#1c2a63", "#2a3f80", "#41609f", "#6c93c0", "#a0bfd8", "#d0e0e8", "#fffefa", "#f9e7cf", "#f2c596", "#e39a5f", "#c96a3c", "#97401f", "#6b2411"]
    cm = ListedColormap(cols[1:-1])
    cm.set_under(cols[0])
    cm.set_over(cols[-1])
    nm = BoundaryNorm(lv, 11)
    y = -np.log(LEV)
    mm, cc = gaussian_filter(m, (1.5, 0.4)), gaussian_filter(clear, (2, 0.6))
    im = ax.contourf(pd_, y, gaussian_filter(past, (0.6, 0.3)).T, levels=lv, cmap=cm, norm=nm, extend="both")
    ax.contourf([start] + fd, y, np.where(np.r_[cc[:1], cc] > 1, np.r_[past[-1:] if pd_ and pd_[-1] == start else mm[:1], mm], 0).T, levels=lv, cmap=cm, norm=nm, extend="both")
    ax.axvline(start, color=INK, lw=1.6)
    ax.text(mdates.date2num(start) - 0.6, -np.log(2.35), "Observed", ha="right", fontsize=11, weight="bold", color=INK, va="center")
    ax.text(mdates.date2num(start) + 0.6, -np.log(2.35), "Average forecast", ha="left", fontsize=11, weight="bold", color=INK, va="center")
    ax.axhline(-np.log(250), color="#56645a", lw=1, ls="--")
    ax.text(mdates.date2num(fd[-1]) + 0.8, -np.log(250), "Jet stream", fontsize=10, color=QUIET, va="center")
    tk = [1000, 500, 250, 100, 50, 10, 2]
    ax.set_yticks([-np.log(v) for v in tk], ["Ground", "3 miles", "6 miles", "10 miles", "13 miles", "19 miles", "27 miles"], fontsize=10.5)
    ax.set_xlim(x0, fd[-1])
    ax.set_ylim(-np.log(1000), -np.log(2))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=start.weekday(), interval=2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
    ax.tick_params(length=0, colors=INK)
    for s in ax.spines.values():
        s.set_edgecolor("#aeb8a8")
    cb = fig.colorbar(im, cax=fig.add_axes([0.28, 0.108, 0.43, 0.022]), orientation="horizontal", ticks=[-2, -1, 0, 1, 2] if 0 in lv else [-2, -1, -0.25, 0.25, 1, 2])
    cb.ax.set_xticklabels(["-2", "-1", "", "", "+1", "+2"], fontsize=10, color=INK)
    cb.ax.tick_params(length=0)
    cb.outline.set_edgecolor("#aeb8a8")
    fig.text(0.27, 0.119, "Lower: strong vortex", ha="right", va="center", fontsize=11, weight="bold", color="#41609f")
    fig.text(0.72, 0.119, "Higher: weak vortex", ha="left", va="center", fontsize=11, weight="bold", color="#c96a3c")
    fig.text(0.02, 0.038, "Units: typical swings (standard deviations). White: no clear signal. An average of many forecasts always fades with time, so later colors look weaker.", fontsize=9.6, color=INK)
    fig.savefig(out / "strat_drip.png")
    plt.close(fig)

    # ── words ──
    n10 = N.mean("u60", fd)[:, K10]
    late = slice(14, ng)
    a, b = float(np.median(U[:, late])), float(n10[late].mean())
    spd = "weaker than" if a < b - 4 else "stronger than" if a > b + 4 else "close to"
    T, end = [], f"{fd[ng - 1]:%B} {fd[ng - 1].day}"
    if season:
        T.append(["Strength", (f"The wind is {now:.0f} m/s now. " if now is not None else "") + f"The middle forecast averages {a:.0f} m/s from {fd[14]:%B} {fd[14].day} to {end}, {spd} the normal of {b:.0f}."])
        T.append(["Chance of a breakdown", f"{round(any_ * ne)} of {ne} forecasts ({any_ * 100:.0f}%) reverse the wind at some point by {end}. In 1980-2010 it happened in {any_u * 100:.0f}% of years over the same {good} weeks."])
        low = [LEV.index(v) for v in (1000, 925, 850, 700, 600, 500)]
        g, c = float(m[14:ng][:, low].mean()), float(clear[14:ng][:, low].mean())
        wks = "week 3" if good == 3 else ("weeks 3 and 4" if good == 4 else f"weeks 3 to {good}")
        say = f"no clear sign of the vortex steering our weather in {wks}" if c < 1 or abs(g) < 0.35 else f"a weak-vortex signal reaching the lower atmosphere in {wks}, which tips the odds toward cold in the East" if g > 0 else \
            f"a strong-vortex signal in the lower atmosphere in {wks}, which tips the odds toward mild in the East"
        T.append(["At ground level", f"The average forecast shows {say}."])
    else:
        T.append(["Season", "The vortex breaks up each spring and forms again in the fall, so a reversed wind at this time of year is normal and not a warning sign."])
    J = {"start": f"{start:%Y-%m-%d}", "run_text": f"{start:%B} {start.day}, {start.year}", "members": ne, "now": now, "weeks": [span(w[0], w[-1]) for w in wk], "reversed": [round(v, 2) for v in odds],
         "usual": [round(v, 2) for v in usual], "trusted_weeks": good, "any": round(any_, 2), "any_usual": round(any_u, 2), "median": [round(float(np.median(U[:, 7 * w:7 * w + 7])), 1) for w in range(6)], "normal": [round(float(n10[7 * w:7 * w + 7].mean()), 1) for w in range(6)], "text": T}
    (out / "strat.json").write_text(json.dumps(J, indent=1))
    log(json.dumps(J))


if __name__ == "__main__":
    {"drift": drift, "plot": plot}[sys.argv[1]](*sys.argv[2:])
