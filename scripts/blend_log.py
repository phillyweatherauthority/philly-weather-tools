#!/usr/bin/env python3
"""Forecast and observation logger for the PWA Blend (phillyweatherauthority.com).

Twice a day, logs what each model says for Philadelphia, day by day, so the blend can
learn each model's local biases and weight them by how they actually verify:
  forecasts.jsonl  one row per (model, run, valid date): high, low, precip, snow at the
                   grid point nearest Philadelphia; ensembles add p10/p90 and member
                   fractions. Models: ECMWF ensemble (20 of 50 members), AIFS ensemble (21),
                   ECMWF, GEFS (31), GFS, AIGFS, Canadian GEPS (21), RRFS, WOOF-NAM.
                   Once the 06Z or 18Z GFS is in, only the GFS, GEFS, ECMWF and RRFS are read.
  obs.jsonl        the official NWS daily climate report for Philadelphia (KPHL):
                   high, low, precip, snow, via the IEM CLI archive.

Temperatures are 6-hourly proxies for the ensembles (1 a.m./7 a.m./1 p.m./7 p.m. ET),
hourly for WOOF-NAM and the RRFS; the blend's bias correction absorbs the systematic offset versus
the true midnight-to-midnight high and low. Days are America/New_York calendar days;
precipitation windows run 06Z to 06Z (1 a.m. to 1 a.m. ET).

Usage: blend_log.py <data-dir>   (the blend-data branch checkout)
"""
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from grib_units import water_mm  # noqa: E402
from pattern_drivers import idx_range  # noqa: E402
import philly_plume as PP  # noqa: E402
from philly_plume import k_to_f, N_PF  # noqa: E402
from snow_rule import snow_part  # noqa: E402
from wind200_map import ECMWF, log  # noqa: E402
from wind200_map import get as _net_get  # noqa: E402
import woofnam as W  # noqa: E402

ET = ZoneInfo("America/New_York")
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
IEM = "https://mesonet.agron.iastate.edu/json/cli.py"
MAXLEAD = 7
CYCLES = [0, 12]                    # run hours the readers look for; main() switches to 6 and 18
DATA = Path(sys.argv[1] if len(sys.argv) > 1 else "bdata")

# Regional airports logged alongside Philadelphia (forecasts_stations.jsonl / obs_stations.jsonl),
# building the record for bias-corrected town forecasts. Philadelphia itself stays in
# forecasts.jsonl / obs.jsonl exactly as before, so the PWA Blend is unaffected.
# id: (lat, lon, IEM ASOS network, place)
STATIONS = {
    "KPNE": (40.082, -75.011, "PA_ASOS", "Northeast Philadelphia"),
    "KACY": (39.452, -74.567, "NJ_ASOS", "Atlantic City"),
    "KABE": (40.651, -75.449, "PA_ASOS", "Allentown"),
    "KTHV": (39.917, -76.874, "PA_ASOS", "York"),
    "KDOV": (39.130, -75.466, "DE_ASOS", "Dover"),
    "KILG": (39.679, -75.606, "DE_ASOS", "Wilmington"),
    "KTTN": (40.277, -74.816, "NJ_ASOS", "Trenton"),
    "KRDG": (40.374, -75.959, "PA_ASOS", "Reading"),
    "KMIV": (39.368, -75.072, "NJ_ASOS", "Millville"),
}
PHL_PT = PP.PHL
POINTS = {"PHL": PHL_PT, **{k: v[:2] for k, v in STATIONS.items()}}
CUR = ["PHL"]                       # the point the model readers are extracting right now
CACHE = Path("/tmp/blendlog_cache")


class _Resp:
    def __init__(self, content):
        self.content = content

    @property
    def text(self):
        return self.content.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.content)


def get(url, headers=None, timeout=60, tries=5):
    """Network get with a disk cache, so each model file is downloaded once and then read
    for every airport."""
    import hashlib
    key = hashlib.sha1((url + str((headers or {}).get("Range", ""))).encode()).hexdigest()
    f = CACHE / key
    if f.exists():
        return _Resp(f.read_bytes())
    r = _net_get(url, headers, timeout, tries)
    CACHE.mkdir(parents=True, exist_ok=True)
    f.write_bytes(r.content)
    return _Resp(r.content)


_PT = {}


def point(blob):
    """Value at the grid point nearest the current point (CUR); one decode serves all points."""
    import hashlib
    key = hashlib.sha1(blob).digest()
    if key not in _PT:
        import eccodes
        h = eccodes.codes_new_from_message(blob)
        try:
            ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
            lat0 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
            lat1 = eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees")
            lon0 = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees")
            v = water_mm(h, eccodes.codes_get_values(h)).reshape(ny, nx)
        finally:
            eccodes.codes_release(h)
        lats = np.linspace(lat0, lat1, ny)
        vals = {}
        for name, (la, lo) in POINTS.items():
            j = int(np.argmin(np.abs(lats - la)))
            i = int(round(((lo % 360) - lon0) % 360 / (360.0 / nx))) % nx
            vals[name] = float(v[j, i])
        _PT[key] = vals
    return _PT[key][CUR[0]]


_WIJ = {}


def woof_point(blob):
    import hashlib
    key = hashlib.sha1(blob).digest()
    if key not in _WIJ:
        v = W.decode(blob)
        vals = {}
        for name, (la, lo) in POINTS.items():
            d = (W.Grid.lat - la) ** 2 + ((W.Grid.lon - lo) * np.cos(np.radians(la))) ** 2
            j, i = np.unravel_index(int(np.argmin(d)), d.shape)
            vals[name] = float(v[j, i])
        _WIJ[key] = vals
    return _WIJ[key][CUR[0]]


def ok(url):
    try:
        get(url, tries=1, timeout=30)
        return True
    except Exception:  # noqa: BLE001
        return False


def latest(check):
    """Newest cycle (as an aware datetime) for which check(t) is true."""
    now = datetime.now(timezone.utc)
    cands = []
    for back in range(3):
        d = now.date() - timedelta(days=back)
        for hh in CYCLES:
            t = datetime(d.year, d.month, d.day, hh, tzinfo=timezone.utc)
            if t < now - timedelta(hours=3):
                cands.append(t)
    for t in sorted(cands, reverse=True):
        if check(t):
            return t
    return None


def et_date(t_utc):
    return t_utc.astimezone(ET).date()


def pct(a, q):
    return round(float(np.percentile(np.asarray(a, float), q)), 1)


def ens_rows(model, init, per_member, members_needed=10):
    """per_member: {member: {date: {'hi','lo','pr','sn'}}} (pr/sn inches) -> rows."""
    dates = sorted({d for g in per_member.values() for d in g})
    run_d = et_date(init)
    rows = []
    for d in dates:
        vs = [g[d] for g in per_member.values() if d in g and None not in (g[d]["hi"], g[d]["lo"], g[d]["pr"], g[d]["sn"])]
        if len(vs) < members_needed:
            continue
        hi = [v["hi"] for v in vs]
        lo = [v["lo"] for v in vs]
        pr = [v["pr"] for v in vs]
        sn = [v["sn"] for v in vs]
        rows.append({
            "model": model, "run": f"{init:%Y-%m-%dT%HZ}", "valid": d.isoformat(),
            "lead": (d - run_d).days, "members": len(vs),
            "high": pct(hi, 50), "low": pct(lo, 50),
            "precip": round(float(np.median(pr)), 2), "snow": round(float(np.median(sn)), 1),
            "high_p10": pct(hi, 10), "high_p90": pct(hi, 90),
            "low_p10": pct(lo, 10), "low_p90": pct(lo, 90),
            "snow_p10": round(float(np.percentile(sn, 10)), 1), "snow_p90": round(float(np.percentile(sn, 90)), 1),
            "pop001": round(float(np.mean(np.array(pr) >= 0.01)), 2),
            "pop010": round(float(np.mean(np.array(pr) >= 0.10)), 2),
            "snow1_frac": round(float(np.mean(np.array(sn) >= 1.0)), 2),
        })
    return rows


def member_days(temps, accs, bounds, acc_is_bucket):
    """One member's daily values. temps: {step: F}; accs: {step: {'pr','sn'} in mm};
    bounds: 06Z boundary steps. acc_is_bucket: accs are per-window buckets (GEFS)
    rather than run totals (AIFS)."""
    out = {}
    byday = {}
    for s, (vt, f) in temps.items():
        byday.setdefault(et_date(vt), []).append(f)
    for d, vals in byday.items():
        if len(vals) >= 4:
            out[d] = {"hi": max(vals), "lo": min(vals), "pr": None, "sn": None}
    for k in range(len(bounds) - 1):
        a, b = bounds[k], bounds[k + 1]
        d = et_date(a[1])
        if acc_is_bucket:
            seg = [v for s, v in accs.items() if a[0] < s <= b[0]]
            if len(seg) != (b[0] - a[0]) // 6:
                continue
            pr = sum(x["pr"] for x in seg)
            sn = sum(x["sn"] for x in seg)
        else:
            if a[0] not in accs or b[0] not in accs:
                continue
            pr = accs[b[0]]["pr"] - accs[a[0]]["pr"]
            sn = accs[b[0]]["sn"] - accs[a[0]]["sn"]
        if d in out:
            out[d]["pr"] = max(0.0, pr) / 25.4
            out[d]["sn"] = max(0.0, sn) / 25.4 * 10
    return {d: v for d, v in out.items() if v["pr"] is not None}


# ── ECMWF ensembles: AIFS (AI) and IFS (physics) ──────────────────────────────
def ecmwf_ens_rows(model, path, kinds, init=None):
    """kinds: file suffixes. AIFS splits control (cf) and members (pf); the IFS ensemble has one
    file (ef) with its 50 members."""
    def base_url(t, s, kind):
        return f"{ECMWF}/{t:%Y%m%d}/{t:%H}z/{path}/0p25/enfo/{t:%Y%m%d}{t:%H}0000-{s}h-enfo-{kind}"
    init = init or latest(lambda t: ok(base_url(t, 192, kinds[-1]) + ".index"))
    if not init:
        log(f"{model}: no run found")
        return []
    tsteps = set(range(6, 169, 6))
    bsteps = [s for s in range(6, 199, 6) if (init + timedelta(hours=s)).hour == 6][:MAXLEAD + 1]
    recs = []
    for s in sorted(tsteps | set(bsteps)):
        for kind in kinds:
            base = base_url(init, s, kind)
            try:
                lines = get(base + ".index", tries=3).text.splitlines()
            except Exception:  # noqa: BLE001
                continue
            for line in lines:
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                p = r.get("param")
                if r.get("levtype") != "sfc":
                    continue
                if (p == "2t" and s in tsteps) or (p in ("tp", "sf") and s in bsteps):
                    n = int(r.get("number") or 0)
                    if n <= N_PF:
                        recs.append((s, n, p, base + ".grib2", r))
            time.sleep(0.03)

    def one(it):
        s, n, p, url, r = it
        try:
            return s, n, p, point(get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}, tries=3).content)
        except Exception:  # noqa: BLE001
            return s, n, p, None

    with ThreadPoolExecutor(12) as ex:
        res = list(ex.map(one, recs))
    g = {}
    for s, n, p, v in res:
        if v is not None:
            g.setdefault(n, {})[(p, s)] = v
    per = {}
    for n, gg in g.items():
        temps = {s: (init + timedelta(hours=s), k_to_f(v)) for (p, s), v in gg.items() if p == "2t"}
        accs = {}
        for s in bsteps:
            if ("tp", s) in gg and ("sf", s) in gg:
                accs[s] = {"pr": gg[("tp", s)], "sn": gg[("sf", s)]}
        bounds = [(s, init + timedelta(hours=s)) for s in bsteps]
        per[n] = member_days(temps, accs, bounds, acc_is_bucket=False)
    rows = ens_rows(model, init, per)
    log(f"{model} {init:%Y-%m-%d %HZ}: {len(rows)} day-rows, {len(per)} members")
    return rows


def aifs_rows(init=None):
    return ecmwf_ens_rows("aifs", "aifs-ens", ("cf", "pf"), init)


def ecens_rows(init=None):
    return ecmwf_ens_rows("ecens", "ifs", ("ef",), init)


# ── Canadian ensemble (GEPS) ──────────────────────────────────────────────────
def geps_url(t, s, var):
    return (f"https://dd.weather.gc.ca/{t:%Y%m%d}/WXO-DD/ensemble/geps/grib2/raw/{t:%H}/{s:03d}/"
            f"CMC_geps-raw_{var}_latlon0p5x0p5_{t:%Y%m%d%H}_P{s:03d}_allmbrs.grib2")


def grib_messages(blob):
    """The messages in a GRIB2 file (one per member here)."""
    out, o = [], 0
    while blob[o:o + 4] == b"GRIB":
        n = int.from_bytes(blob[o + 8:o + 16], "big")
        out.append(blob[o:o + n])
        o += n
    return out


def geps_rows(init=None):
    """Environment Canada's 21 members. Precipitation and snow (water equivalent) are run totals in mm."""
    init = init or latest(lambda t: ok(geps_url(t, 192, "ASNOW_SFC_0")))
    if not init:
        log("GEPS: no run found")
        return []
    bsteps = [s for s in range(6, 199, 6) if (init + timedelta(hours=s)).hour == 6][:MAXLEAD + 1]
    want = ([(s, "t2", "TMP_TGL_2m") for s in range(6, 169, 6)]
            + [(s, k, v) for s in bsteps for k, v in (("pr", "APCP_SFC_0"), ("sn", "ASNOW_SFC_0"))])

    def one(it):
        s, k, var = it
        try:
            return s, k, [point(m) for m in grib_messages(get(geps_url(init, s, var), tries=3).content)]
        except Exception:  # noqa: BLE001
            return s, k, []

    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(one, want))
    g = {}
    for s, k, vals in res:
        for n, v in enumerate(vals):                  # members are always in the same order
            g.setdefault(n, {})[(k, s)] = v
    per = {}
    for n, gg in g.items():
        temps = {s: (init + timedelta(hours=s), k_to_f(v)) for (k, s), v in gg.items() if k == "t2"}
        accs = {s: {"pr": gg[("pr", s)], "sn": gg[("sn", s)]} for s in bsteps if ("pr", s) in gg and ("sn", s) in gg}
        per[n] = member_days(temps, accs, [(s, init + timedelta(hours=s)) for s in bsteps], acc_is_bucket=False)
    rows = ens_rows("geps", init, per)
    log(f"GEPS {init:%Y-%m-%d %HZ}: {len(rows)} day-rows, {len(per)} members")
    return rows


# ── GEFS ──────────────────────────────────────────────────────────────────────
def gefs_rows(init=None, n_members=30):
    init = init or latest(lambda t: ok(f"{GEFS}/gefs.{t:%Y%m%d}/{t:%H}/atmos/pgrb2ap5/gec00.t{t:%H}z.pgrb2a.0p50.f180.idx"))
    if not init:
        log("GEFS: no run found")
        return []
    names = ["gec00"] + [f"gep{n:02d}" for n in range(1, n_members + 1)]
    bsteps = [s for s in range(6, 199, 6) if (init + timedelta(hours=s)).hour == 6][:MAXLEAD + 1]
    steps = [s for s in range(6, 199, 6) if s <= bsteps[-1]]

    def one(it):
        m, s = it
        base = f"{GEFS}/gefs.{init:%Y%m%d}/{init:%H}/atmos/pgrb2ap5/{m}.t{init:%H}z.pgrb2a.0p50.f{s:03d}"
        out = {}
        try:
            idx = get(base + ".idx", tries=3).text
            for k, pat in (("t2", ":TMP:2 m above ground:"), ("apcp", ":APCP:surface:"), ("csnow", ":CSNOW:surface:")):
                rng = idx_range(idx, pat)
                if rng:
                    out[k] = point(get(base, {"Range": rng}, tries=3).content)
        except Exception:  # noqa: BLE001
            return m, s, None
        return m, s, out

    with ThreadPoolExecutor(16) as ex:
        res = list(ex.map(one, [(m, s) for m in names for s in steps]))
    g = {}
    for m, s, out in res:
        if out:
            g.setdefault(m, {})[s] = out
    per = {}
    for m, gg in g.items():
        temps = {s: (init + timedelta(hours=s), k_to_f(v["t2"])) for s, v in gg.items() if "t2" in v}
        snow = step_snow(gg)
        accs = {s: {"pr": v.get("apcp", 0.0), "sn": snow[s]}
                for s, v in gg.items() if "apcp" in v}
        bounds = [(s, init + timedelta(hours=s)) for s in bsteps]
        per[m] = member_days(temps, accs, bounds, acc_is_bucket=True)
    rows = ens_rows("gefs", init, per, members_needed=min(10, len(names) - 1))
    log(f"GEFS {init:%Y-%m-%d %HZ}: {len(rows)} day-rows")
    return rows


def step_snow(steps):
    """{step: snow liquid} from {step: {'t2' K, 'apcp' mm, 'csnow' flag}} (see snow_rule.py)."""
    out, prev = {}, {}
    for s in sorted(steps):
        v = steps[s]
        out[s] = float(snow_part(v.get("apcp", 0.0), v.get("csnow", 0), v.get("t2"), prev.get("csnow", 0) if prev else None,
                                 prev.get("t2")))
        prev = v
    return out


# ── AIGFS (deterministic, NOAA's AI model) ────────────────────────────────────
AIGFS = "https://noaa-nws-graphcastgfs-pds.s3.amazonaws.com"


def aigfs_rows(init=None):
    def base(t, s, kind):
        return f"{AIGFS}/aigfs.{t:%Y%m%d}/{t:%H}/model/atmos/grib2/aigfs.t{t:%H}z.{kind}.f{s:03d}.grib2"
    init = init or latest(lambda t: ok(base(t, 168, "sfc") + ".idx") and ok(base(t, 168, "pres") + ".idx"))
    if not init:
        log("AIGFS: no run found")
        return []
    steps = list(range(0, 169, 6))

    def one(s):
        out = {}
        want = {"sfc": [("t2", ":TMP:2 m above ground:")],
                "pres": [(f"t{p}", f":TMP:{p} mb:") for p in (925, 850, 700)]}
        if s:
            want["sfc"].append(("apcp", f":APCP:surface:{s - 6}-{s} hour acc"))
        try:
            for kind, items in want.items():
                idx = get(base(init, s, kind) + ".idx", tries=3).text
                for k, pat in items:
                    rng = idx_range(idx, pat)
                    if rng:
                        out[k] = point(get(base(init, s, kind), {"Range": rng}, tries=3).content)
        except Exception:  # noqa: BLE001
            return s, None
        return s, out

    with ThreadPoolExecutor(12) as ex:
        gg = {s: v for s, v in ex.map(one, steps) if v}
    keys = ("t2", "t925", "t850", "t700")
    accs = {}
    for s, v in gg.items():
        if "apcp" not in v:
            continue
        a, frac = gg.get(s - 6, {}), 0.0      # no snow field: estimate from temperatures through the step
        if all(k in a and k in v for k in keys):
            for f in (np.arange(6) + 0.5) / 6:
                t = {k: (1 - f) * a[k] + f * v[k] - 273.15 for k in keys}
                frac += (t["t2"] <= 1.0 and max(t["t925"], t["t850"], t["t700"]) <= 0.0) / 6
        accs[s] = {"pr": v["apcp"], "sn": v["apcp"] * frac}
    temps = {s: (init + timedelta(hours=s), k_to_f(v["t2"])) for s, v in gg.items() if s and "t2" in v}
    bounds = [(s, init + timedelta(hours=s)) for s in steps if s and (init + timedelta(hours=s)).hour == 6]
    days = member_days(temps, accs, bounds, acc_is_bucket=True)
    run_d = et_date(init)
    rows = [{"model": "aigfs", "run": f"{init:%Y-%m-%dT%HZ}", "valid": d.isoformat(),
             "lead": (d - run_d).days, "members": 1,
             "high": round(v["hi"], 1), "low": round(v["lo"], 1),
             "precip": round(v["pr"], 2), "snow": round(v["sn"], 1)} for d, v in sorted(days.items())]
    log(f"AIGFS {init:%Y-%m-%d %HZ}: {len(rows)} day-rows")
    return rows


# ── GFS (deterministic) ───────────────────────────────────────────────────────
def gfs_rows(init=None):
    init = init or latest(lambda t: ok(f"{GFS}/gfs.{t:%Y%m%d}/{t:%H}/atmos/gfs.t{t:%H}z.pgrb2.0p25.f168.idx"))
    if not init:
        log("GFS: no run found")
        return []
    steps = list(range(6, 169, 6))

    def one(s):
        base = f"{GFS}/gfs.{init:%Y%m%d}/{init:%H}/atmos/gfs.t{init:%H}z.pgrb2.0p25.f{s:03d}"
        out = {}
        try:
            idx = get(base + ".idx", tries=3).text
            for k, pat in (("t2", ":TMP:2 m above ground:"),
                           ("apcp", f":APCP:surface:{s - 6}-{s} hour acc"),
                           ("sacc", f":WEASD:surface:{s - 6}-{s} hour acc"),
                           ("csnow", ":CSNOW:surface:")):
                rng = idx_range(idx, pat)
                if rng:
                    out[k] = point(get(base, {"Range": rng}, tries=3).content)
        except Exception:  # noqa: BLE001
            return s, None
        return s, out

    with ThreadPoolExecutor(12) as ex:
        res = dict(ex.map(one, steps))
    gg = {s: v for s, v in res.items() if v}
    bsteps = [s for s in range(6, 169, 6) if (init + timedelta(hours=s)).hour == 6]
    temps = {s: (init + timedelta(hours=s), k_to_f(v["t2"])) for s, v in gg.items() if "t2" in v}
    # snowfall water equivalent if the file carries it, otherwise liquid while CSNOW is flagged
    snow = step_snow(gg)
    accs = {s: {"pr": v.get("apcp", 0.0), "sn": v["sacc"] if "sacc" in v else snow[s]}
            for s, v in gg.items() if "apcp" in v}
    bounds = [(s, init + timedelta(hours=s)) for s in bsteps]
    days = member_days(temps, accs, bounds, acc_is_bucket=True)
    run_d = et_date(init)
    rows = [{"model": "gfs", "run": f"{init:%Y-%m-%dT%HZ}", "valid": d.isoformat(),
             "lead": (d - run_d).days, "members": 1,
             "high": round(v["hi"], 1), "low": round(v["lo"], 1),
             "precip": round(v["pr"], 2), "snow": round(v["sn"], 1)} for d, v in sorted(days.items())]
    log(f"GFS {init:%Y-%m-%d %HZ}: {len(rows)} day-rows")
    return rows


# ── ECMWF IFS (deterministic, open data) ──────────────────────────────────────
def ifs_rows(init=None):
    path = "ifs/0p25/oper"
    def end(t):
        return 144 if t.hour in (6, 18) else 168
    init = init or latest(lambda t: ok(f"{ECMWF}/{t:%Y%m%d}/{t:%H}z/{path}/{t:%Y%m%d%H}0000-{end(t)}h-oper-fc.index"))
    if not init:
        log("IFS: no run found")
        return []
    steps = list(range(6, 175 if end(init) == 168 else 145, 6))

    def one(s):
        base = f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/{path}/{init:%Y%m%d%H}0000-{s}h-oper-fc"
        out = {}
        try:
            for ln in get(base + ".index", tries=3).text.splitlines():
                if not ln.startswith("{"):
                    continue
                r = json.loads(ln)
                if r.get("levtype") == "sfc" and r.get("param") in ("2t", "tp", "sf"):
                    blob = get(base + ".grib2", {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}, tries=3).content
                    out[r["param"]] = point(blob)
        except Exception:  # noqa: BLE001
            return s, None
        return s, out

    with ThreadPoolExecutor(8) as ex:
        res = dict(ex.map(one, steps))
    gg = {s: v for s, v in res.items() if v}
    bsteps = [s for s in steps if (init + timedelta(hours=s)).hour == 6]
    temps = {s: (init + timedelta(hours=s), k_to_f(v["2t"])) for s, v in gg.items() if "2t" in v}
    accs = {s: {"pr": v["tp"], "sn": v.get("sf", 0.0)} for s, v in gg.items() if "tp" in v}
    bounds = [(s, init + timedelta(hours=s)) for s in bsteps]
    days = member_days(temps, accs, bounds, acc_is_bucket=False)
    run_d = et_date(init)
    rows = [{"model": "ifs", "run": f"{init:%Y-%m-%dT%HZ}", "valid": d.isoformat(),
             "lead": (d - run_d).days, "members": 1,
             "high": round(v["hi"], 1), "low": round(v["lo"], 1),
             "precip": round(v["pr"], 2), "snow": round(v["sn"], 1)} for d, v in sorted(days.items())]
    log(f"IFS {init:%Y-%m-%d %HZ}: {len(rows)} day-rows")
    return rows


# ── WOOF-NAM ──────────────────────────────────────────────────────────────────
def woof_rows():
    try:
        init, path = W.latest_cycle()
    except Exception as e:  # noqa: BLE001
        log(f"WOOF-NAM unavailable: {str(e)[:80]}")
        return []

    def one(fh):
        url = W.file_url(path, init, fh)
        try:
            rows = W.parse_idx(get(url + ".idx", tries=3).text)
        except Exception:  # noqa: BLE001
            return fh, {}
        want = {"t2": ":TMP:2 m above ground:"}
        for var, k in (("APCP", "apcp"), ("WEASD", "sacc")):
            m = W.acc_match(rows, var, fh)
            if m:
                want[k] = m
        out = {}
        for k, m in want.items():
            rng = W.byte_range(rows, m)
            if not rng:
                continue
            try:
                out[k] = woof_point(get(url, {"Range": rng}, tries=3).content)
            except Exception:  # noqa: BLE001
                pass
        return fh, out

    first = one(0)  # sets up the grid before threads start
    with ThreadPoolExecutor(8) as ex:
        res = dict([first] + list(ex.map(one, range(1, 85))))
    pr = W.bucket_to_hourly(np.array([res.get(h, {}).get("apcp", np.nan) for h in range(85)]))
    sn = W.bucket_to_hourly(np.array([res.get(h, {}).get("sacc", np.nan) for h in range(85)]))
    days = {}
    for h in range(1, 85):
        d = et_date(init + timedelta(hours=h))
        o = days.setdefault(d, {"t": [], "pr": 0.0, "sn": 0.0})
        if "t2" in res.get(h, {}):
            o["t"].append(k_to_f(res[h]["t2"]))
        o["pr"] += float(pr[h])
        o["sn"] += float(sn[h])
    run_d = et_date(init)
    rows = []
    for d, o in sorted(days.items()):
        if len(o["t"]) < 20:
            continue
        rows.append({"model": "woofnam", "run": f"{init:%Y-%m-%dT%HZ}", "valid": d.isoformat(),
                     "lead": (d - run_d).days, "members": 1,
                     "high": round(max(o["t"]), 1), "low": round(min(o["t"]), 1),
                     "precip": round(o["pr"] / 25.4, 2), "snow": round(o["sn"] / 25.4 * 10, 1)})
    log(f"WOOF-NAM {init:%Y-%m-%d %HZ}: {len(rows)} day-rows")
    return rows


# ── RRFS (NOAA, 3 km) ─────────────────────────────────────────────────────────
RRFS = "https://noaa-rrfs-ops-pds.s3.amazonaws.com"
_LJI = {}


def lambert_point(blob):
    """Mean of the 3x3 cells (about 6 miles) around the current point on a projected grid."""
    import eccodes
    import hashlib
    key = hashlib.sha1(blob).digest()
    if key not in _PT:
        h = eccodes.codes_new_from_message(blob)
        try:
            shape = (eccodes.codes_get(h, "Ny"), eccodes.codes_get(h, "Nx"))
            if shape not in _LJI:
                la = eccodes.codes_get_array(h, "latitudes").reshape(shape)
                lo = eccodes.codes_get_array(h, "longitudes").reshape(shape)
                lo = np.where(lo > 180, lo - 360, lo)
                _LJI[shape] = {n: np.unravel_index(int(np.argmin((la - a) ** 2 + ((lo - o) * np.cos(np.radians(a))) ** 2)), shape)
                               for n, (a, o) in POINTS.items()}
            v = eccodes.codes_get_values(h)
            v = np.where(v == eccodes.codes_get(h, "missingValue"), np.nan, v).reshape(shape)
        finally:
            eccodes.codes_release(h)
        _PT[key] = {n: float(np.nanmean(v[j - 1:j + 2, i - 1:i + 2])) for n, (j, i) in _LJI[shape].items()}
    return _PT[key][CUR[0]]


def rrfs_rows(init=None):
    def base(t, s):
        return f"{RRFS}/rrfs.{t:%Y%m%d}/{t:%H}/rrfs.t{t:%H}z.2dfld.3km.f{s:03d}.conus.grib2"
    init = init or latest(lambda t: ok(base(t, 84) + ".idx"))
    if not init:
        log("RRFS: no run found")
        return []

    def one(s):
        out = {}
        try:
            idx = get(base(init, s) + ".idx", tries=3).text
            for k, pat in (("t2", ":TMP:2 m above ground:"), ("pr", f":APCP:surface:{s - 1}-{s} hour acc"),
                           ("csnow", f":CSNOW:surface:{s} hour fcst")):
                rng = idx_range(idx, pat)
                if rng:
                    out[k] = lambert_point(get(base(init, s), {"Range": rng}, tries=3).content)
        except Exception:  # noqa: BLE001
            pass
        return s, out

    first = one(1)                      # finds the grid points before threads start
    with ThreadPoolExecutor(4) as ex:
        res = dict([first] + list(ex.map(one, range(2, 85))))
    days = {}
    for s in range(1, 85):
        v = res.get(s) or {}
        if not all(k in v for k in ("t2", "pr", "csnow")):
            continue
        # an hour's precipitation belongs to the hour before its time stamp
        o = days.setdefault(et_date(init + timedelta(hours=s - 1)), {"t": [], "pr": 0.0, "sn": 0.0})
        o["t"].append(k_to_f(v["t2"]))
        o["pr"] += max(0.0, v["pr"])
        o["sn"] += max(0.0, v["pr"]) * min(1.0, max(0.0, v["csnow"]))
    run_d = et_date(init)
    rows = [{"model": "rrfs", "run": f"{init:%Y-%m-%dT%HZ}", "valid": d.isoformat(),
             "lead": (d - run_d).days, "members": 1,
             "high": round(max(o["t"]), 1), "low": round(min(o["t"]), 1),
             "precip": round(o["pr"] / 25.4, 2), "snow": round(o["sn"] / 25.4 * 10, 1)}
            for d, o in sorted(days.items()) if len(o["t"]) >= 22]
    log(f"RRFS {init:%Y-%m-%d %HZ}: {len(rows)} day-rows")
    return rows


# ── observations (NWS daily climate report via IEM) ───────────────────────────
def conv(v):
    if v in ("M", "", None):
        return None
    if v == "T":
        return 0.0
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return 0.0 if 0 < f < 0.005 else f


def obs_update():
    path = DATA / "obs.jsonl"
    old = {}
    if path.exists():
        for ln in path.read_text().splitlines():
            if ln.strip():
                r = json.loads(ln)
                old[r["date"]] = r
    y = (datetime.now(ET).date() - timedelta(days=1)).year
    try:
        res = get_fresh(f"{IEM}?station=KPHL&year={y}").json().get("results", [])
    except Exception as e:  # noqa: BLE001
        log(f"obs fetch failed: {str(e)[:80]}")
        return
    for e in res:
        d = str(e.get("valid", ""))[:10]
        if not d:
            continue
        row = {"date": d, "high": conv(e.get("high")), "low": conv(e.get("low")),
               "precip": conv(e.get("precip")), "snow": conv(e.get("snow")),
               "src": "NWS daily climate report (KPHL) via IEM"}
        if row["high"] is not None or row["precip"] is not None:
            old[d] = row
    path.write_text("".join(json.dumps(old[d]) + "\n" for d in sorted(old)))
    log(f"obs: {len(old)} days on file")


def station_obs_update():
    """Daily high/low/precip/snow for each airport: the NWS climate report where one exists
    (Allentown, Atlantic City, Wilmington...), otherwise the ASOS daily summary via IEM."""
    path = DATA / "obs_stations.jsonl"
    old = {}
    if path.exists():
        for ln in path.read_text().splitlines():
            if ln.strip():
                r = json.loads(ln)
                old[(r["station"], r["date"])] = r
    y = (datetime.now(ET).date() - timedelta(days=1)).year
    for sid, (_, _, net, place) in STATIONS.items():
        got = 0
        try:
            for e in get_fresh(f"{IEM}?station={sid}&year={y}").json().get("results", []):
                d = str(e.get("valid", ""))[:10]
                row = {"station": sid, "date": d, "high": conv(e.get("high")), "low": conv(e.get("low")),
                       "precip": conv(e.get("precip")), "snow": conv(e.get("snow")),
                       "src": f"NWS daily climate report ({sid}) via IEM"}
                if d and (row["high"] is not None or row["precip"] is not None):
                    old[(sid, d)] = row
                    got += 1
        except Exception as e:  # noqa: BLE001
            log(f"{sid} climate report fetch failed: {str(e)[:60]}")
        if got == 0:
            try:
                url = f"https://mesonet.agron.iastate.edu/api/1/daily.json?station={sid[1:]}&network={net}&year={y}"
                for e in get_fresh(url).json().get("data", []):
                    d = str(e.get("date", ""))[:10]
                    row = {"station": sid, "date": d, "high": conv(e.get("max_tmpf")), "low": conv(e.get("min_tmpf")),
                           "precip": conv(e.get("precip")), "snow": conv(e.get("snow")),
                           "src": f"ASOS daily summary ({sid}) via IEM"}
                    if d and row["high"] is not None:
                        old[(sid, d)] = row
                        got += 1
            except Exception as e:  # noqa: BLE001
                log(f"{sid} ASOS daily fetch failed: {str(e)[:60]}")
        log(f"obs {sid} ({place}): {got} days this year")
    path.write_text("".join(json.dumps(old[k]) + "\n" for k in sorted(old)))


def get_fresh(url):
    return _net_get(url, timeout=60, tries=3)


def append_rows(rows):
    fpath = DATA / "forecasts.jsonl"
    seen = set()
    if fpath.exists():
        for ln in fpath.read_text().splitlines():
            if ln.strip():
                r = json.loads(ln)
                seen.add((r["model"], r["run"], r["valid"]))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    n = 0
    with fpath.open("a") as f:
        for r in rows:
            if 0 <= r["lead"] <= MAXLEAD and (r["model"], r["run"], r["valid"]) not in seen:
                r["logged"] = now
                r["backfill"] = True
                f.write(json.dumps(r) + "\n")
                n += 1
    return n


READERS = (aifs_rows, ifs_rows, ecens_rows, gefs_rows, gfs_rows, aigfs_rows, geps_rows, rrfs_rows, woof_rows)
BETWEEN = (ifs_rows, gefs_rows, gfs_rows, rrfs_rows)      # 06Z and 18Z updates
# models with their own backfill: reader and the runs to log each day
BACKFILL = {"aigfs": (aigfs_rows, (0, 12)), "ifs": (ifs_rows, (0,)), "aifs": (aifs_rows, (0,)),
            "ecens": (ecens_rows, (0,)), "geps": (geps_rows, (0,)), "rrfs": (rrfs_rows, (0,))}


def backfill(days):
    """One-time: log past GFS (00Z+12Z) and GEFS (00Z, control + 10 members) runs from
    NOAA's archive so those two models start with a verified track record."""
    today = datetime.now(timezone.utc).date()
    total = 0
    only = os.environ.get("BACKFILL_MODEL", "")
    for back in range(days, 0, -1):
        d = today - timedelta(days=back)
        if only:
            for name in only.replace(" ", "").split(","):
                fn, hours = BACKFILL[name]
                for hh in hours:
                    t = datetime(d.year, d.month, d.day, hh, tzinfo=timezone.utc)
                    try:
                        total += append_rows(fn(t))
                    except Exception as e:  # noqa: BLE001
                        log(f"{name} {t:%Y-%m-%d %HZ} backfill failed: {str(e)[:80]}")
            shutil.rmtree(CACHE, ignore_errors=True)  # a month of model files would fill the disk
            _PT.clear()
            continue
        for hh in (0, 12):
            t = datetime(d.year, d.month, d.day, hh, tzinfo=timezone.utc)
            try:
                total += append_rows(gfs_rows(t))
            except Exception as e:  # noqa: BLE001
                log(f"GFS {t:%Y-%m-%d %HZ} backfill failed: {str(e)[:80]}")
        t = datetime(d.year, d.month, d.day, 0, tzinfo=timezone.utc)
        try:
            total += append_rows(gefs_rows(t, n_members=10))
        except Exception as e:  # noqa: BLE001
            log(f"GEFS {t:%Y-%m-%d} backfill failed: {str(e)[:80]}")
    log(f"backfill: {total} rows")


def corrected(old, new):
    """True when a run read again gives clearly different rain or snow, so the new row should replace the old one."""
    return bool(old) and any(old.get(k) is not None and new.get(k) is not None and abs(old[k] - new[k]) >= far
                             for k, far in (("snow", 0.3), ("snow_p90", 0.3), ("pop001", 0.04)))


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    if os.environ.get("BACKFILL_DAYS"):
        backfill(int(os.environ["BACKFILL_DAYS"]))
    fpath = DATA / "forecasts.jsonl"
    seen, had = set(), {}
    if fpath.exists():
        for ln in fpath.read_text().splitlines():
            if ln.strip():
                r = json.loads(ln)
                seen.add((r["model"], r["run"], r["valid"]))
                had[(r["model"], r["run"], r["valid"])] = r
    new = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    CYCLES[:] = [0, 6, 12, 18]
    newest = latest(lambda t: ok(f"{GFS}/gfs.{t:%Y%m%d}/{t:%H}/atmos/gfs.t{t:%H}z.pgrb2.0p25.f168.idx"))
    between = newest is not None and newest.hour in (6, 18) and not os.environ.get("FULL")      # FULL: read the last 00Z or 12Z suite again
    CYCLES[:] = [6, 18] if between else [0, 12]
    log(f"newest GFS {newest:%Y-%m-%d %HZ}" if newest else "no GFS run found")
    for fn in BETWEEN if between else READERS:
        try:
            for r in fn():
                k = (r["model"], r["run"], r["valid"])
                fixed = corrected(had.get(k), r)
                if 0 <= r["lead"] <= MAXLEAD and (k not in seen or fixed):   # fixed: a reader bug was corrected
                    r["logged"] = now
                    new.append(r)
        except Exception as e:  # noqa: BLE001
            log(f"{fn.__name__} failed: {str(e)[:120]}")
    with fpath.open("a") as f:
        for r in new:
            f.write(json.dumps(r) + "\n")
    log(f"logged {len(new)} new forecast rows")
    obs_update()
    if os.environ.get("BACKFILL_DAYS") or between:
        return
    # regional airports, from the files already downloaded above (disk cache)
    spath = DATA / "forecasts_stations.jsonl"
    shad = {}
    if spath.exists():
        for ln in spath.read_text().splitlines():
            if ln.strip():
                r = json.loads(ln)
                shad[(r["station"], r["model"], r["run"], r["valid"])] = r
    snew = []
    for sid in STATIONS:
        CUR[0] = sid
        for fn in READERS:
            try:
                for r in fn():
                    old = shad.get((sid, r["model"], r["run"], r["valid"]))
                    if 0 <= r["lead"] <= MAXLEAD and (old is None or corrected(old, r)):
                        r["station"], r["logged"] = sid, now
                        snew.append(r)
            except Exception as e:  # noqa: BLE001
                log(f"{sid} {fn.__name__} failed: {str(e)[:120]}")
    CUR[0] = "PHL"
    with spath.open("a") as f:
        for r in snew:
            f.write(json.dumps(r) + "\n")
    log(f"stations: logged {len(snew)} new forecast rows")
    try:
        station_obs_update()
    except Exception as e:  # noqa: BLE001
        log(f"station obs failed: {str(e)[:120]}")


if __name__ == "__main__":
    main()
