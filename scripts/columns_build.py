#!/usr/bin/env python3
"""Full atmospheric columns for the Model Lab's point-and-click skew-T and cross sections.

For each model run, every forecast hour gets one 8-bit PNG per variable with all pressure levels
stacked top to bottom (lowest level first), plus one for the surface. The browser reads a column
(skew-T) or a slice (cross section) straight out of them.

  t   temperature (K)            rh  relative humidity over water (%)
  u,v wind, earth-relative (m/s) w   vertical motion (microbar/s, up positive)
  pv  Ertel potential vorticity (PVU), computed here before the grid is thinned
  fg  frontogenesis (K per 100 km per 3 h)     qg  QG forcing for ascent (Q-vector convergence, map units)
  mpv saturated potential vorticity (PVU): negative = upright or slantwise instability for moist air
  sfc surface pressure (mb), 2 m temperature (K), 2 m dew point (K), 10 m wind (m/s)

Models: gfs, ifs, aifs (0.5 deg over the map's domain), woofnam (0.25 deg over the Northeast and
Mid-Atlantic). The PWA Blend and the ensemble means have no columns: averaging soundings smears
out the very layers a sounding is for.

Usage: columns_build.py <model>        ->  out/columns/<model>/<run>/
       columns_build.py merge <dir>    ->  copy into the data branch, keep two runs per model
"""
import json
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import viewer_build as V  # noqa: E402
from wind200_map import ECMWF, log  # noqa: E402

RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/column-data/"
OUT = Path("out/columns")
GRID = dict(lat0=20.0, lat1=55.0, lon0=-130.0, lon1=-60.0, step=0.25)
FINE = [1000, 975, 950, 925, 900, 850, 800, 750, 700, 650, 600, 550, 500, 450, 400, 350, 300, 250, 200, 150, 100]
EC = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100]
CFG = {
    "gfs": dict(levels=FINE, grid=GRID, thin=2),
    "ifs": dict(levels=EC, grid=GRID, thin=2),
    "aifs": dict(levels=EC, grid=GRID, thin=2),
    "woofnam": dict(levels=FINE, grid=dict(lat0=31.0, lat1=48.0, lon0=-92.0, lon1=-66.0, step=0.125), thin=2),
}
VARS = ("t", "rh", "u", "v", "w", "pv", "fg", "qg", "mpv")
SFC = ("ps", "t2", "td2", "u10", "v10")
RANGE = {"rh": (0, 100), "pv": (-2, 14), "fg": (-5, 20), "qg": (-40, 40), "mpv": (-3, 5)}          # the rest are scaled to each level's own range
KEEP = 2


def es(tk):
    """Saturation vapour pressure over water (mb)."""
    c = tk - 273.15
    return 6.112 * np.exp(17.67 * c / (c + 243.5))


def want_noaa(levels):
    w = {"ps": ":PRES:surface:", "t2": ":TMP:2 m above ground:", "td2": ":DPT:2 m above ground:",
         "rh2": ":RH:2 m above ground:", "u10": ":UGRD:10 m above ground:", "v10": ":VGRD:10 m above ground:"}
    for p in levels:
        w.update({f"t{p}_": f":TMP:{p} mb:", f"q{p}_": f":SPFH:{p} mb:", f"rh{p}_": f":RH:{p} mb:",
                  f"u{p}_": f":UGRD:{p} mb:", f"v{p}_": f":VGRD:{p} mb:", f"w{p}_": f":VVEL:{p} mb:",
                  f"z{p}_": f":HGT:{p} mb:"})
    return w


def want_ec(levels):
    w = {"ps": ("sp", "sfc", None), "t2": ("2t", "sfc", None), "td2": ("2d", "sfc", None),
         "u10": ("10u", "sfc", None), "v10": ("10v", "sfc", None)}
    for p in levels:
        for k in ("t", "q", "u", "v", "w"):
            w[f"{k}{p}_"] = (k, "pl", p)
        w[f"z{p}_"] = ("gh", "pl", p)
    return w


def fetch(F, model, init, wpath, s):
    lev = CFG[model]["levels"]
    if model in ("ifs", "aifs"):
        base = f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/{V.MODELS[model]['path']}/{init:%Y%m%d%H}0000-{s}h-oper-fc"
        return V.ecmwf_fields(F, base, want_ec(lev))
    if model == "gfs":
        url = f"{V.GFS}/gfs.{init:%Y%m%d}/{init:%H}/atmos/gfs.t{init:%H}z.pgrb2.0p25.f{s:03d}"
    else:
        url = f"{V.WOOF}/{wpath}woof-nam.t{init:%H}z.awphys{s:02d}.tm00.grib2"
    w = want_noaa(lev)
    r = V.noaa_fields(F, url, w)
    return r[0] if isinstance(r, tuple) else r


def theta_es(t, lev):
    """Saturation equivalent potential temperature (Bolton 1980), [level, y, x]."""
    p = np.array(lev, float)[:, None, None]
    e = np.minimum(es(t), 0.5 * p)
    r = 0.622 * e / (p - e)
    return t * (1000 / (p - e)) ** 0.2857 * np.exp((3036 / t - 1.78) * r * (1 + 0.448 * r))


def pot_vort(t, u, v, lev, T, th=None):
    """Ertel PV (of th, by default dry potential temperature) on pressure levels, PVU. Arrays are [level, y, x], lowest level (highest pressure) first."""
    p = np.array(lev, float) * 100.0
    if th is None:
        th = t * (100000.0 / p[:, None, None]) ** 0.2857
    sm = lambda a: np.stack([V.gsmooth(x, 0.35 / T.g["step"]) for x in a])  # noqa: E731
    th, us, vs = sm(th), sm(u), sm(v)
    dthp, dup, dvp = (np.gradient(a, p, axis=0) for a in (th, us, vs))
    out = np.empty_like(th)
    for k in range(len(lev)):
        thx, thy = V.grads(th[k], T)
        zeta = V.abs_vort(us[k], vs[k], T)
        out[k] = -9.80665 * (zeta * dthp[k] - dvp[k] * thx + dup[k] * thy) * 1e6
    return out


def columns(model, d, T, rot):
    """One hour's fields -> {var: [level, y, x]}, {surface var: [y, x]}; None if a level is missing."""
    lev = CFG[model]["levels"]
    need = [f"{k}{p}_" for k in ("t", "u", "v") for p in lev] + ["ps", "t2", "u10", "v10"]
    miss = [k for k in need if k not in d]
    if miss:
        log(f"{model}: missing {miss[:6]}{'...' if len(miss) > 6 else ''}")
        return None
    st = lambda k: np.stack([d[f"{k}{p}_"] for p in lev]).astype(np.float64)  # noqa: E731
    t, u, v = st("t"), st("u"), st("v")
    P = np.array(lev, float)[:, None, None]
    rh = np.empty_like(t)
    for n, p in enumerate(lev):
        if f"q{p}_" in d:
            q = np.clip(d[f"q{p}_"], 1e-8, None)
            rh[n] = 100 * (q * p / (0.622 + 0.378 * q)) / es(t[n])
        elif f"rh{p}_" in d:
            rh[n] = d[f"rh{p}_"]
        else:
            log(f"{model}: no humidity at {p} mb")
            return None
    rh = np.clip(rh, 0, 100)
    w = np.stack([d.get(f"w{p}_", np.full(P.shape[1:] and t[0].shape, np.nan)) for p in lev]) * -10.0
    if "td2" in d:
        td2 = d["td2"]
    elif "rh2" in d:
        ln = np.log(np.clip(d["rh2"], 1, 100) / 100 * es(d["t2"]) / 6.112)
        td2 = 243.5 * ln / (17.67 - ln) + 273.15
    else:
        return None
    u10, v10 = d["u10"], d["v10"]
    if rot is not None:                         # grid-relative winds -> earth-relative
        ca, sa = np.cos(rot), np.sin(rot)
        u, v = ca * u + sa * v, -sa * u + ca * v
        u10, v10 = ca * u10 + sa * v10, -sa * u10 + ca * v10
    out = {"t": t, "rh": rh, "u": u, "v": v, "w": w, "pv": pot_vort(t, u, v, lev, T),
           "mpv": pot_vort(t, u, v, lev, T, theta_es(t, lev)),
           "fg": np.stack([V.frontogenesis(t[n], u[n], v[n], T, p * 100.0) for n, p in enumerate(lev)])}
    if all(f"z{p}_" in d for p in lev):
        out["qg"] = np.stack([V.qvec_forcing(d[f"z{p}_"], t[n], T, p * 100.0) for n, p in enumerate(lev)])
    else:
        log(f"{model}: heights missing, no QG forcing")
        out["qg"] = np.full_like(t, np.nan)
    return (out,
            {"ps": d["ps"] / 100.0, "t2": d["t2"], "td2": np.minimum(td2, d["t2"]), "u10": u10, "v10": v10})


def build(model):
    from PIL import Image
    cfg = CFG[model]
    T = V.Target(cfg["grid"])
    init, wpath = V.latest_run(model)
    if init is None:
        raise SystemExit(f"{model}: no complete run found")
    run = f"{init:%Y%m%d%H}"
    log(f"{model}: run {run}")
    if not os.environ.get("FORCE"):
        try:
            idx = requests.get(f"{RAW}index.json?x={int(datetime.now(timezone.utc).timestamp())}", timeout=30).json()
            if run in idx["models"].get(model, {}).get("runs", []):
                log("already published")
                Path("out").mkdir(exist_ok=True)
                Path("out/SKIP").write_text("")
                return
        except Exception:  # noqa: BLE001
            pass
    hours = V.MODELS[model]["hours"]
    F = V.Fetcher(T)
    n = cfg["thin"]

    def one(s):
        d = fetch(F, model, init, wpath, s)
        c = columns(model, d, T, F.rg.alpha if F.rg is not None else None) if d else None
        if c is None:
            return s, None
        up, sf = c
        return s, ({k: a[:, ::n, ::n].astype(np.float32) for k, a in up.items()},
                   {k: a[::n, ::n].astype(np.float32) for k, a in sf.items()})

    first = one(hours[0])                       # sets up the regridder before threads start
    with ThreadPoolExecutor(8) as ex:
        res = dict([first] + list(ex.map(one, hours[1:])))
    got = [h for h in hours if res.get(h)]
    log(f"{model}: {len(got)}/{len(hours)} hours complete")
    if len(got) < len(hours) * 0.8:
        raise SystemExit("too many missing hours")
    lev = cfg["levels"]
    nl, ny, nx = res[got[0]][0]["t"].shape
    has = [k for k in VARS if any(np.isfinite(res[h][0][k]).any() for h in got)]

    def rng(arrs, k):
        if k in RANGE:
            return list(RANGE[k])
        lo, hi = min(float(np.nanmin(a)) for a in arrs), max(float(np.nanmax(a)) for a in arrs)
        return [round(lo - 0.01, 3), round(max(hi, lo + 0.1) + 0.01, 3)]
    scale = {k: [rng([res[h][0][k][z] for h in got], k) for z in range(nl)] for k in has}
    scale["w"] = [[-60, 60]] * nl if "w" in has else None
    sscale = {k: rng([res[h][1][k] for h in got], k) for k in SFC}

    def enc(a, r):
        k = 1 + np.round((np.clip(a, *r) - r[0]) / (r[1] - r[0]) * 254)
        return np.where(np.isfinite(a), k, 0).astype(np.uint8)
    out = OUT / model / run
    out.mkdir(parents=True, exist_ok=True)
    for h in got:
        up, sf = res[h]
        for k in has:
            Image.fromarray(np.vstack([enc(up[k][z], scale[k][z]) for z in range(nl)]), "L").save(
                out / f"{k}_{h:03d}.png", optimize=True)
        Image.fromarray(np.vstack([enc(sf[k], sscale[k]) for k in SFC]), "L").save(out / f"sfc_{h:03d}.png", optimize=True)
    g = cfg["grid"]
    step = g["step"] * n
    lats, lons = T.lats[::n], T.lons[::n]
    meta = {"model": model, "label": V.MODELS[model]["label"], "run": run, "init": init.strftime("%Y-%m-%dT%H:%MZ"),
            "hours": got, "levels": lev, "vars": has, "sfc": list(SFC),
            "grid": {"lat0": float(lats[-1]), "lat1": float(lats[0]), "lon0": float(lons[0]), "lon1": float(lons[-1]),
                     "step": step, "nx": nx, "ny": ny},
            "scale": {k: scale[k] for k in has}, "sscale": sscale, "credit": V.MODELS[model]["credit"]}
    (out / "meta.json").write_text(json.dumps(meta, separators=(",", ":")))
    j, i = int(np.argmin(abs(lats - 40))), int(np.argmin(abs(lons + 75.25)))
    up, sf = res[got[2]]
    log(f"{model}: Philadelphia hour {got[2]}: ps {sf['ps'][j, i]:.0f} t2 {sf['t2'][j, i] - 273.15:.1f} td2 {sf['td2'][j, i] - 273.15:.1f}")
    for z, p in enumerate(lev):
        log(f"  {p:5d} mb " + " ".join(f"{k}={up[k][z, j, i] - (273.15 if k == 't' else 0):.2f}" for k in has))
    log(f"{model}: wrote {out} ({sum(f.stat().st_size for f in out.iterdir()) / 1e6:.1f} MB)")


def merge(d):
    d = Path(d)
    for m in OUT.iterdir() if OUT.exists() else []:
        for r in m.iterdir():
            shutil.rmtree(d / m.name / r.name, ignore_errors=True)
            shutil.copytree(r, d / m.name / r.name)
    models = {}
    for m in CFG:
        runs = sorted([r.name for r in (d / m).iterdir() if (r / "meta.json").exists()], reverse=True) if (d / m).exists() else []
        for old in runs[KEEP:]:
            shutil.rmtree(d / m / old)
        if runs:
            models[m] = {"label": V.MODELS[m]["label"], "runs": runs[:KEEP]}
    (d / "index.json").write_text(json.dumps({"updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                                              "models": models}))
    log(f"index: {models}")


if __name__ == "__main__":
    merge(sys.argv[2]) if sys.argv[1] == "merge" else build(sys.argv[1])
