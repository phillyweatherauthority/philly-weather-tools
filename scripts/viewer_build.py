#!/usr/bin/env python3
"""Model Lab data builder for phillyweatherauthority.com.

Turns one model run into compact data "sprites" the browser renders itself: one 8-bit
grayscale PNG per field with every forecast frame stacked top to bottom, plus meta.json.
The Model Lab page colors, contours, stacks and animates them client-side, so any layer
combination works without pre-made images.

Models (all free and openly licensed):
  gfs      NOAA GFS 0.25 deg, 0-240 h every 6 h
  ifs      ECMWF IFS HRES 0.25 deg open data (CC BY 4.0), 0-240 h every 6 h
  aifs     ECMWF AIFS single (AI model) 0.25 deg open data (CC BY 4.0), 0-240 h every 6 h
  aifsens  ECMWF AIFS ensemble: mean of members 1-20, averaged here (CC BY 4.0), 0-240 h every 6 h
  ecens    ECMWF IFS ensemble: mean of members 1-20, averaged here (CC BY 4.0), 0-240 h every 6 h
  geps     Canadian GEPS 21-member mean 0.5 deg, 0-240 h every 6 h
  aigfs    NOAA AIGFS (AI version of the GFS) 0.25 deg, 0-240 h every 6 h
  woofnam  WOOF-NAM 12 km by Recast (CC BY 4.0), 0-84 h every 3 h, regridded to 0.125 deg
  rrfs     NOAA RRFS 3 km, 0-84 h every 3 h, averaged to 0.125 deg

GFS, GEFS, ECMWF, AIFS, AIGFS and RRFS use all four daily runs (the 06Z and 18Z ECMWF runs stop at
144 h in the open data); the rest use 00Z and 12Z.

Fields: t2, t850, mslp, z500, vort (500 mb absolute vorticity), jet (250 mb wind speed),
u10/v10, prt (precip rate + type), snow10 / snowku (accumulated snow, 10:1 and Kuchera),
qpf (accumulated liquid), refc (simulated radar, WOOF-NAM and RRFS).

Usage: viewer_build.py <model>   ->  out/viewer/<model>/<run>/
"""
import json
import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from pattern_drivers import idx_range  # noqa: E402
from wind200_map import ECMWF, get, log  # noqa: E402

GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
AIGFS = "https://noaa-nws-graphcastgfs-pds.s3.amazonaws.com"
GEPS_MEAN = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/naefs/prod"
GEPS_RAW = "https://dd.weather.gc.ca"
ENS_MEMBERS = 20            # of the 50 perturbed AIFS (and IFS ensemble) members; same count the site's other charts use
WOOF = "https://woof-nam.recastsystems.com"
RRFS = "https://noaa-rrfs-ops-pds.s3.amazonaws.com"
FOUR_A_DAY = ("gfs", "gefs", "ifs", "aifs", "aigfs", "rrfs")
REGIONAL = ("woofnam", "rrfs")          # high-resolution, 84 hours, do not cover the whole map
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/viewer-data/"
OUTROOT = Path("out/viewer")

GRIDS = {
    "global": dict(lat0=20.0, lat1=55.0, lon0=-130.0, lon1=-60.0, step=0.25),
    "woofnam": dict(lat0=22.0, lat1=52.0, lon0=-125.0, lon1=-65.0, step=0.125),
}
MODELS = {
    "gfs": dict(label="GFS", grid="global", hours=list(range(0, 241, 6)),
                credit="NOAA/NCEP GFS 0.25 deg"),
    "gefs": dict(label="GEFS mean", grid="global", hours=list(range(0, 241, 6)),
                 credit="NOAA/NCEP GEFS 31-member ensemble mean, 0.5 deg"),
    "ifs": dict(label="ECMWF", grid="global", hours=list(range(0, 241, 6)),
                credit="ECMWF IFS open data (CC BY 4.0)", path="ifs/0p25/oper"),
    "aifs": dict(label="ECMWF AIFS", grid="global", hours=list(range(0, 241, 6)),
                 credit="ECMWF AIFS open data (CC BY 4.0)", path="aifs-single/0p25/oper"),
    "aifsens": dict(label="AIFS mean", grid="global", hours=list(range(0, 241, 6)),
                    credit="ECMWF AIFS ensemble open data, 20-member mean computed by PWA (CC BY 4.0)"),
    "aigfs": dict(label="AIGFS", grid="global", hours=list(range(0, 241, 6)),
                  credit="NOAA/NCEP AIGFS 0.25 deg"),
    "ecens": dict(label="ECMWF mean", grid="global", hours=list(range(0, 241, 6)),
                  credit="ECMWF IFS ensemble open data, 20-member mean computed by PWA (CC BY 4.0)"),
    "geps": dict(label="Canadian mean", grid="global", hours=list(range(0, 241, 6)),
                 credit="GEPS 21-member ensemble mean, 0.5 deg. Data source: Environment and Climate Change Canada"),
    "woofnam": dict(label="WOOF-NAM", grid="woofnam", hours=list(range(0, 85, 3)),
                    credit="WOOF-NAM by Recast (CC BY 4.0)"),
    "rrfs": dict(label="RRFS", grid="woofnam", hours=list(range(0, 85, 3)), credit="NOAA/NCEP RRFS 3 km"),
}
# value encodings (8-bit): lin -> 0 = missing, 1..255 linear over [min, max];
# sq -> 0..255 maps to max * (k/255)^2; prt -> type*64 + rate level (see encode_prt)
ENC = {
    "t2": dict(enc="lin", min=-40, max=120, units="F", label="2 m temperature"),
    "t850": dict(enc="lin", min=-45, max=35, units="C", label="850 mb temperature"),
    "mslp": dict(enc="lin", min=940, max=1070, units="mb", label="Sea-level pressure"),
    "z500": dict(enc="lin", min=460, max=610, units="dam", label="500 mb height"),
    "vort": dict(enc="lin", min=0, max=50, units="1e-5/s", label="500 mb vorticity"),
    "jet": dict(enc="lin", min=0, max=240, units="kt", label="250 mb wind"),
    "u10": dict(enc="lin", min=-90, max=90, units="kt", label="10 m wind (east-west)"),
    "gust": dict(enc="lin", min=0, max=127, units="mph", label="Wind gusts"),
    "v10": dict(enc="lin", min=-90, max=90, units="kt", label="10 m wind (north-south)"),
    "prt": dict(enc="prt", rmin=0.004, rmax=3.0, units="in/hr", label="Precipitation rate and type"),
    "snow10": dict(enc="sq", max=60, units="in", label="Snowfall (10:1)"),
    "snowku": dict(enc="sq", max=60, units="in", label="Snowfall (Kuchera)"),
    "qpf": dict(enc="sq", max=15, units="in", label="Total precipitation"),
    "refc": dict(enc="lin", min=0, max=80, units="dBZ", label="Simulated radar"),
    "qvec": dict(enc="lin", min=-40, max=40, units="2e-18 m/kg/s", label="QG forcing, 700 mb (Q-vector convergence)"),
    "fgen700": dict(enc="lin", min=-5, max=20, units="K/100km/3h", label="Frontogenesis, 700 mb"),
    "fgen850": dict(enc="lin", min=-5, max=20, units="K/100km/3h", label="Frontogenesis, 850 mb"),
    "w700": dict(enc="lin", min=-30, max=30, units="microbar/s up", label="Vertical motion, 700 mb"),
    "warm": dict(enc="lin", min=-5, max=15, units="C", label="Warm layer aloft over freezing ground"),
    "thk": dict(enc="lin", min=480, max=600, units="dam", label="1000-500 mb thickness"),
    "cape": dict(enc="lin", min=0, max=5000, units="J/kg", label="CAPE (most unstable)"),
    "shear": dict(enc="lin", min=0, max=120, units="kt", label="Deep-layer shear (surface to 500 mb)"),
}
DIAG = ("qvec", "fgen700", "fgen850", "w700", "warm", "thk", "cape", "shear")
OPTIONAL = DIAG + ("gust",)  # left out of a run when the model does not provide them
R_EARTH = 6.371e6
OMEGA = 7.292e-5


# ── grids ─────────────────────────────────────────────────────────────────────
class Target:
    def __init__(self, g):
        self.g = g
        s = g["step"]
        self.lats = np.round(np.arange(g["lat1"], g["lat0"] - s / 2, -s), 4)    # north -> south
        self.lons = np.round(np.arange(g["lon0"], g["lon1"] + s / 2, s), 4)
        self.ny, self.nx = len(self.lats), len(self.lons)
        self.LAT, self.LON = np.meshgrid(self.lats, self.lons, indexing="ij")

    def meta(self):
        return dict(self.g, nx=self.nx, ny=self.ny)


def decode_msg(blob):
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        info = {k: eccodes.codes_get(h, k) for k in ("gridType", "Ni", "Nj")}
        v = eccodes.codes_get_values(h)
        if info["gridType"] == "regular_ll":
            for k in ("latitudeOfFirstGridPointInDegrees", "longitudeOfFirstGridPointInDegrees",
                      "iDirectionIncrementInDegrees", "jDirectionIncrementInDegrees", "jScansPositively"):
                info[k] = eccodes.codes_get(h, k)
        else:
            info["lats"] = eccodes.codes_get_array(h, "latitudes")
            info["lons"] = eccodes.codes_get_array(h, "longitudes")
            for k in ("LoVInDegrees", "Latin1InDegrees", "uvRelativeToGrid"):
                try:
                    info[k] = eccodes.codes_get(h, k)
                except Exception:  # noqa: BLE001
                    pass
        miss = eccodes.codes_get(h, "missingValue")
    finally:
        eccodes.codes_release(h)
    v = np.where(v == miss, np.nan, v)
    return v, info


class Regridder:
    """Maps a source grid onto the target grid (index lookup for regular lat/lon,
    nearest neighbour for projected grids like WOOF-NAM's Lambert)."""

    def __init__(self, info, T, box=1):
        self.T = T
        self.box = box                   # average this many source cells across (3 km RRFS -> 12 km)
        ni, nj = info["Ni"], info["Nj"]
        self.shape = (nj, ni)
        if info["gridType"] == "regular_ll":
            la0 = info["latitudeOfFirstGridPointInDegrees"]
            lo0 = info["longitudeOfFirstGridPointInDegrees"]
            di = info["iDirectionIncrementInDegrees"]
            dj = info["jDirectionIncrementInDegrees"]
            sgn = 1 if info["jScansPositively"] else -1
            jj = np.round((T.lats - la0) / (sgn * dj)).astype(int)
            ii = np.round(((T.lons - lo0) % 360) / di).astype(int) % ni
            self.idx = (jj[:, None], ii[None, :])
            self.alpha = None
        else:
            from scipy.spatial import cKDTree
            la = info["lats"]
            lo = np.where(info["lons"] > 180, info["lons"] - 360, info["lons"])
            c = math.cos(math.radians(40))
            tree = cKDTree(np.c_[la, lo * c])
            _, k = tree.query(np.c_[T.LAT.ravel(), T.LON.ravel() * c])
            self.flat = k.reshape(T.ny, T.nx)
            lov = info.get("LoVInDegrees", 265.0)
            lov = lov - 360 if lov > 180 else lov
            lat1 = info.get("Latin1InDegrees", 25.0)
            # grid-relative -> earth-relative wind rotation angle at each target point
            self.alpha = np.radians(math.sin(math.radians(lat1)) * (T.LON - lov))
            self.idx = None

    def __call__(self, v):
        if self.idx is not None:
            return v.reshape(self.shape)[self.idx]
        if self.box > 1:
            from scipy.ndimage import uniform_filter
            a = v.reshape(self.shape)
            m = np.isfinite(a)
            n = uniform_filter(m.astype(np.float32), self.box, mode="nearest")
            a = uniform_filter(np.where(m, a, 0.0).astype(np.float32), self.box, mode="nearest")
            v = np.where(n > 0.25, a / np.maximum(n, 1e-3), np.nan).ravel()
        return v[self.flat]


# ── fetching ──────────────────────────────────────────────────────────────────
class Fetcher:
    def __init__(self, T, box=1):
        self.T = T
        self.box = box
        self.rg = None
        self.sess = requests.Session()

    def grab(self, url, rng):
        blob = None
        for t in range(4):
            try:
                r = self.sess.get(url, headers={"Range": rng}, timeout=120)
                if r.status_code in (200, 206):
                    blob = r.content
                    break
            except Exception:  # noqa: BLE001
                pass
        if blob is None:
            return None
        v, info = decode_msg(blob)
        if self.rg is None:
            self.rg = Regridder(info, self.T, self.box)
            if self.box > 1 and self.rg.alpha is not None and not info.get("uvRelativeToGrid", 1):
                self.rg.alpha = None      # winds already east-west / north-south
        return self.rg(v).astype(np.float32)


def noaa_fields(F, url, want):
    """want: {key: idx substring}. Returns {key: array}."""
    try:
        idx = get(url + ".idx", tries=3).text
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for k, pat in want.items():
        rng = idx_range(idx, pat)
        if rng:
            a = F.grab(url, rng)
            if a is not None:
                out[k] = a
    return out, idx


def ecmwf_fields(F, base, want):
    """want: {key: (param, levtype, level or None)}."""
    try:
        lines = get(base + ".index", tries=3).text.splitlines()
    except Exception:  # noqa: BLE001
        return {}
    recs = {}
    for ln in lines:
        if not ln.startswith("{"):
            continue
        r = json.loads(ln)
        recs[(r.get("param"), r.get("levtype"), str(r.get("levelist", "")))] = r
    out = {}
    for k, (p, lt, lev) in want.items():
        r = None
        for pp in (p if isinstance(p, tuple) else (p,)):      # a tuple lists alternative parameter names
            r = recs.get((pp, lt, "" if lev is None else str(lev)))
            if r:
                break
        if not r:
            continue
        a = F.grab(base + ".grib2", f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}")
        if a is not None:
            out[k] = a
    return out


# ── model runs ────────────────────────────────────────────────────────────────
def exists(url):
    try:
        get(url, tries=1, timeout=30)
        return True
    except Exception:  # noqa: BLE001
        return False


def latest_run(model, step=12):
    """Newest complete run. step: 12 for the 00Z and 12Z runs, 6 for all four."""
    now = datetime.now(timezone.utc)
    if model == "woofnam":
        st = get(f"{WOOF}/status.json", timeout=30).json()
        cyc = [c for c in st.get("cycles", []) if c.get("state") == "complete"
               and c["cycle"][11:13] in ("00", "12") and int(c.get("final_hour", 0)) >= 84]
        if not cyc:
            return None, None
        c = max(cyc, key=lambda x: x["cycle"])
        return datetime.strptime(c["cycle"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc), c["path"]
    for back in range(0, 60, step):
        t = (now - timedelta(hours=back)).replace(minute=0, second=0, microsecond=0)
        t = t.replace(hour=t.hour - t.hour % step)
        if model == "gfs":
            ok = exists(f"{GFS}/gfs.{t:%Y%m%d}/{t:%H}/atmos/gfs.t{t:%H}z.pgrb2.0p25.f240.idx")
        elif model == "gefs":
            ok = exists(f"{GEFS}/gefs.{t:%Y%m%d}/{t:%H}/atmos/pgrb2ap5/geavg.t{t:%H}z.pgrb2a.0p50.f240.idx")
        elif model == "aigfs":
            ok = all(exists(f"{aigfs_base(t, 240, k)}.idx") for k in ("sfc", "pres"))
        elif model == "rrfs":
            ok = all(exists(rrfs_base(t, 84, k) + ".idx") for k in ("2dfld", "prslev"))
        elif model == "geps":
            ok = exists(geps_mean_url(t, 240) + ".idx") and exists(geps_snow_url(t, 240))
        elif model == "ecens":
            ok = exists(f"{ECMWF}/{t:%Y%m%d}/{t:%H}z/ifs/0p25/enfo/{t:%Y%m%d%H}0000-240h-enfo-ef.index")
        elif model == "aifsens":
            ok = exists(f"{ECMWF}/{t:%Y%m%d}/{t:%H}z/aifs-ens/0p25/enfo/{t:%Y%m%d%H}0000-240h-enfo-pf.index")
        else:
            p = MODELS[model]["path"]
            ok = exists(f"{ECMWF}/{t:%Y%m%d}/{t:%H}z/{p}/{t:%Y%m%d%H}0000-{run_hours(model, t)[-1]}h-oper-fc.index")
        if ok:
            return t, None
    return None, None


def run_hours(model, init):
    """Forecast hours of this run: ECMWF's 06Z and 18Z runs are published out to 144 h."""
    hs = MODELS[model]["hours"]
    return [h for h in hs if h <= 144] if model == "ifs" and init.hour in (6, 18) else hs


TLEVS = (850, 925, 700, 500)
DLEVS = (850, 700)          # levels for the QG and frontogenesis diagnostics
QSCALE = 5e17               # Q-vector forcing display units: 2e-18 m kg^-1 s^-1 (relative strength)


def step_gfs(F, init, s):
    base = f"{GFS}/gfs.{init:%Y%m%d}/{init:%H}/atmos/gfs.t{init:%H}z.pgrb2.0p25.f{s:03d}"
    tag = "anl" if s == 0 else f"{s} hour fcst"
    want = {"t2": ":TMP:2 m above ground:", "mslp": ":PRMSL:mean sea level:", "z500": ":HGT:500 mb:",
            "absv": ":ABSV:500 mb:", "u250": ":UGRD:250 mb:", "v250": ":VGRD:250 mb:",
            "u10": ":UGRD:10 m above ground:", "v10": ":VGRD:10 m above ground:", "gust": ":GUST:surface:"}
    for p in TLEVS:
        want[f"t{p}"] = f":TMP:{p} mb:"
    for p in DLEVS:
        want[f"z{p}"] = f":HGT:{p} mb:"
        want[f"u{p}"] = f":UGRD:{p} mb:"
        want[f"v{p}"] = f":VGRD:{p} mb:"
    want.update({"z1000": ":HGT:1000 mb:", "w700": ":VVEL:700 mb:", "cape": ":CAPE:180-0 mb above ground:",
                 "u500": ":UGRD:500 mb:", "v500": ":VGRD:500 mb:"})
    if s > 0:
        want["tp_tot"] = f":APCP:surface:0-{s} hour acc"
        want["tp_b6"] = f":APCP:surface:{s - 6}-{s} hour acc"
        for k, v in (("crain", "CRAIN"), ("csnow", "CSNOW"), ("cfrzr", "CFRZR"), ("cicep", "CICEP")):
            want[k] = f":{v}:surface:{tag}"
    res = noaa_fields(F, base, want)
    return res[0] if isinstance(res, tuple) else res


def step_gefs(F, init, s):
    want = {"t2": ":TMP:2 m above ground:", "mslp": ":PRMSL:mean sea level:", "z500": ":HGT:500 mb:",
            "u250": ":UGRD:250 mb:", "v250": ":VGRD:250 mb:",
            "u10": ":UGRD:10 m above ground:", "v10": ":VGRD:10 m above ground:", "gust": ":GUST:surface:"}
    for p in TLEVS:
        want[f"t{p}"] = f":TMP:{p} mb:"
    for p in DLEVS:
        want[f"z{p}"] = f":HGT:{p} mb:"
        want[f"u{p}"] = f":UGRD:{p} mb:"
        want[f"v{p}"] = f":VGRD:{p} mb:"
    want.update({"z1000": ":HGT:1000 mb:", "w700": ":VVEL:700 mb:", "cape": ":CAPE:180-0 mb above ground:",
                 "u500": ":UGRD:500 mb:", "v500": ":VGRD:500 mb:"})
    if s > 0:
        want["tp_b6"] = ":APCP:surface:"           # 6 h bucket (mean of the members)
        for k, v in (("crain", "CRAIN"), ("csnow", "CSNOW"), ("cfrzr", "CFRZR"), ("cicep", "CICEP")):
            want[k] = f":{v}:surface:"             # member fractions 0..1; >=0.5 works as a vote
    out = {}
    for part in ("a", "b"):
        base = (f"{GEFS}/gefs.{init:%Y%m%d}/{init:%H}/atmos/pgrb2{part}p5/"
                f"geavg.t{init:%H}z.pgrb2{part}.0p50.f{s:03d}")
        left = {k: v for k, v in want.items() if k not in out}
        if not left:
            break
        res = noaa_fields(F, base, left)
        out.update(res[0] if isinstance(res, tuple) else res)
    return out


def step_ecmwf(F, model, init, s):
    p = MODELS[model]["path"]
    base = f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/{p}/{init:%Y%m%d%H}0000-{s}h-oper-fc"
    want = {"t2": ("2t", "sfc", None), "mslp": ("msl", "sfc", None), "z500": ("gh", "pl", 500),
            "u250": ("u", "pl", 250), "v250": ("v", "pl", 250), "u10": ("10u", "sfc", None),
            "v10": ("10v", "sfc", None), "tp_tot": ("tp", "sfc", None), "sf_tot": ("sf", "sfc", None),
            "gust": (("10fg", "10fg3", "10fg6", "i10fg", "fg10"), "sfc", None)}
    for lv in TLEVS:
        want[f"t{lv}"] = ("t", "pl", lv)
    for lv in DLEVS:
        want[f"z{lv}"] = ("gh", "pl", lv)
        want[f"u{lv}"] = ("u", "pl", lv)
        want[f"v{lv}"] = ("v", "pl", lv)
    want.update({"z1000": ("gh", "pl", 1000), "w700": ("w", "pl", 700),
                 "u500": ("u", "pl", 500), "v500": ("v", "pl", 500)})
    if model == "ifs":
        want["vo"] = ("vo", "pl", 500)
        want["ptype"] = ("ptype", "sfc", None)
        want["cape"] = ("mucape", "sfc", None)
    else:
        want["u500"] = ("u", "pl", 500)
        want["v500"] = ("v", "pl", 500)
    return ecmwf_fields(F, base, want)


def aigfs_base(init, s, kind):
    return f"{AIGFS}/aigfs.{init:%Y%m%d}/{init:%H}/model/atmos/grib2/aigfs.t{init:%H}z.{kind}.f{s:03d}.grib2"


def step_aigfs(F, init, s):
    sfc = {"t2": ":TMP:2 m above ground:", "mslp": ":PRMSL:mean sea level:",
           "u10": ":UGRD:10 m above ground:", "v10": ":VGRD:10 m above ground:"}
    if s > 0:
        sfc["tp_b6"] = f":APCP:surface:{s - 6}-{s} hour acc"
    prs = {"z500": ":HGT:500 mb:", "z1000": ":HGT:1000 mb:", "w700": ":VVEL:700 mb:",
           "u250": ":UGRD:250 mb:", "v250": ":VGRD:250 mb:", "u500": ":UGRD:500 mb:", "v500": ":VGRD:500 mb:"}
    for p in TLEVS:
        prs[f"t{p}"] = f":TMP:{p} mb:"
    for p in DLEVS:
        prs[f"z{p}"] = f":HGT:{p} mb:"
        prs[f"u{p}"] = f":UGRD:{p} mb:"
        prs[f"v{p}"] = f":VGRD:{p} mb:"
    out = {}
    for kind, want in (("sfc", sfc), ("pres", prs)):
        res = noaa_fields(F, aigfs_base(init, s, kind), want)
        out.update(res[0] if isinstance(res, tuple) else res)
    return out


def rrfs_base(init, s, kind):
    return f"{RRFS}/rrfs.{init:%Y%m%d}/{init:%H}/rrfs.t{init:%H}z.{kind}.3km.f{s:03d}.conus.grib2"


def step_rrfs(F, init, s):
    sfc = {"t2": ":TMP:2 m above ground:", "mslp": ":MSLET:mean sea level:", "gust": ":GUST:surface:",
           "u10": ":UGRD:10 m above ground:", "v10": ":VGRD:10 m above ground:",
           "refc": ":REFC:entire atmosphere", "cape": ":CAPE:180-0 mb above ground:"}
    if s > 0:
        sfc["tp_tot"] = f":APCP:surface:0-{s} hour acc" if s % 24 else f":APCP:surface:0-{s // 24} day acc"
        for k, v in (("crain", "CRAIN"), ("csnow", "CSNOW"), ("cfrzr", "CFRZR"), ("cicep", "CICEP")):
            sfc[k] = f":{v}:surface:{s} hour fcst"
    prs = {"z500": ":HGT:500 mb:", "z1000": ":HGT:1000 mb:", "absv": ":ABSV:500 mb:", "dzdt": ":DZDT:700 mb:",
           "u250": ":UGRD:250 mb:", "v250": ":VGRD:250 mb:", "u500": ":UGRD:500 mb:", "v500": ":VGRD:500 mb:"}
    for p in TLEVS:
        prs[f"t{p}"] = f":TMP:{p} mb:"
    for p in DLEVS:
        prs[f"z{p}"] = f":HGT:{p} mb:"
        prs[f"u{p}"] = f":UGRD:{p} mb:"
        prs[f"v{p}"] = f":VGRD:{p} mb:"
    out = {}
    for kind, want in (("2dfld", sfc), ("prslev", prs)):
        res = noaa_fields(F, rrfs_base(init, s, kind), want)
        out.update(res[0] if isinstance(res, tuple) else res)
    if s > 0 and ("t2" not in out or "tp_tot" not in out):
        return {}
    w = out.pop("dzdt", None)
    if w is not None and "t700" in out:                 # m/s up -> Pa/s, negative = rising
        out["w700"] = (-w * 9.80665 * 70000.0 / (287.05 * out["t700"])).astype(np.float32)
    return out


def geps_mean_url(t, s):
    return f"{GEPS_MEAN}/cmce.{t:%Y%m%d}/{t:%H}/pgrb2ap5/cmc_geavg.t{t:%H}z.pgrb2a.0p50.f{s:03d}"


def geps_snow_url(t, s):
    return (f"{GEPS_RAW}/{t:%Y%m%d}/WXO-DD/ensemble/geps/grib2/raw/{t:%H}/{s:03d}/"
            f"CMC_geps-raw_ASNOW_SFC_0_latlon0p5x0p5_{t:%Y%m%d%H}_P{s:03d}_allmbrs.grib2")


def step_geps(F, init, s):
    """Canadian ensemble mean from NOAA's copy (one whole file per step: that server limits the
    number of requests), plus the 21 members' own snowfall from Environment Canada, averaged here."""
    want = {"t2": ":TMP:2 m above ground:", "mslp": ":PRMSL:mean sea level:", "z500": ":HGT:500 mb:",
            "z1000": ":HGT:1000 mb:", "u250": ":UGRD:250 mb:", "v250": ":VGRD:250 mb:",
            "u500": ":UGRD:500 mb:", "v500": ":VGRD:500 mb:",
            "u10": ":UGRD:10 m above ground:", "v10": ":VGRD:10 m above ground:"}
    for p in TLEVS:
        want[f"t{p}"] = f":TMP:{p} mb:"
    for p in DLEVS:
        want[f"z{p}"] = f":HGT:{p} mb:"
        want[f"u{p}"] = f":UGRD:{p} mb:"
        want[f"v{p}"] = f":VGRD:{p} mb:"
    if s > 0:
        want["tp_b6"] = f":APCP:surface:{s - 6}-{s} hour acc"
        # precipitation-type fractions, unnamed in this file's index
        want.update(crain="parmcat=1 parm=192:", cfrzr="parmcat=1 parm=193:", cicep="parmcat=1 parm=194:",
                    csnow="parmcat=1 parm=195:")
    out = {}
    try:
        idx = get(geps_mean_url(init, s) + ".idx", tries=4).text
        blob = get(geps_mean_url(init, s), timeout=180, tries=4).content
    except Exception:  # noqa: BLE001
        return {}

    def field(b):
        v, info = decode_msg(b)
        if F.rg is None:
            F.rg = Regridder(info, F.T)
        return F.rg(v).astype(np.float32)
    for k, pat in want.items():
        rng = idx_range(idx, pat)
        if rng:
            a, b = rng[6:].split("-")
            out[k] = field(blob[int(a):int(b) + 1 if b else None])
    if s > 0:
        try:
            blob = get(geps_snow_url(init, s), timeout=180, tries=4).content
            tot, n, o = 0.0, 0, 0
            while blob[o:o + 4] == b"GRIB":
                size = int.from_bytes(blob[o + 8:o + 16], "big")
                tot, n, o = tot + field(blob[o:o + size]).astype(np.float64), n + 1, o + size
            if n >= 15:
                out["sf_mm"] = (tot / n).astype(np.float32)          # run total, mm of water
        except Exception as e:  # noqa: BLE001
            log(f"geps: snowfall missing at {s} h ({str(e)[:60]})")
    return out


def step_ens(F, model, init, s):
    """Mean of members 1..ENS_MEMBERS of ECMWF's AIFS or IFS ensemble (no ready-made mean of these
    fields is published)."""
    ifs = model == "ecens"
    base = (f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/{'ifs' if ifs else 'aifs-ens'}/0p25/enfo/"
            f"{init:%Y%m%d%H}0000-{s}h-enfo-{'ef' if ifs else 'pf'}")
    want = {"t2": ("2t", None), "mslp": ("msl", None), "u10": ("10u", None), "v10": ("10v", None),
            "tp_tot": ("tp", None), "sf_tot": ("sf", None), "z500": ("z", 500), "z1000": ("z", 1000),
            "u250": ("u", 250), "v250": ("v", 250), "u500": ("u", 500), "v500": ("v", 500), "w700": ("w", 700)}
    for lv in TLEVS:
        want[f"t{lv}"] = ("t", lv)
    for lv in DLEVS:
        want[f"z{lv}"] = ("z", lv)
        want[f"u{lv}"] = ("u", lv)
        want[f"v{lv}"] = ("v", lv)
    if ifs:
        want = {k: ("gh" if p == "z" else p, lev) for k, (p, lev) in want.items()}
        want.update(gust=(("10fg", "10fg3", "10fg6"), None), cape=("mucape", None))
    try:
        lines = get(base + ".index", tries=3).text.splitlines()
    except Exception:  # noqa: BLE001
        return {}
    recs = {}
    for ln in lines:
        if ln.startswith("{"):
            r = json.loads(ln)
            n = int(r.get("number") or 0)
            if 1 <= n <= ENS_MEMBERS:
                recs.setdefault((r.get("param"), str(r.get("levelist", ""))), {})[n] = r
    out = {}
    for k, (p, lev) in want.items():
        tot, cnt = None, 0
        names = p if isinstance(p, tuple) else (p,)          # alternative names for one field
        found = next((recs[(n, "" if lev is None else str(lev))] for n in names
                      if (n, "" if lev is None else str(lev)) in recs), {})
        for r in found.values():
            a = F.grab(base + ".grib2", f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}")
            if a is not None:
                tot = a.astype(np.float64) if tot is None else tot + a
                cnt += 1
        # a mean of a different set of members each step would make running totals jump
        if cnt >= ENS_MEMBERS * 0.9:
            out[k] = (tot / cnt / (9.80665 if p == "z" else 1.0)).astype(np.float32)
    return out


def step_woof(F, init, path, s):
    url = f"{WOOF}/{path}woof-nam.t{init:%H}z.awphys{s:02d}.tm00.grib2"
    try:
        text = get(url + ".idx", tries=3).text
    except Exception:  # noqa: BLE001
        return {}
    rows = []
    for ln in text.splitlines():
        p = ln.split(":")
        if len(p) > 5:
            rows.append((int(p[1]), ":" + ":".join(p[3:6]) + ":"))

    def rng_for(match):
        for n, (off, key) in enumerate(rows):
            if match in key:
                end = rows[n + 1][0] - 1 if n + 1 < len(rows) else ""
                return f"bytes={off}-{end}"
        return None
    want = {"t2": ":TMP:2 m above ground:", "mslp": ":MSLET:mean sea level:", "z500": ":HGT:500 mb:",
            "absv": ":ABSV:500 mb:", "u250": ":UGRD:250 mb:", "v250": ":VGRD:250 mb:",
            "u10": ":UGRD:10 m above ground:", "v10": ":VGRD:10 m above ground:",
            "refc": ":REFC:entire atmosphere", "crain": ":CRAIN:surface:", "csnow": ":CSNOW:surface:",
            "cfrzr": ":CFRZR:surface:", "cicep": ":CICEP:surface:", "gust": ":GUST:surface:"}
    for p in TLEVS:
        want[f"t{p}"] = f":TMP:{p} mb:"
    for p in DLEVS:
        want[f"z{p}"] = f":HGT:{p} mb:"
        want[f"u{p}"] = f":UGRD:{p} mb:"
        want[f"v{p}"] = f":VGRD:{p} mb:"
    want.update({"z1000": ":HGT:1000 mb:", "w700": ":VVEL:700 mb:", "cape": ":CAPE:180-0 mb above ground:",
                 "u500": ":UGRD:500 mb:", "v500": ":VGRD:500 mb:"})
    if s > 0:
        b = ((s - 1) // 12) * 12
        want["tp_bucket"] = f":APCP:surface:{b}-{s} hour acc fcst:"
        want["sf_bucket"] = f":WEASD:surface:{b}-{s} hour acc fcst:"
    out = {}
    for k, m in want.items():
        r = rng_for(m)
        if r:
            a = F.grab(url, r)
            if a is not None:
                out[k] = a
    return out


# ── derived fields ────────────────────────────────────────────────────────────
def smooth(a, n=1):
    from scipy.ndimage import uniform_filter
    b = np.where(np.isnan(a), np.nanmean(a), a)
    for _ in range(n):
        b = uniform_filter(b, size=3, mode="nearest")
    return b


def abs_vort(u, v, T):
    lat = np.radians(T.LAT)
    dlam = math.radians(T.g["step"])
    dphi = math.radians(T.g["step"])
    dvdx = np.gradient(v, axis=1) / (R_EARTH * np.cos(lat) * dlam)
    dudy = -np.gradient(u, axis=0) / (R_EARTH * dphi)          # rows run north -> south
    zeta = dvdx - dudy + u * np.tan(lat) / R_EARTH
    return zeta + 2 * OMEGA * np.sin(lat)


def gsmooth(a, sigma_cells):
    """Gaussian smoothing that tolerates missing values (filled with the field mean)."""
    from scipy.ndimage import gaussian_filter
    m = np.isfinite(a)
    if not m.any():
        return a
    b = np.where(m, a, np.nanmean(a))
    return gaussian_filter(b, sigma_cells, mode="nearest")


def grads(a, T):
    """d/dx and d/dy (per metre) on the target lat/lon grid (rows run north -> south)."""
    lat = np.radians(T.LAT)
    d = math.radians(T.g["step"])
    ax = np.gradient(a, axis=1) / (R_EARTH * np.cos(lat) * d)
    ay = -np.gradient(a, axis=0) / (R_EARTH * d)
    return ax, ay


def qvec_forcing(z, t, T, p_pa=70000.0):
    """QG omega forcing from Q-vectors at one level: -2 div(Q), positive = forced ascent.
    Geostrophic wind from smoothed heights; returned in 2e-18 m kg^-1 s^-1 (QSCALE)."""
    sig = 1.5 / T.g["step"]                          # synoptic scale: Q-vectors on smoothed fields
    zs, ts = gsmooth(z, sig), gsmooth(t, sig)
    f = 2 * OMEGA * np.sin(np.radians(np.maximum(T.LAT, 15.0)))
    zx, zy = grads(zs, T)
    ug, vg = -9.80665 / f * zy, 9.80665 / f * zx
    ugx, ugy = grads(ug, T)
    vgx, vgy = grads(vg, T)
    tx, ty = grads(ts, T)
    k = 287.05 / p_pa
    q1 = -k * (ugx * tx + vgx * ty)
    q2 = -k * (ugy * tx + vgy * ty)
    q1x, _ = grads(q1, T)
    _, q2y = grads(q2, T)
    return gsmooth(-2 * (q1x + q2y), 1.0 / T.g["step"]) * QSCALE


def frontogenesis(t, u, v, T, p_pa):
    """2-D Petterssen frontogenesis of potential temperature, K per 100 km per 3 h."""
    sig = 0.5 / T.g["step"]
    th = gsmooth(t, sig) * (100000.0 / p_pa) ** 0.2857
    us, vs = gsmooth(u, sig), gsmooth(v, sig)
    thx, thy = grads(th, T)
    ux, uy = grads(us, T)
    vx, vy = grads(vs, T)
    mag = np.hypot(thx, thy)
    fg = -(thx * thx * ux + thx * thy * (vx + uy) + thy * thy * vy) / np.maximum(mag, 1e-9)
    return np.where(mag > 1e-7, fg * 1e5 * 10800.0, 0.0)


def temp_ptype(t2k, t850k):
    """0 rain, 1 snow, 2 mix/sleet, 3 freezing rain, from surface and 850 mb temperatures."""
    out = np.zeros_like(t2k, dtype=np.int8)
    t2, t8 = t2k - 273.15, t850k - 273.15
    out[(t2 <= 1.0) & (t8 <= 0.0)] = 1
    out[(t2 <= 0.0) & (t8 > 0.0) & (t8 <= 3.0)] = 2
    out[(t2 <= 0.0) & (t8 > 3.0)] = 3
    out[(t2 > 0.0) & (t2 <= 1.5) & (t8 > 0.0) & (t8 <= 1.5)] = 2
    return out


def snow_fraction(d0, d1, orog=None, n=6):
    """Share of a step's precipitation to count as snow when a model gives no snow or type field.
    Temperatures are interpolated through the step, so rain that ends as a cold front passes is
    not counted as snow because of the cold air at the end. Snow needs the whole layer from
    925 to 700 mb at or below freezing and 1 C or colder at the ground. Levels that lie below
    the terrain (orog, metres) are ignored."""
    keys = ("t2", "t925", "t850", "t700")
    if not all(k in d0 and k in d1 for k in keys):
        return None
    under = {}
    if orog is not None and all(k in d1 for k in ("z1000", "z850", "z700")):
        under = {"t925": (d1["z1000"] + d1["z850"]) / 2 < orog, "t850": d1["z850"] < orog, "t700": d1["z700"] < orog}
    tot = np.zeros_like(d1["t2"])
    for f in (np.arange(n) + 0.5) / n:
        t = {k: (1 - f) * d0[k] + f * d1[k] - 273.15 for k in keys}
        for k, m in under.items():
            t[k] = np.where(m, -99.0, t[k])
        aloft = np.maximum(np.maximum(t["t925"], t["t850"]), t["t700"])
        tot += (t["t2"] <= 1.0) & (aloft <= 0.0)
    return tot / n


def kuchera(tcols):
    tmax = np.nanmax(np.stack(tcols), axis=0)
    r = np.where(tmax > 271.16, 12 + 2 * (271.16 - tmax), 12 + (271.16 - tmax))
    return np.nan_to_num(np.clip(r, 2, 30), nan=10.0)


def encode(name, a):
    e = ENC[name]
    if e["enc"] == "lin":
        k = 1 + np.round((np.clip(a, e["min"], e["max"]) - e["min"]) / (e["max"] - e["min"]) * 254)
        k = np.where(np.isnan(a), 0, k)
    elif e["enc"] == "sq":
        k = np.round(np.sqrt(np.clip(np.nan_to_num(a), 0, e["max"]) / e["max"]) * 255)
    return k.astype(np.uint8)


def encode_prt(rate, ptype):
    e = ENC["prt"]
    lo, hi = math.log10(e["rmin"]), math.log10(e["rmax"])
    r = np.nan_to_num(rate)
    lvl = 1 + np.round((np.log10(np.clip(r, e["rmin"], e["rmax"])) - lo) / (hi - lo) * 62)
    k = np.where(r < e["rmin"], 0, np.clip(ptype, 0, 3) * 64 + np.clip(lvl, 1, 63))
    return k.astype(np.uint8)


# ── build ─────────────────────────────────────────────────────────────────────
def build(model):
    cfg = MODELS[model]
    T = Target(GRIDS[cfg["grid"]])
    init, wpath = latest_run(model, 6 if model in FOUR_A_DAY else 12)
    if init is None:
        # a source that is briefly out of reach is not worth an alarm while the lab still has a recent run
        try:
            idx = requests.get(RAW + f"index.json?x={int(datetime.now(timezone.utc).timestamp())}", timeout=30).json()
            have = datetime.strptime(max(idx["models"][model]["runs"]), "%Y%m%d%H").replace(tzinfo=timezone.utc)
        except Exception:
            have = None
        if have and datetime.now(timezone.utc) - have < timedelta(hours=36):
            Path("out").mkdir(parents=True, exist_ok=True)
            Path("out/SKIP").write_text("")
            print(f"::warning::{model}: no complete run found, keeping {have:%Y%m%d%H}")
            return
        raise SystemExit(f"{model}: no complete run found")
    run = f"{init:%Y%m%d%H}"
    log(f"{model}: run {run}")
    if not os.environ.get("FORCE"):
        try:
            idx = requests.get(RAW + f"index.json?x={int(datetime.now(timezone.utc).timestamp())}", timeout=30).json()
            if run in idx.get("models", {}).get(model, {}).get("runs", []):
                log("already published")
                Path("out/SKIP").parent.mkdir(parents=True, exist_ok=True)
                Path("out/SKIP").write_text("")
                return
        except Exception:  # noqa: BLE001
            pass
    hours = run_hours(model, init)
    F = Fetcher(T, box=4 if model == "rrfs" else 1)

    def one(s):
        if model == "gfs":
            return s, step_gfs(F, init, s)
        if model == "gefs":
            return s, step_gefs(F, init, s)
        if model == "aigfs":
            return s, step_aigfs(F, init, s)
        if model in ("aifsens", "ecens"):
            return s, step_ens(F, model, init, s)
        if model == "geps":
            return s, step_geps(F, init, s)
        if model == "rrfs":
            return s, step_rrfs(F, init, s)
        if model == "woofnam":
            return s, step_woof(F, init, wpath, s)
        return s, step_ecmwf(F, model, init, s)

    first = one(hours[0])          # sets up the regridder before threads start
    with ThreadPoolExecutor({"geps": 3, "rrfs": 5}.get(model, 8)) as ex:
        raw = dict([first] + list(ex.map(one, hours[1:])))
    got = [h for h in hours if raw.get(h)]
    log(f"{model}: {len(got)}/{len(hours)} frames fetched")
    if len(got) < len(hours) * 0.8:
        raise SystemExit("too many missing frames")

    orog = None
    if model in ("aigfs", "gfs", "gefs", "rrfs"):     # terrain for the snow estimate, always from the GFS
        res = noaa_fields(Fetcher(T), f"{GFS}/gfs.{init:%Y%m%d}/{init:%H}/atmos/gfs.t{init:%H}z.pgrb2.0p25.f000",
                          {"o": ":HGT:surface:"})
        orog = res[0].get("o") if isinstance(res, tuple) else None
        log(f"{model}: terrain " + ("missing" if orog is None else f"max {np.nanmax(orog):.0f} m"))
    rot = F.rg.alpha if F.rg is not None else None
    frames = {k: [] for k in ENC if not (k == "refc" and model not in REGIONAL)}
    tp_prev = np.zeros((T.ny, T.nx), np.float32)       # liquid accumulated since init (mm)
    sw10 = np.zeros_like(tp_prev)                       # snow 10:1 (in)
    swku = np.zeros_like(tp_prev)
    sf_prev_tot = np.zeros_like(tp_prev)
    woof_done = {"tp": 0.0, "sf": 0.0}
    woof_bucket_base = {"tp": np.zeros_like(tp_prev), "sf": np.zeros_like(tp_prev)}
    nan = np.full((T.ny, T.nx), np.nan, np.float32)
    prev_h = hours[0]
    prev_snow = None                                    # was it snowing at the previous frame (GFS, GEFS)
    # ECMWF accumulations: metres of water (scale x1000) unless the run total is clearly in mm
    last = next((raw[h] for h in reversed(hours) if raw.get(h) and "tp_tot" in raw[h]), None)
    tp_scale = 1000.0 if last is None or np.nanmax(last["tp_tot"]) < 5 else 1.0
    sf_scale = tp_scale
    for h in hours:
        d = raw.get(h) or {}
        dt = max(1, h - prev_h)
        t2 = d.get("t2", nan)
        t850 = d.get("t850", nan)
        u10, v10 = d.get("u10", nan), d.get("v10", nan)
        u250, v250 = d.get("u250", nan), d.get("v250", nan)
        lv_u = {lv: d.get(f"u{lv}", nan) for lv in DLEVS}
        lv_v = {lv: d.get(f"v{lv}", nan) for lv in DLEVS}
        if rot is not None:
            ca, sa = np.cos(rot), np.sin(rot)
            u10, v10 = ca * u10 + sa * v10, -sa * u10 + ca * v10
            u250, v250 = ca * u250 + sa * v250, -sa * u250 + ca * v250
            for lv in DLEVS:
                lv_u[lv], lv_v[lv] = ca * lv_u[lv] + sa * lv_v[lv], -sa * lv_u[lv] + ca * lv_v[lv]
        diag = {}
        try:
            if f"z700" in d and "t700" in d:
                diag["qvec"] = qvec_forcing(d["z700"], d["t700"], T, 70000.0)
            for lv in DLEVS:
                if f"t{lv}" in d and np.isfinite(lv_u[lv]).any():
                    diag[f"fgen{lv}"] = frontogenesis(d[f"t{lv}"], lv_u[lv], lv_v[lv], T, lv * 100.0)
            if "w700" in d:                                   # Pa/s, negative = rising -> microbar/s up
                diag["w700"] = gsmooth(-d["w700"] * 10.0, 0.25 / T.g["step"])
            tl = [d.get(f"t{lv}") for lv in (925, 850, 700)]
            if all(x is not None for x in tl) and np.isfinite(t2).any():
                tmax = np.nanmax(np.stack(tl), axis=0) - 273.15
                diag["warm"] = np.where((t2 - 273.15 <= 0.5) & (tmax > 0), tmax, np.nan)
            if "z1000" in d and "z500" in d:
                diag["thk"] = (d["z500"] - d["z1000"]) / 10.0
            if "cape" in d:
                diag["cape"] = np.clip(d["cape"], 0, None)
            if "u500" in d and "v500" in d and np.isfinite(u10).any():
                u5, v5 = d["u500"], d["v500"]
                if rot is not None:
                    u5, v5 = ca * u5 + sa * v5, -sa * u5 + ca * v5
                diag["shear"] = np.hypot(u5 - u10, v5 - v10) * 1.94384
        except Exception as e:  # noqa: BLE001
            log(f"{model}: diagnostics failed at {h} h: {str(e)[:80]}")
        if h == hours[len(hours) // 3] and diag:
            log(f"{model}: diag check h{h} " + ", ".join(
                f"{k} p1={np.nanpercentile(v, 1):.2f} p99={np.nanpercentile(v, 99):.2f}" for k, v in diag.items()))
        if h == hours[len(hours) // 3]:
            g = d.get("gust")
            log(f"{model}: gust check h{h} " + ("missing" if g is None else
                f"p50={np.nanpercentile(g, 50) * 2.237:.0f} p99={np.nanpercentile(g, 99) * 2.237:.0f} mph"))
        # vorticity
        if "absv" in d:
            vort = d["absv"]
        elif "vo" in d:
            vort = d["vo"] + 2 * OMEGA * np.sin(np.radians(T.LAT))
        elif "u500" in d and "v500" in d:
            vort = abs_vort(d["u500"], d["v500"], T)
        else:
            vort = nan
        vort = smooth(vort, 1) * 1e5 if np.isfinite(vort).any() else nan
        # precipitation and snow over the step
        if model in ("gfs", "gefs", "aigfs", "geps", "rrfs"):
            if "tp_tot" in d:
                tot = d["tp_tot"]
                step_mm = np.clip(tot - tp_prev, 0, None)
                tp_now = tot
            elif "tp_b6" in d:
                step_mm = np.clip(d["tp_b6"], 0, None)
                tp_now = tp_prev + step_mm
            else:
                step_mm = np.zeros_like(tp_prev)
                tp_now = tp_prev
            fl = {k: d.get(k) for k in ("crain", "csnow", "cfrzr", "cicep")}
            if all(v is not None for v in fl.values()):
                pt = np.full(t2.shape, -1, np.int8)
                pt[fl["crain"] >= 0.5] = 0
                pt[fl["csnow"] >= 0.5] = 1
                pt[fl["cicep"] >= 0.5] = 2
                pt[fl["cfrzr"] >= 0.5] = 3
            else:
                pt = np.full(t2.shape, -1, np.int8)
            pt = np.where(pt < 0, temp_ptype(t2, t850), pt)
            # The type flag describes the end of the step but the precipitation covers all of it.
            # Where rain turns to snow (or back) within a step, share it out by temperature.
            snowing = pt == 1
            frac = snow_fraction(raw.get(prev_h) or {}, d, orog)
            if model == "geps":                          # the members' own snowfall
                snow_mm = np.zeros_like(tp_prev)
                if "sf_mm" in d:
                    snow_mm = np.clip(d["sf_mm"] - sf_prev_tot, 0, None)
                    sf_prev_tot = np.maximum(d["sf_mm"], sf_prev_tot)
            elif frac is None:
                snow_mm = np.where(snowing & (snowing if prev_snow is None else prev_snow), step_mm, 0.0)
            elif model == "aigfs":
                snow_mm = step_mm * frac
            else:
                changed = snowing != (snowing if prev_snow is None else prev_snow)
                snow_mm = np.where(changed, step_mm * frac, np.where(snowing, step_mm, 0.0))
            prev_snow = snowing
        elif model == "woofnam":
            out_mm = {}
            for key, src in (("tp", "tp_bucket"), ("sf", "sf_bucket")):
                cur = d.get(src)
                if cur is None:
                    out_mm[key] = np.zeros_like(tp_prev)
                    continue
                total = woof_bucket_base[key] + np.clip(cur, 0, None)
                if h % 12 == 0:
                    woof_bucket_base[key] = total.copy()
                out_mm[key] = total
            tp_now = out_mm["tp"]
            step_mm = np.clip(tp_now - tp_prev, 0, None)
            sf_tot = out_mm["sf"]
            snow_mm = np.clip(sf_tot - sf_prev_tot, 0, None)
            sf_prev_tot = sf_tot
            fl = {k: d.get(k) for k in ("crain", "csnow", "cfrzr", "cicep")}
            pt = np.full(t2.shape, -1, np.int8)
            if all(v is not None for v in fl.values()):
                pt[fl["crain"] >= 0.5] = 0
                pt[fl["csnow"] >= 0.5] = 1
                pt[fl["cicep"] >= 0.5] = 2
                pt[fl["cfrzr"] >= 0.5] = 3
            pt = np.where(pt < 0, temp_ptype(t2, t850), pt)
        else:
            tot = d.get("tp_tot")
            stot = d.get("sf_tot")
            if tot is not None:
                tp_now = tot * tp_scale
                step_mm = np.clip(tp_now - tp_prev, 0, None)
            else:
                tp_now, step_mm = tp_prev, np.zeros_like(tp_prev)
            if stot is not None:
                sf_tot = stot * sf_scale
                snow_mm = np.clip(sf_tot - sf_prev_tot, 0, None)
                sf_prev_tot = sf_tot
            else:
                snow_mm = np.zeros_like(tp_prev)
            if "ptype" in d:
                code = np.nan_to_num(d["ptype"]).astype(int)
                pt = np.full(code.shape, -1, np.int8)
                pt[code == 1] = 0
                pt[np.isin(code, (5, 6))] = 1
                pt[np.isin(code, (7, 8))] = 2
                pt[np.isin(code, (3, 4, 12))] = 3
                pt = np.where(pt < 0, temp_ptype(t2, t850), pt)
            else:
                pt = temp_ptype(t2, t850)
        tp_prev = tp_now
        ratio = kuchera([d.get(f"t{lv}", nan) for lv in TLEVS] + [np.where(np.isfinite(t2), t2, np.nan)])
        sw10 = sw10 + snow_mm / 25.4 * 10
        swku = swku + snow_mm / 25.4 * ratio
        rate = step_mm / 25.4 / dt if h > hours[0] else np.zeros_like(tp_prev)

        frames["t2"].append(encode("t2", (t2 - 273.15) * 1.8 + 32))
        frames["t850"].append(encode("t850", t850 - 273.15))
        mslp = d.get("mslp", nan)
        frames["mslp"].append(encode("mslp", smooth(mslp / 100.0, 1) if np.isfinite(mslp).any() else nan))
        z = d.get("z500", nan)
        frames["z500"].append(encode("z500", z / 10.0))
        frames["vort"].append(encode("vort", vort))
        frames["jet"].append(encode("jet", np.hypot(u250, v250) * 1.94384))
        frames["u10"].append(encode("u10", u10 * 1.94384))
        frames["v10"].append(encode("v10", v10 * 1.94384))
        frames["gust"].append(encode("gust", d.get("gust", nan) * 2.23694))
        frames["prt"].append(encode_prt(rate, pt))
        frames["snow10"].append(encode("snow10", sw10))
        frames["snowku"].append(encode("snowku", swku))
        frames["qpf"].append(encode("qpf", tp_prev / 25.4))
        for k in DIAG:
            frames[k].append(encode(k, diag.get(k, nan)))
        if "refc" in frames:
            r = d.get("refc", nan)
            frames["refc"].append(encode("refc", np.where(r < 5, np.nan, r)))
        prev_h = h

    for k in list(frames):
        if k in OPTIONAL and not any(np.any(f > 0) for f in frames[k]):
            log(f"{model}: {k} not available, left out")
            del frames[k]
    from PIL import Image
    out = OUTROOT / model / run
    out.mkdir(parents=True, exist_ok=True)
    for k, fr in frames.items():
        Image.fromarray(np.vstack(fr), mode="L").save(out / f"{k}.png", optimize=True)
    meta = {
        "model": model, "label": cfg["label"], "run": run,
        "init": init.strftime("%Y-%m-%dT%H:%MZ"), "hours": hours,
        "grid": T.meta(), "fields": {k: ENC[k] for k in frames},
        "ptype_source": {"gfs": "model precipitation-type flags", "woofnam": "model precipitation-type flags",
                         "gefs": "ensemble precipitation-type vote", "rrfs": "model precipitation-type flags",
                         "ifs": "ECMWF precipitation type", "aifs": "estimated from surface and 850 mb temperatures",
                         "aigfs": "estimated from model temperatures (AIGFS has no snow or type field)",
                         "geps": "ensemble precipitation-type vote; snowfall from the members themselves",
                         "ecens": "estimated from ensemble-mean surface and 850 mb temperatures",
                         "aifsens": "estimated from ensemble-mean surface and 850 mb temperatures"}[model],
        "credit": cfg["credit"],
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    log(f"{model}: wrote {out} ({sum(f.stat().st_size for f in out.iterdir()) / 1e6:.1f} MB)")




# ── PWA Blend: a gridded multi-model forecast ─────────────────────────────────
def load_sprite(model, run, field):
    from io import BytesIO
    from PIL import Image
    r = requests.get(f"{RAW}{model}/{run}/{field}.png?x={int(datetime.now(timezone.utc).timestamp())}", timeout=120)
    r.raise_for_status()
    return np.array(Image.open(BytesIO(r.content)).convert("L"))


def decode_arr(k, e):
    k = k.astype(np.float32)
    if e["enc"] == "lin":
        v = e["min"] + (k - 1) / 254 * (e["max"] - e["min"])
        return np.where(k == 0, np.nan, v)
    if e["enc"] == "sq":
        return e["max"] * (k / 255) ** 2
    raise ValueError


def decode_prt(k):
    e = ENC["prt"]
    lo, hi = math.log10(e["rmin"]), math.log10(e["rmax"])
    lvl = (k % 64).astype(np.float32)
    rate = np.where(k == 0, 0.0, 10 ** (lo + (lvl - 1) / 62 * (hi - lo)))
    return rate, (k // 64).astype(np.int8)


def pm_mean(stack, w=None, mean=None):
    """Probability-matched weighted mean: spatial pattern of the weighted mean, amplitudes
    from the pooled distribution of all members (keeps heavy totals from being smeared)."""
    if mean is None:
        mean = np.tensordot(w, stack, axes=1)
    pooled = np.sort(stack.ravel())[::-1]
    n = mean.size
    take = pooled[np.round(np.linspace(0, pooled.size - 1, n)).astype(int)]
    out = np.empty(n, np.float32)
    out[np.argsort(mean.ravel())[::-1]] = take
    return out.reshape(mean.shape)


def build_blend():
    T = Target(GRIDS["global"])
    bust = f"?x={int(datetime.now(timezone.utc).timestamp())}"
    idx = requests.get(RAW + "index.json" + bust, timeout=30).json().get("models", {})
    srcs = {}
    for m in ("gfs", "gefs", "ifs", "ecens", "aifs", "aifsens", "aigfs", "geps", "woofnam", "rrfs"):
        runs = idx.get(m, {}).get("runs", [])
        if runs:
            meta = requests.get(f"{RAW}{m}/{runs[0]}/meta.json{bust}", timeout=30).json()
            srcs[m] = meta
    globals_ = [m for m in ("gfs", "gefs", "ifs", "aifs") if m in srcs]
    if len(globals_) < 2:
        raise SystemExit("blend needs at least two global models")
    # blend init: the newest init shared by the global models' latest runs (or the oldest of them)
    inits = {m: datetime.strptime(srcs[m]["init"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc) for m in srcs}
    init = min(inits[m] for m in globals_)
    # a model that has already moved on to its next run joins with the run that matches
    for m in list(srcs):
        want = f"{init:%Y%m%d%H}"
        if srcs[m]["run"] != want and want in idx[m]["runs"]:
            srcs[m] = requests.get(f"{RAW}{m}/{want}/meta.json{bust}", timeout=30).json()
            inits[m] = init
    # (the other models join by valid time and never hold the blend back)
    late = ("aifsens", "ecens", "aigfs", "geps")
    srcs = {m: v for m, v in srcs.items()
            if m not in late or abs((inits[m] - init).total_seconds()) <= 12 * 3600}
    if "aifsens" in srcs:
        srcs.pop("aifs", None)      # one AIFS vote: the single run only stands in when the mean is missing
    run = f"{init:%Y%m%d%H}"
    log(f"blend: init {run} from " + ", ".join(f"{m} {srcs[m]['run']}" for m in srcs))
    if not os.environ.get("FORCE") and run in idx.get("blend", {}).get("runs", []):
        srcrun = requests.get(f"{RAW}blend/{run}/meta.json", timeout=30).json().get("sources", {})
        if srcrun == {m: srcs[m]["run"] for m in srcs}:
            log("already published with these sources")
            Path("out/SKIP").parent.mkdir(parents=True, exist_ok=True)
            Path("out/SKIP").write_text("")
            return
    # weights by forecast day and kind of field, from each model's verified record at Philadelphia
    # and the rules in blend_weights.py. Worked out here from the public log and not published
    # (see blend.py on WeatherNext).
    import blend as B
    tab = {}
    try:
        raw = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/blend-data/"
        txt = {}
        for k in ("forecasts", "obs"):
            r = requests.get(f"{raw}{k}.jsonl{bust}", timeout=60)
            r.raise_for_status()
            txt[k] = [json.loads(ln) for ln in r.text.splitlines() if ln.strip()]
        rows = list({(r["model"], r["run"], r["valid"]): r for r in txt["forecasts"]}.values())
        tab = B.skill_tables(rows, {o["date"]: o for o in txt["obs"]}, datetime.now(B.ET).date())
        # the log's "aifs" rows are verified AIFS *ensemble* forecasts, so the mean shares that record
        for (m, v, b), row in list(tab.items()):
            if m == "aifs":
                tab[("aifsens", v, b)] = row
    except Exception as e:  # noqa: BLE001
        log(f"blend: verification log unavailable, using general skill only ({str(e)[:60]})")

    def weights(models, vt, kind):
        """{model: weight} for the models that have this field at this time."""
        return B.map_weights(tab, list(models), (vt - init).total_seconds() / 3600, kind)
    # between ensemble runs (06Z, 18Z) the blend stops where the last ECMWF ensemble does
    ends = [inits[m] + timedelta(hours=srcs[m]["hours"][-1]) for m in ("ecens", "aifsens") if m in srcs]
    hours = [h for h in range(0, 241, 6) if not ends or init + timedelta(hours=h) <= max(ends)]
    valid = [init + timedelta(hours=h) for h in hours]

    # where each source has each valid time
    def frame_index(m, vt):
        h = (vt - inits[m]).total_seconds() / 3600
        hs = srcs[m]["hours"]
        return hs.index(int(h)) if h == int(h) and int(h) in hs else None

    def src_frames(m, field):
        g = srcs[m]["grid"]
        a = load_sprite(m, srcs[m]["run"], field)
        a = a.reshape(len(srcs[m]["hours"]), g["ny"], g["nx"])
        if m in REGIONAL:
            # 0.125 deg sub-grid -> sample onto the 0.25 deg blend grid where it overlaps
            out = np.zeros((a.shape[0], T.ny, T.nx), np.uint8)
            jj = np.round((g["lat1"] - T.lats) / g["step"]).astype(int)
            ii = np.round((T.lons - g["lon0"]) / g["step"]).astype(int)
            okj = (jj >= 0) & (jj < g["ny"])
            oki = (ii >= 0) & (ii < g["nx"])
            out[:, np.where(okj)[0][:, None], np.where(oki)[0][None, :]] = \
                a[:, jj[okj][:, None], ii[oki][None, :]]
            return out, (okj[:, None] & oki[None, :])
        return a, np.ones((T.ny, T.nx), bool)

    fields_lin = ["t2", "t850", "mslp", "z500", "vort", "jet", "u10", "v10", "gust"] + list(DIAG)
    frames = {k: [] for k in fields_lin + ["prt", "snow10", "snowku", "qpf"]}
    cache = {}
    for f in fields_lin + ["prt", "snow10", "snowku"]:
        for m in srcs:
            try:
                cache[(m, f)] = src_frames(m, f)
            except Exception as e:  # noqa: BLE001
                log(f"blend: {m} {f} unavailable ({str(e)[:60]})")
    qpf_tot = np.zeros((T.ny, T.nx), np.float32)
    snow_mean = {f: np.zeros_like(qpf_tot) for f in ("snow10", "snowku")}    # weighted running total
    snow_out = {f: np.zeros_like(qpf_tot) for f in snow_mean}                 # what the map shows
    snow_last = {f: {} for f in snow_mean}                                    # each model's own running total
    prev_vt = valid[0]
    for vt in valid:
        avail = {m: frame_index(m, vt) for m in srcs}
        avail = {m: i for m, i in avail.items() if i is not None}
        dt = max(1.0, (vt - prev_vt).total_seconds() / 3600)
        for f in fields_lin:
            vals, ws = [], []
            base_w = weights([m for m in avail if (m, f) in cache], vt, "temp" if f == "t2" else "other")
            for m, i in avail.items():
                if not base_w.get(m):                  # field missing, or handed off by this range
                    continue
                arr, cover = cache[(m, f)]
                v = decode_arr(arr[i], ENC[f])
                v = np.where(cover, v, np.nan)
                vals.append(v)
                ws.append(np.where(np.isfinite(v), base_w[m], 0.0))
            if not vals:
                frames[f].append(np.zeros((T.ny, T.nx), np.uint8))
                continue
            V, W = np.stack(vals), np.stack(ws)
            tot = W.sum(0)
            blended = np.where(tot > 0, np.nansum(np.nan_to_num(V) * W, 0) / np.where(tot > 0, tot, 1), np.nan)
            frames[f].append(encode(f, blended))
        # precipitation: rate (probability-matched) and type (weighted vote)
        rates, types, wl = [], [], []
        base_w = weights([m for m in avail if (m, "prt") in cache], vt, "precip")
        for m, i in avail.items():
            if not base_w.get(m):
                continue
            arr, cover = cache[(m, "prt")]
            r, t = decode_prt(arr[i])
            if m in REGIONAL and i > 0:                # 3-hourly model, 6-hour step: use both halves
                r0, t0 = decode_prt(arr[i - 1])
                t = np.where(r > 0, t, t0)
                r = (r + r0) / 2
            rates.append(np.where(cover, r, 0.0))
            types.append(np.where(cover, t, -1))
            wl.append(base_w[m] * (0.75 if m in REGIONAL else 1.0))
        if rates and vt > valid[0]:
            w = np.array(wl) / sum(wl)
            R = np.stack(rates)
            rate = pm_mean(R, w)
            Ty = np.stack(types)
            score = np.zeros((4,) + rate.shape, np.float32)
            for c in range(4):
                score[c] = np.tensordot(w, ((Ty == c) & (R > 0)).astype(np.float32), axes=1)
            ptype = np.argmax(score, 0).astype(np.int8)
            qpf_tot = qpf_tot + rate * dt
        else:
            rate = np.zeros_like(qpf_tot)
            ptype = np.zeros(qpf_tot.shape, np.int8)
        frames["prt"].append(encode_prt(rate, ptype))
        frames["qpf"].append(encode("qpf", qpf_tot))
        # snow totals: each step's new snow is added with that step's weights, so a model handing
        # off never makes the total jump; amplitudes come from the models' own running totals
        for f in snow_out:
            have = [m for m in avail if (m, f) in cache]
            sw = weights(have, vt, "snow")
            add, den = np.zeros_like(qpf_tot), np.zeros_like(qpf_tot)
            for m in have:
                arr, cover = cache[(m, f)]
                v = decode_arr(arr[avail[m]], ENC[f])
                i0 = frame_index(m, init)
                if i0:                                 # older run: drop snow that fell before the blend starts
                    v = np.clip(v - decode_arr(arr[i0], ENC[f]), 0, None)
                new = np.clip(v - snow_last[f].get(m, 0.0), 0, None)
                add = add + sw.get(m, 0.0) * new * cover
                den = den + sw.get(m, 0.0) * cover
                snow_last[f][m] = v
            snow_mean[f] = snow_mean[f] + add / np.maximum(den, 1e-6)
            pool = [v for m, v in snow_last[f].items() if m not in REGIONAL]
            if pool:
                snow_out[f] = np.maximum(snow_out[f], pm_mean(np.stack(pool), mean=snow_mean[f]))
            frames[f].append(encode(f, snow_out[f]))
        prev_vt = vt

    from PIL import Image
    for k in list(frames):
        if k in OPTIONAL and not any(np.any(f > 0) for f in frames[k]):
            del frames[k]
    out = OUTROOT / "blend" / run
    out.mkdir(parents=True, exist_ok=True)
    for k, fr in frames.items():
        Image.fromarray(np.vstack(fr), mode="L").save(out / f"{k}.png", optimize=True)
    meta = {
        "model": "blend", "label": "PWA Blend", "run": run, "init": init.strftime("%Y-%m-%dT%H:%MZ"),
        "hours": hours, "grid": T.meta(), "fields": {k: ENC[k] for k in frames},
        "sources": {m: srcs[m]["run"] for m in srcs},
        "ptype_source": "weighted vote of the member models",
        "method": ("Weighted multi-model mean for temperature, pressure, heights, vorticity and wind; "
                   "probability-matched mean for precipitation and snow so heavy amounts are not smeared; "
                   "precipitation type by weighted vote. Weights from each model's verified skill at Philadelphia "
                   "for that forecast day; snow is weighted equally until enough snow days are verified. No one "
                   "center's models can dominate, and the Canadian ensemble is not used for surface temperature. WOOF-NAM and the RRFS count fully for 48 hours and fade out by 84; the single "
                   "GFS and ECMWF runs give way to their ensembles between days 3 and 7."),
        "credit": "PWA Blend of NOAA GFS, GEFS, AIGFS and RRFS; ECMWF IFS, IFS ensemble and AIFS ensemble open data (CC BY 4.0); Canadian GEPS (data source: Environment and Climate Change Canada); and WOOF-NAM by Recast (CC BY 4.0)",
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    log(f"blend: wrote {out} ({sum(f.stat().st_size for f in out.iterdir()) / 1e6:.1f} MB)")


if __name__ == "__main__":
    if sys.argv[1] == "blend":
        build_blend()
    else:
        build(sys.argv[1])
