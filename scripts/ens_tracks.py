#!/usr/bin/env python3
"""Ensemble storm tracks for the Model Lab.

Finds the surface low in every ensemble member's sea-level pressure every 6 hours, links
the positions into tracks, and groups members that carry the same storm to draw a mean track.
  aifs  ECMWF AIFS ensemble, 50 members (CC BY 4.0)
  gefs  NOAA GEFS, control + 30 members
Writes out/tracks/<ensemble>.json. Only pressure is downloaded, one small piece per member and step.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter, minimum_filter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from pattern_drivers import idx_range  # noqa: E402
from viewer_build import GEFS, Fetcher, Target, exists  # noqa: E402
from wind200_map import ECMWF, get, log  # noqa: E402

GRID = dict(lat0=20.0, lat1=60.0, lon0=-112.0, lon1=-42.0, step=0.5)
HOURS = list(range(0, 241, 6))
MAX_STEP_KM = 750        # farthest a low may move in 6 hours (about 68 kt)
MIN_POINTS = 4           # shorter tracks are noise
DEPTH = 2.0              # mb a low must sit below its surroundings (about 5 degrees out)
SAME_STORM_KM = 700      # members this close on average carry the same storm
OUT = Path("out/tracks")


def km(a, b):
    la1, lo1, la2, lo2 = np.radians([a[0], a[1], b[0], b[1]])
    h = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * np.arcsin(np.sqrt(h))


def find_lows(p, T):
    """[(lat, lon, mb)] of closed-ish lows in one pressure field (mb)."""
    s = gaussian_filter(p, 1.5, mode="nearest")
    r = int(3 / T.g["step"])
    is_min = (s == minimum_filter(s, size=2 * r + 1, mode="nearest")) & (s < 1016)
    out = []
    n = int(5 / T.g["step"])
    for j, i in zip(*np.where(is_min)):
        if not (3 <= j < T.ny - 3 and 3 <= i < T.nx - 3):
            continue
        if T.lons[i] < -100 and T.lats[j] < 50:          # high-terrain and desert heat lows
            continue
        ring = []
        for a in np.arange(0, 2 * np.pi, np.pi / 8):
            jj = int(round(j + n * np.sin(a)))
            ii = int(round(i + n * np.cos(a) / max(0.4, np.cos(np.radians(T.lats[j])))))
            if 0 <= jj < T.ny and 0 <= ii < T.nx:
                ring.append(s[jj, ii])
        if len(ring) >= 10 and np.mean(ring) - s[j, i] >= DEPTH:
            box = p[max(0, j - 2):j + 3, max(0, i - 2):i + 3]

            def off(a, b, c):                             # parabola through three points: sub-grid center
                d = a - 2 * b + c
                return float(np.clip(0.5 * (a - c) / d, -0.5, 0.5)) if d > 1e-6 else 0.0
            dj, di = off(s[j - 1, i], s[j, i], s[j + 1, i]), off(s[j, i - 1], s[j, i], s[j, i + 1])
            out.append((round(float(T.lats[j]) - dj * T.g["step"], 2), round(float(T.lons[i]) + di * T.g["step"], 2),
                        float(np.nanmin(box))))
    return out


def link(lows):
    """{hour: lows} for one member -> list of tracks [[hour, lat, lon, mb], ...]."""
    done, live = [], []
    for h in HOURS:
        cur = lows.get(h)
        if cur is None:                                   # a missing file: carry on after it
            continue
        pairs = []
        for a, tr in enumerate(live):
            l1 = tr[-1]
            gap = (h - l1[0]) / 6
            guess = (l1[1], l1[2])
            if len(tr) > 1:                               # expect it to keep about the same motion
                l0 = tr[-2]
                k = 0.7 * gap / max(1, (l1[0] - l0[0]) / 6)
                guess = (l1[1] + k * (l1[1] - l0[1]), l1[2] + k * (l1[2] - l0[2]))
            for b, c in enumerate(cur):
                if km((l1[1], l1[2]), c) <= MAX_STEP_KM * gap and abs(c[2] - l1[3]) <= 20 * gap:
                    pairs.append((km(guess, c) + 15 * abs(c[2] - l1[3]), a, b))
        used_a, used_b = set(), set()
        for d, a, b in sorted(pairs):
            if a in used_a or b in used_b or d > 900:
                continue
            live[a].append([h, *cur[b]])
            used_a.add(a)
            used_b.add(b)
        keep = []
        for a, tr in enumerate(live):
            (keep if a in used_a or h - tr[-1][0] < 12 else done).append(tr)   # may vanish for one step
        live = keep + [[[h, *c]] for b, c in enumerate(cur) if b not in used_b]
    return [t for t in done + live if len(t) >= MIN_POINTS]


def separation(a, b):
    """Mean distance (km) between two tracks at shared hours, or None if they barely overlap."""
    pb = {q[0]: q for q in b}
    d = [km((q[1], q[2]), (pb[q[0]][1], pb[q[0]][2])) for q in a if q[0] in pb]
    return float(np.mean(d)) if len(d) >= 3 else None


def mean_tracks(members):
    """Group member tracks by storm; mean position while at least 40% of the members have it."""
    pool = [(m, t) for m, ts in members.items() for t in ts]
    n_mem, out = len(members), []
    sep = {}
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            if pool[i][0] != pool[j][0]:
                s = separation(pool[i][1], pool[j][1])
                if s is not None and s <= SAME_STORM_KM:
                    sep[(i, j)] = sep[(j, i)] = s
    left = set(range(len(pool)))
    while left:
        def group(i):
            best = {pool[i][0]: (0.0, i)}
            for j in left:
                if (i, j) in sep:
                    m = pool[j][0]
                    if m not in best or sep[(i, j)] < best[m][0]:
                        best[m] = (sep[(i, j)], j)
            return [j for _, j in best.values()]
        g = max((group(i) for i in left), key=len)
        if len(g) < 0.3 * n_mem:
            break
        pts = []
        for h in HOURS:
            q = [p for j in g for p in pool[j][1] if p[0] == h]
            if len(q) >= max(5, 0.4 * n_mem, 0.6 * len(g)):   # skip the ragged ends of the group
                a = np.array(q, float)
                pts.append([h, round(float(a[:, 1].mean()), 2), round(float(a[:, 2].mean()), 2),
                            round(float(a[:, 3].mean()), 1), len(q)])
        if len(pts) >= 3:
            out.append(pts)
        left -= set(g)
    return out


def newest(check):
    now = datetime.now(timezone.utc)
    for back in range(0, 60, 12):
        t = (now - timedelta(hours=back)).replace(minute=0, second=0, microsecond=0)
        t = t.replace(hour=0 if t.hour < 12 else 12)
        if check(t):
            return t
    raise SystemExit("no complete run found")


def jobs_aifs():
    def base(t, s):
        return f"{ECMWF}/{t:%Y%m%d}/{t:%H}z/aifs-ens/0p25/enfo/{t:%Y%m%d%H}0000-{s}h-enfo-pf"
    init = newest(lambda t: exists(base(t, 240) + ".index"))

    def step(s):
        rows = []
        try:
            for ln in get(base(init, s) + ".index", tries=3).text.splitlines():
                if ln.startswith("{"):
                    r = json.loads(ln)
                    if r.get("param") == "msl":
                        rows.append((int(r["number"]), s, base(init, s) + ".grib2",
                                     f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"))
        except Exception as e:  # noqa: BLE001
            log(f"aifs {s} h index failed: {str(e)[:60]}")
        return rows
    with ThreadPoolExecutor(6) as ex:
        return init, [r for rows in ex.map(step, HOURS) for r in rows]


def jobs_gefs():
    names = ["gec00"] + [f"gep{n:02d}" for n in range(1, 31)]

    def url(t, m, s):
        return f"{GEFS}/gefs.{t:%Y%m%d}/{t:%H}/atmos/pgrb2ap5/{m}.t{t:%H}z.pgrb2a.0p50.f{s:03d}"
    init = newest(lambda t: all(exists(url(t, m, 240) + ".idx") for m in ("gec00", "gep30")))

    def one(ms):
        n, s = ms
        try:
            rng = idx_range(get(url(init, names[n], s) + ".idx", tries=3).text, ":PRMSL:mean sea level:")
            return (n, s, url(init, names[n], s), rng) if rng else None
        except Exception:  # noqa: BLE001
            return None
    with ThreadPoolExecutor(12) as ex:
        return init, [r for r in ex.map(one, [(n, s) for n in range(31) for s in HOURS]) if r]


def run(name, jobs, label, credit):
    init, todo = jobs()
    want = len({j[0] for j in todo})
    log(f"{name} {init:%Y-%m-%d %HZ}: {len(todo)} fields, {want} members")
    T = Target(GRID)
    F = Fetcher(T)

    def one(j, tries=1):
        for k in range(tries):
            if k:
                time.sleep(2 * k)
            a = F.grab(j[2], j[3])
            if a is not None:
                return j[0], j[1], find_lows(a / 100.0, T)
        return j[0], j[1], None
    first = one(todo[0], 4)
    with ThreadPoolExecutor(8) as ex:
        res = [first] + list(ex.map(one, todo[1:]))
    miss = {(m, h) for m, h, l in res if l is None}
    if miss:                                              # busy server: go back for these gently
        again = [j for j in todo if (j[0], j[1]) in miss]
        r = F.sess.get(again[0][2], headers={"Range": again[0][3]}, timeout=60)
        log(f"{name}: {len(miss)} downloads failed (e.g. HTTP {r.status_code} at {again[0][1]} h: {r.content[:160]!r}), hours {sorted({h for _, h in miss})}")
        if len(miss) > 0.5 * len(todo):
            raise SystemExit(f"{name}: most downloads failed")
        with ThreadPoolExecutor(3) as ex:
            res = [x for x in res if x[2] is not None] + list(ex.map(lambda j: one(j, 3), again))
    lows = {}
    for m, h, l in res:
        if l is not None:
            lows.setdefault(m, {})[h] = l
    lows = {m: v for m, v in lows.items() if len(v) >= 0.9 * len(HOURS)}
    if len(lows) < 0.8 * want or want < 20:
        got = sorted({h for _, h, l in res if l is not None})
        raise SystemExit(f"{name}: only {len(lows)} of {want} members complete, hours with data {got}")
    members = {m: link(v) for m, v in sorted(lows.items())}
    means = mean_tracks(members)
    OUT.mkdir(parents=True, exist_ok=True)
    doc = {"ensemble": name, "label": label, "init": init.strftime("%Y-%m-%dT%H:%MZ"), "run": f"{init:%Y%m%d%H}",
           "n_members": len(members), "credit": credit,
           "members": {str(m): [[[h, la, lo, round(p, 1)] for h, la, lo, p in t] for t in ts] for m, ts in members.items()},
           "means": means, "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")}
    f = OUT / f"{name}.json"
    f.write_text(json.dumps(doc, separators=(",", ":")))
    log(f"{name}: {sum(map(len, members.values()))} tracks, {len(means)} mean tracks, {f.stat().st_size // 1024} KB")
    for t in means:
        log("  mean: " + " ".join(f"{h}h({la},{lo},{p:.0f}mb,n{n})" for h, la, lo, p, n in t[::2]))


if __name__ == "__main__":
    bad = 0
    for a in (("aifs", jobs_aifs, "AIFS ensemble", "ECMWF AIFS ensemble open data (CC BY 4.0)"),
              ("gefs", jobs_gefs, "GEFS", "NOAA/NCEP GEFS")):
        try:
            run(*a)
        except (Exception, SystemExit) as e:  # noqa: BLE001
            log(f"{a[0]} failed: {str(e)[:150]}")
            bad += 1
    if bad == 2:
        raise SystemExit("no tracks built")
