#!/usr/bin/env python3
"""Pattern-driver charts and a text digest for phillyweatherauthority.com.

Built for the site's pattern analysis (Pattern Shift Alert, the daily brief's
"Behind the forecast", the 10-Day Pattern Outlook): the chain from tropical
convection to the Pacific jet to the North American pattern to Philadelphia.

Outputs (out/pattern/, published to the charts-data branch):
  z500.png      AIFS-ENS mean 500 mb height anomaly, days 1-5, 6-10, 11-15
  jet.png       Pacific jet at 250 mb, days 1-5, 6-10, 11-15: forecast jet axis vs normal
  t850.png      AIFS-ENS mean 850 mb temperature anomaly over North America, days 6-10, 11-15
  indices.png   EPO, WPO, PNA, NAO: last 30 days observed + every AIFS-ENS member to day 15
  tropics.png   observed tropical OLR anomaly Hovmoller with Kelvin, equatorial Rossby and
                MJO filtered signals, and AIFS-ENS rain anomaly for weeks 1 and 2
  summary.json  every number behind the charts
  summary.md    a plain-text digest the scheduled writing tasks read

Data: ECMWF AIFS ensemble open data (control + 20 members, CC BY 4.0); NCEP/NCAR
Reanalysis 1 daily means and NOAA Interpolated OLR via NOAA PSL; GPCP monthly
precipitation climatology. Anomalies are against 1991-2020.

Index definitions (box/point approximations, standardized against 1991-2020 R1):
  EPO  minus the 500 mb anomaly averaged 55-65N, 160-125W   (ridge near Alaska = negative EPO)
  WPO  minus the 500 mb anomaly averaged 60-70N, 140E-170W  (ridge over the Bering Sea / NE Siberia = negative WPO)
  PNA  Wallace-Gutzler 4-point: 20N 160W, -45N 165W, +55N 115W, -30N 85W
  NAO  500 mb anomaly 35-45N minus 55-70N, both 70-10W       (Greenland block = negative NAO)

Run once with --climo to build data/pattern_climo.npz.
"""
import json
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from wind200_map import ECMWF, GFS, aifs_init, get, log  # noqa: E402

CLIMO = ROOT / "data" / "pattern_climo.npz"
OUT = Path("out/pattern")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/pattern/"
PSL = "https://psl.noaa.gov/thredds/dodsC/Datasets"
PSL_DL = "https://downloads.psl.noaa.gov/Datasets"
RES = 2.5
LATS = np.arange(90, -90 - RES / 2, -RES)      # 73, north to south (NCEP R1 grid)
LONS = np.arange(0, 360, RES)                   # 144
N_PF = 20
DAYS = 15
YEARS = list(range(1991, 2021))
NH = 4                                           # harmonics in the seasonal cycle fit
PHL = (39.95, 360 - 75.17)

# climatology variables: (file stem, netCDF var, level, south, north)
CVARS = {
    "z500": ("hgt", "hgt", 500, 15.0, 90.0),
    "u250": ("uwnd", "uwnd", 250, 0.0, 75.0),
    "t850": ("air", "air", 850, 10.0, 90.0),
}
OLR_S, OLR_N = -15.0, 15.0


def regrid_band(a, src_lats, src_lons, band_lats):
    """(time, lat, lon) on any regular/gaussian grid -> (time, band_lats, LONS) by nearest point."""
    iy = np.abs(src_lats[:, None] - band_lats[None, :]).argmin(axis=0)
    ix = np.abs(((src_lons[:, None] - LONS[None, :]) + 180) % 360 - 180).argmin(axis=0)
    return a[:, iy][:, :, ix]


def idx_range(idx_text, match):
    """Byte range of the field whose grib idx line contains `match`."""
    lines = idx_text.splitlines()
    for k, ln in enumerate(lines):
        if match in ln:
            off = int(ln.split(":")[1])
            end = int(lines[k + 1].split(":")[1]) - 1 if k + 1 < len(lines) else ""
            return f"bytes={off}-{end}"
    return None


def arr(v):
    """netCDF slice -> float32 array with missing values as NaN."""
    return np.ma.filled(np.ma.asarray(v).astype(np.float32), np.nan)


def lat_slice(s, n):
    return np.where((LATS >= s - 1e-6) & (LATS <= n + 1e-6))[0]


# ── seasonal-cycle harmonics ──────────────────────────────────────────────────
def design(doy):
    """doy: fractional day of year (1..366). Returns (n, 1 + 2*NH) design matrix."""
    w = 2 * np.pi * (np.asarray(doy, float) - 1) / 365.25
    cols = [np.ones_like(w)]
    for k in range(1, NH + 1):
        cols += [np.cos(k * w), np.sin(k * w)]
    return np.stack(cols, axis=1)


def fit(doy, data):
    """Least-squares harmonic fit along axis 0. data: (n, ...) -> coefs (1+2NH, ...)."""
    X = design(doy)
    flat = data.reshape(len(doy), -1)
    good = np.isfinite(flat).all(axis=1)
    coef, *_ = np.linalg.lstsq(X[good], flat[good], rcond=None)
    return coef.reshape((X.shape[1],) + data.shape[1:]).astype(np.float32)


def evaluate(coef, d):
    """Climatological value for a date (or fractional doy) from harmonic coefficients."""
    doy = d.timetuple().tm_yday if isinstance(d, (date, datetime)) else d
    x = design([doy])[0]
    return np.tensordot(x, coef, axes=(0, 0))


# ── index definitions ─────────────────────────────────────────────────────────
def _box(a, lats, s, n, w, e):
    """Area-weighted mean of a (lat, lon) anomaly over a box; lon in degrees east 0-360."""
    jj = np.where((lats >= s - 1e-6) & (lats <= n + 1e-6))[0]
    if w <= e:
        ii = np.where((LONS >= w - 1e-6) & (LONS <= e + 1e-6))[0]
    else:
        ii = np.where((LONS >= w - 1e-6) | (LONS <= e + 1e-6))[0]
    sub = a[..., jj, :][..., ii]
    wt = np.cos(np.deg2rad(lats[jj]))[:, None] * np.ones(len(ii))[None, :]
    return (sub * wt).sum(axis=(-2, -1)) / wt.sum()


def _pt(a, lats, la, lo):
    j = int(np.argmin(np.abs(lats - la)))
    i = int(np.argmin(np.abs(LONS - lo)))
    return a[..., j, i]


def raw_indices(za, lats):
    """za: (..., lat, lon) 500 mb anomaly in m on the rows `lats`. Returns dict of raw indices."""
    return {
        "EPO": -_box(za, lats, 55, 65, 200, 235),
        "WPO": -_box(za, lats, 60, 70, 140, 190),
        "PNA": 0.25 * (_pt(za, lats, 20, 200) - _pt(za, lats, 45, 195) + _pt(za, lats, 55, 245) - _pt(za, lats, 30, 275)),
        "NAO": _box(za, lats, 35, 45, 290, 350) - _box(za, lats, 55, 70, 290, 350),
    }


IDX_NOTE = {
    "EPO": "negative = ridge near Alaska, which sends Arctic air into Canada and the central/eastern U.S.",
    "WPO": "negative = ridge over the Bering Sea and far northeast Siberia, another cold-delivery pattern for North America.",
    "PNA": "positive = ridge in the West and trough in the East (colder East); negative = trough West, ridge East.",
    "NAO": "negative = blocking near Greenland (colder, stormier East Coast); positive = milder, faster flow.",
}


# ── climatology build ─────────────────────────────────────────────────────────
def _read_year(stem, var, lev, js, y):
    from netCDF4 import Dataset, num2date
    errs = []
    for attempt in range(3):
        for src in ("dap", "http"):
            try:
                if src == "dap":
                    ds = Dataset(f"{PSL}/ncep.reanalysis.dailyavgs/pressure/{stem}.{y}.nc")
                else:
                    td = tempfile.mkdtemp()
                    f = Path(td) / "x.nc"
                    with requests.get(f"{PSL_DL}/ncep.reanalysis.dailyavgs/pressure/{stem}.{y}.nc", stream=True, timeout=300) as r:
                        r.raise_for_status()
                        with open(f, "wb") as fh:
                            for c in r.iter_content(1 << 20):
                                fh.write(c)
                    ds = Dataset(f)
                with ds:
                    levs = np.asarray(ds["level"][:], float)
                    k = int(np.argmin(np.abs(levs - lev)))
                    lat = np.asarray(ds["lat"][:], float)
                    j0, j1 = int(np.argmin(np.abs(lat - LATS[js[0]]))), int(np.argmin(np.abs(lat - LATS[js[-1]])))
                    a = arr(ds[var][:, k, min(j0, j1):max(j0, j1) + 1, :])
                    if lat[0] < lat[-1]:
                        a = a[:, ::-1, :]
                    ts = num2date(ds["time"][:], ds["time"].units)
                    doy = np.array([t.timetuple().tm_yday for t in ts], float)
                return doy, a
            except Exception as e:  # noqa: BLE001
                errs.append(f"{src}: {str(e)[:120]}")
        time.sleep(15)
    raise RuntimeError(f"{stem} {y}: " + " | ".join(errs[-3:]))


def build_climo():
    from netCDF4 import Dataset, num2date
    out = {}
    for key, (stem, var, lev, s, n) in CVARS.items():
        js = lat_slice(s, n)
        log(f"{key}: reading NCEP R1 daily {stem} {lev} mb, {s}-{n}N, {YEARS[0]}-{YEARS[-1]} ...")
        with ThreadPoolExecutor(max_workers=6) as ex:
            parts = list(ex.map(lambda y: _read_year(stem, var, lev, js, y), YEARS))
        doy = np.concatenate([p[0] for p in parts])
        data = np.concatenate([p[1] for p in parts])
        log(f"  {data.shape[0]} days, shape {data.shape}")
        out[key] = fit(doy, data)
        if key == "z500":
            mean = np.einsum("tc,c...->t...", design(doy), out[key])
            idx = raw_indices(data - mean, LATS[js])
            for name, series in idx.items():
                out[f"idx_{name}_mean"] = fit(doy, series)
                resid = series - evaluate_series(out[f"idx_{name}_mean"], doy)
                out[f"idx_{name}_var"] = fit(doy, resid ** 2)
                log(f"  {name}: std {np.sqrt(np.mean(resid ** 2)):.1f} m")
        del data
    doy, olr = olr_years(YEARS)
    out["olr"] = fit(doy, olr)
    log(f"  olr {olr.shape}")
    # GPCP monthly precipitation climatology, 1991-2020 (mm/day)
    gp = None
    for name in ("gpcp/precip.mon.ltm.1991-2020.nc", "gpcp/precip.mon.ltm.nc"):
        try:
            with Dataset(f"{PSL}/{name}") as ds:
                lat = np.asarray(ds["lat"][:], float)
                lon = np.asarray(ds["lon"][:], float)
                a = arr(ds["precip"][:12])
                iy = np.abs(lat[:, None] - LATS[None, :]).argmin(axis=0)
                ix = np.abs(((lon[:, None] - LONS[None, :]) + 180) % 360 - 180).argmin(axis=0)
                gp = a[:, iy][:, :, ix]
                log(f"  gpcp from {name}")
                break
        except Exception as e:  # noqa: BLE001
            log(f"  gpcp {name}: {str(e)[:100]}")
    if gp is None:
        raise RuntimeError("GPCP climatology unavailable")
    out["gpcp"] = gp.astype(np.float32)
    CLIMO.parent.mkdir(exist_ok=True)
    np.savez_compressed(CLIMO, **out, base="1991-2020 NCEP/NCAR R1, NOAA Interpolated OLR, GPCP")
    log(f"Saved {CLIMO} ({CLIMO.stat().st_size / 1e6:.1f} MB)")


def evaluate_series(coef, doy):
    return design(doy) @ coef


def idx_std(c, name, d):
    doy = d.timetuple().tm_yday
    m = float(evaluate_series(c[f"idx_{name}_mean"], [doy])[0])
    v = float(evaluate_series(c[f"idx_{name}_var"], [doy])[0])
    return m, max(v, 1.0) ** 0.5


# ── AIFS ensemble ─────────────────────────────────────────────────────────────
def decode25(blob):
    """GRIB message on a regular global grid -> the 2.5 degree grid (exact points of 0.25)."""
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        vals = eccodes.codes_get_values(h).reshape(ny, nx)
        lat0 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
        lat1 = eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees")
        lon0 = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees")
    finally:
        eccodes.codes_release(h)
    src = np.linspace(lat0, lat1, ny)
    iy = np.abs(src[:, None] - LATS[None, :]).argmin(axis=0)
    ix = np.round(((LONS - lon0) % 360) / (360.0 / nx)).astype(int) % nx
    return vals[np.ix_(iy, ix)].astype(np.float32)


WANT = {("pl", "z", "500"), ("pl", "u", "250"), ("pl", "t", "850")}


def aifs_fetch(init):
    """Returns {param: array (member, day 1..15, lat, lon)} for z500 (m), u250, t850,
    and tp: (member, 2, lat, lon) mm/day for days 1-7 and 8-14."""
    recs = []
    steps = [24 * d for d in range(1, DAYS + 1)]
    for step in steps:
        for kind in ("cf", "pf"):
            base = f"{ECMWF}/{init:%Y%m%d}/00z/aifs-ens/0p25/enfo/{init:%Y%m%d}000000-{step}h-enfo-{kind}"
            for line in get(base + ".index").text.splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                key = (r.get("levtype"), r.get("param"), r.get("levelist", ""))
                is_tp = key[1] == "tp" and step in (168, 336)
                if key in WANT or is_tp:
                    n = int(r.get("number", 0)) if kind == "pf" else 0
                    if n <= N_PF:
                        recs.append((step, n, key[1], base + ".grib2", r))
            time.sleep(0.1)
    log(f"AIFS {init}: {len(recs)} fields to fetch")

    def one(item):
        step, n, p, url, r = item
        try:
            f = decode25(get(url, {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content)
            return step, n, p, f
        except Exception as e:  # noqa: BLE001
            log(f"  miss {step}h m{n} {p}: {str(e)[:80]}")
            return step, n, p, None

    with ThreadPoolExecutor(max_workers=10) as ex:
        res = list(ex.map(one, recs))
    got = {}
    for step, n, p, f in res:
        if f is not None:
            got.setdefault(p, {}).setdefault(n, {})[step] = f
    out = {}
    for p in ("z", "u", "t"):
        mem = [m for m in sorted(got.get(p, {})) if len(got[p][m]) == DAYS]
        out[p] = np.stack([np.stack([got[p][m][s] for s in steps]) for m in mem])
        log(f"  {p}: {len(mem)} complete members")
    tpm = [m for m in sorted(got.get("tp", {})) if len(got["tp"][m]) == 2]
    if tpm:
        w1 = np.stack([got["tp"][m][168] for m in tpm])
        w2 = np.stack([got["tp"][m][336] - got["tp"][m][168] for m in tpm])
        scale = 1.0 if np.nanmean(w1) > 1 else 1000.0              # AIFS tp may come in m or kg/m2 (mm)
        out["tp"] = np.stack([w1, w2], axis=1) * scale / 7.0       # accumulated over 7 days -> mm/day
        log(f"  tp week 1 global mean {np.nanmean(w1) * scale / 7:.2f} mm/day (scale {scale})")
        log(f"  tp: {len(tpm)} members")
    if min(out[p].shape[0] for p in ("z", "u", "t")) < 10:
        raise RuntimeError("too few complete AIFS members")
    out["z"] = out["z"] / 9.80665
    return out


GEFS_S3 = "https://noaa-gefs-pds.s3.amazonaws.com"


def gefs_z500(jz):
    """GEFS (control + 30 members) 500 mb heights valid 00Z days 1-15, on the 2.5 grid rows jz.
    Returns (init date, array member x day x lat x lon) or (None, None)."""
    today = datetime.now(timezone.utc).date()
    init = None
    for back in range(3):
        d = today - timedelta(days=back)
        try:
            if ":HGT:500 mb:" in get(f"{GEFS_S3}/gefs.{d:%Y%m%d}/00/atmos/pgrb2ap5/gec00.t00z.pgrb2a.0p50.f360.idx", tries=2).text:
                init = d
                break
        except Exception:  # noqa: BLE001
            pass
    if init is None:
        return None, None
    names = ["gec00"] + [f"gep{n:02d}" for n in range(1, 31)]

    def one(item):
        m, day = item
        base = f"{GEFS_S3}/gefs.{init:%Y%m%d}/00/atmos/pgrb2ap5/{m}.t00z.pgrb2a.0p50.f{24 * day:03d}"
        try:
            rng = idx_range(get(base + ".idx", tries=3).text, ":HGT:500 mb:")
            return m, day, decode25(get(base, {"Range": rng}, tries=3).content)[jz]
        except Exception:  # noqa: BLE001
            return m, day, None

    with ThreadPoolExecutor(max_workers=16) as ex:
        res = list(ex.map(one, [(m, d) for m in names for d in range(1, DAYS + 1)]))
    got = {}
    for m, d, f in res:
        if f is not None:
            got.setdefault(m, {})[d] = f
    mem = [np.stack([g[d] for d in range(1, DAYS + 1)]) for g in got.values() if len(g) == DAYS]
    log(f"GEFS z500: {len(mem)} complete members (run {init})")
    if len(mem) < 15:
        return None, None
    return init, np.stack(mem)


# ── observed ──────────────────────────────────────────────────────────────────
def r1_recent(stem, var, lev, js, ndays):
    """Last `ndays` of NCEP R1 daily means (this year's file, plus last year's if needed)."""
    from netCDF4 import Dataset, num2date
    today = datetime.now(timezone.utc).date()
    rows, dates = [], []
    for y in (today.year - 1, today.year):
        try:
            with Dataset(f"{PSL}/ncep.reanalysis.dailyavgs/pressure/{stem}.{y}.nc") as ds:
                ts = num2date(ds["time"][:], ds["time"].units)
                ds_dates = [date(t.year, t.month, t.day) for t in ts]
                keep = [i for i, d in enumerate(ds_dates) if (today - d).days <= ndays]
                if not keep:
                    continue
                levs = np.asarray(ds["level"][:], float)
                k = int(np.argmin(np.abs(levs - lev)))
                lat = np.asarray(ds["lat"][:], float)
                j0, j1 = int(np.argmin(np.abs(lat - LATS[js[0]]))), int(np.argmin(np.abs(lat - LATS[js[-1]])))
                a = arr(ds[var][keep[0]:keep[-1] + 1, k, min(j0, j1):max(j0, j1) + 1, :])
                if lat[0] < lat[-1]:
                    a = a[:, ::-1, :]
                rows.append(a)
                dates += ds_dates[keep[0]:keep[-1] + 1]
        except Exception as e:  # noqa: BLE001
            log(f"  R1 {stem} {y}: {str(e)[:100]}")
    if not rows:
        return [], None
    return dates, np.concatenate(rows)


def _read_olr_year(y):
    """One year of NCEP R1 daily OLR (ulwrf at the top of the atmosphere), 15S-15N,
    regridded to the 2.5 degree band. R1 updates daily, unlike the interpolated OLR
    dataset, which ended in 2022."""
    from netCDF4 import Dataset, num2date
    errs = []
    for attempt in range(3):
        try:
            with Dataset(f"{PSL}/ncep.reanalysis.dailyavgs/other_gauss/ulwrf.ntat.gauss.{y}.nc") as ds:
                lat = np.asarray(ds["lat"][:], float)
                lon = np.asarray(ds["lon"][:], float) % 360
                jj = np.where((lat >= OLR_S - 2) & (lat <= OLR_N + 2))[0]
                a = arr(ds["ulwrf"][:, jj[0]:jj[-1] + 1, :])
                ts = num2date(ds["time"][:], ds["time"].units)
            band = LATS[lat_slice(OLR_S, OLR_N)]
            a = regrid_band(a, lat[jj[0]:jj[-1] + 1], lon, band)
            return [date(t.year, t.month, t.day) for t in ts], a
        except Exception as e:  # noqa: BLE001
            errs.append(str(e)[:120])
            time.sleep(10)
    raise RuntimeError(f"R1 ulwrf {y}: " + " | ".join(errs))


def olr_years(years):
    log(f"olr: reading NCEP R1 daily OLR (ulwrf), 15S-15N, {years[0]}-{years[-1]} ...")
    parts = []
    for y in years:                      # serial: parallel DAP reads can crash the netCDF library
        parts.append(_read_olr_year(y))
    doy = np.concatenate([[d.timetuple().tm_yday for d in p[0]] for p in parts]).astype(float)
    return doy, np.concatenate([p[1] for p in parts])


def gfs_z500_recent(js, ndays=32):
    """Daily-mean (00Z and 12Z) GFS analysis 500 mb heights on the 2.5 grid, last ndays."""
    today = datetime.now(timezone.utc).date()
    days = [today - timedelta(days=k) for k in range(ndays, 0, -1)]

    def one(d):
        vals = []
        for hh in (0, 12):
            try:
                base = f"{GFS}/gfs.{d:%Y%m%d}/{hh:02d}/atmos/gfs.t{hh:02d}z.pgrb2.0p25.f000"
                rng = idx_range(get(base + ".idx").text, ":HGT:500 mb:")
                if rng:
                    vals.append(decode25(get(base, {"Range": rng}).content))
            except Exception as e:  # noqa: BLE001
                log(f"  gfs z500 {d} {hh:02d}Z: {str(e)[:60]}")
        return (d, np.mean(vals, axis=0)[js]) if vals else None

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = [r for r in ex.map(one, days) if r]
    if not res:
        return [], None
    return [r[0] for r in res], np.stack([r[1] for r in res])


CDR_CAT = "https://www.ncei.noaa.gov/thredds/catalog/cdr/olr-daily/catalog.html"
CDR_DAP = "https://www.ncei.noaa.gov/thredds/dodsC/cdr/olr-daily/"


def olr_recent_cdr(ndays=760):
    """NOAA Climate Data Record daily OLR (1 degree, updated daily with a preliminary file
    for the current year), the standard source for real-time MJO and Kelvin wave monitoring."""
    import re
    from netCDF4 import Dataset, num2date
    listing = get(CDR_CAT, timeout=60).text
    files = sorted(set(re.findall(r"(olr-daily_[A-Za-z0-9_.-]+?\.nc)", listing)))
    log(f"  CDR catalog: {len(files)} files, newest {files[-1] if files else None}")
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=ndays + 5)
    want = []
    for f in files:
        m = re.search(r"_(\d{8})_(\d{8})", f)
        if not m:
            continue
        a = datetime.strptime(m.group(1), "%Y%m%d").date()
        b = datetime.strptime(m.group(2), "%Y%m%d").date()
        if b >= start:
            want.append((a, b, f))
    # for overlapping ranges prefer final files over preliminary ones, then the newest end date
    want.sort(key=lambda t: (t[0], "preliminary" not in t[2], t[1]))
    by_start = {}
    for a, b, f in want:
        by_start[a.year] = (a, b, f)
    band = LATS[lat_slice(OLR_S, OLR_N)]
    out = {}
    for yr in sorted(by_start):
        a, b, f = by_start[yr]
        log(f"  CDR OLR {f}")
        with Dataset(CDR_DAP + f) as ds:
            lat = np.asarray(ds["lat"][:], float)
            lon = np.asarray(ds["lon"][:], float) % 360
            jj = np.where((lat >= OLR_S - 1.5) & (lat <= OLR_N + 1.5))[0]
            arr_ = arr(ds["olr"][:, jj.min():jj.max() + 1, :])
            ts = num2date(ds["time"][:], ds["time"].units)
        arr_ = regrid_band(arr_, lat[jj.min():jj.max() + 1], lon, band)
        for t, row in zip(ts, arr_):
            out[date(t.year, t.month, t.day)] = row
    days = sorted(d for d in out if d >= start)
    if not days:
        return [], None
    a = np.stack([out[d] for d in days])
    good = np.isfinite(a).all(axis=(1, 2)) & (np.abs(a).max(axis=(1, 2)) < 1000)
    return [d for d, g in zip(days, good) if g], a[good]


def olr_gfs(ndays=760):
    """Daily-mean top-of-atmosphere OLR from the GFS: the 0-6 hour average (f006) from the
    00, 06, 12 and 18Z cycles of each day, 1 degree, on AWS. The band history is cached on the
    charts-data branch (pattern/olr_band.npz), so each run only adds the newest days."""
    import io
    band = LATS[lat_slice(OLR_S, OLR_N)]
    src_lats = np.arange(90, -90.5, -1.0)
    src_lons = np.arange(0, 360, 1.0)
    cache = {}
    try:
        z = np.load(io.BytesIO(requests.get(RAW + "olr_band.npz", timeout=60).content))
        for k, row in zip(z["dates"], z["olr"]):
            cache[date(int(k) // 10000, int(k) // 100 % 100, int(k) % 100)] = row.astype(np.float32)
        log(f"  OLR cache: {len(cache)} days, last {max(cache) if cache else None}")
    except Exception as e:  # noqa: BLE001
        log(f"  OLR cache unavailable ({str(e)[:60]}); backfilling")
    today = datetime.now(timezone.utc).date()
    need = [today - timedelta(days=k) for k in range(ndays, 0, -1)]
    todo = [d for d in need if d not in cache]
    log(f"  OLR: fetching {len(todo)} days from GFS")

    def one(d):
        vals = []
        for hh in (0, 6, 12, 18):
            try:
                base = f"{GFS}/gfs.{d:%Y%m%d}/{hh:02d}/atmos/gfs.t{hh:02d}z.pgrb2.1p00.f006"
                rng = idx_range(get(base + ".idx", tries=2).text, ":ULWRF:top of atmosphere:")
                if not rng:
                    continue
                import eccodes
                h = eccodes.codes_new_from_message(get(base, {"Range": rng}, tries=2).content)
                try:
                    v = eccodes.codes_get_values(h).reshape(eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni"))
                finally:
                    eccodes.codes_release(h)
                vals.append(regrid_band(v[None], src_lats, src_lons, band)[0])
            except Exception:  # noqa: BLE001
                pass
        return d, (np.mean(vals, axis=0).astype(np.float32) if len(vals) >= 3 else None)

    with ThreadPoolExecutor(max_workers=16) as ex:
        for d, row in ex.map(one, todo):
            if row is not None:
                cache[d] = row
    days = [d for d in need if d in cache]
    log(f"  OLR: {len(days)} of {len(need)} days available")
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "olr_band.npz", dates=np.array([int(f"{d:%Y%m%d}") for d in days]),
                        olr=np.stack([cache[d] for d in days]).astype(np.float16))
    return days, np.stack([cache[d] for d in days])


def olr_recent(ndays=760):
    try:
        d, a = olr_gfs(ndays)
        if len(d) > 365 and (datetime.now(timezone.utc).date() - d[-1]).days <= 4:
            return d, a, "GFS outgoing longwave radiation"
        log(f"  GFS OLR too short ({len(d)} days); trying NCEP R1")
    except Exception as e:  # noqa: BLE001
        log(f"  GFS OLR failed: {str(e)[:120]}")
    d, a = olr_recent_r1(ndays)
    return d, a, "NCEP R1 OLR"


def olr_recent_r1(ndays=760):
    y = datetime.now(timezone.utc).date().year
    dates, a = [], []
    for yy in range(y - (ndays // 365 + 1), y + 1):
        try:
            d2, a2 = _read_olr_year(yy)
            dates += d2
            a.append(a2)
        except Exception as e:  # noqa: BLE001
            log(f"  olr {yy}: {str(e)[:80]}")
    if not dates:
        return [], None
    a = np.concatenate(a)[-ndays:]
    dates = dates[-ndays:]
    good = np.isfinite(a).all(axis=(1, 2)) & (np.abs(a).max(axis=(1, 2)) < 1000)
    return [d for d, g in zip(dates, good) if g], a[good]


# ── Wheeler-Kiladis wavenumber-frequency filtering ────────────────────────────
G, A_E, OMEGA = 9.81, 6.371e6, 7.292e-5
BETA = 2 * OMEGA / A_E


def _kelvin_f(s, h):
    return np.sqrt(G * h) * s / A_E / (2 * np.pi) * 86400.0


def _er_f(s, h):
    c = np.sqrt(G * h)
    k = s / A_E
    w = -BETA * k / (k ** 2 + 3 * BETA / c)
    return w / (2 * np.pi) * 86400.0


def wk_filter(x, wave):
    """x: (time, lon) daily anomalies. Returns the filtered (time, lon) series.
    Kelvin: east, k 1-14, 2.5-20 days, h 8-90 m.  ER (n=1): west, k 1-10, 9.7-48 days, h 8-90 m.
    MJO: east, k 1-5, 30-96 days."""
    nt, nx = x.shape
    F = np.fft.fft2(x)
    f = np.fft.fftfreq(nt)[:, None] * np.ones(nx)[None, :]          # cycles/day
    k = np.fft.fftfreq(nx)[None, :] * nx * np.ones(nt)[:, None]      # integer wavenumber
    af = np.abs(f)
    s = -k * np.sign(f)                                              # positive = eastward
    if wave == "kelvin":
        m = (s >= 1) & (s <= 14) & (af >= 1 / 20) & (af <= 1 / 2.5) & (af >= _kelvin_f(s, 8)) & (af <= _kelvin_f(s, 90))
    elif wave == "er":
        with np.errstate(divide="ignore", invalid="ignore"):
            lo, hi = _er_f(s, 8), _er_f(s, 90)
        m = (s <= -1) & (s >= -10) & (af >= 1 / 48) & (af <= 1 / 9.7) & (af >= lo) & (af <= hi)
    else:
        m = (s >= 1) & (s <= 5) & (af >= 1 / 96) & (af <= 1 / 30)
    return np.real(np.fft.ifft2(np.where(m, F, 0)))


def tropical_waves(c):
    """Observed OLR anomalies with filtered waves, averaged 7.5S-7.5N."""
    dates, olr, src = olr_recent()
    if not dates:
        return None
    clim = np.stack([evaluate(c["olr"], d) for d in dates])
    anom = olr - clim
    # the observed source and the climatology come from different datasets: remove the
    # long-term offset at each grid point so only the day-to-day anomaly remains
    anom = anom - anom.mean(axis=0, keepdims=True)
    lat = LATS[lat_slice(OLR_S, OLR_N)]
    band = np.where(np.abs(lat) <= 7.5 + 1e-6)[0]
    wt = np.cos(np.deg2rad(lat[band]))
    eq = (anom[:, band, :] * wt[None, :, None]).sum(axis=1) / wt.sum()
    pad = 90                                                        # zeros after the last day
    nt = len(dates)
    taper = np.ones(nt)
    nt_t = 60
    taper[:nt_t] = 0.5 * (1 - np.cos(np.pi * np.arange(nt_t) / nt_t))
    x = np.concatenate([(eq - eq.mean(axis=0)) * taper[:, None], np.zeros((pad, eq.shape[1]))])
    filt = {w: wk_filter(x, w)[:nt] for w in ("kelvin", "er", "mjo")}
    return {"dates": dates, "eq": eq, "source": src, **filt}


def wave_digest(tw):
    """Where each filtered signal is most convective (most negative OLR) now, and drift."""
    out = {"last_obs": tw["dates"][-1].isoformat(), "source": tw.get("source", "")}
    for w, name in (("kelvin", "Kelvin wave (CCKW)"), ("er", "Equatorial Rossby wave"), ("mjo", "MJO")):
        a = tw[w]
        now = a[-1]
        i = int(np.argmin(now))
        prev = a[-4]
        # follow the same feature: look for its earlier position within 60 degrees of today's
        near = np.abs(((LONS - LONS[i]) + 180) % 360 - 180) <= 60
        ip = int(np.argmin(np.where(near, prev, np.inf)))
        drift = ((LONS[i] - LONS[ip] + 180) % 360) - 180
        out[w] = {"name": name, "lon": float(LONS[i]), "where": lon_name(LONS[i]), "amp": round(float(now[i]), 1),
                  "drift_3d_deg": float(drift), "active": bool(now[i] < {"kelvin": -8, "er": -6, "mjo": -6}[w])}
    raw = tw["eq"][-7:].mean(axis=0)
    regions = {"Indian Ocean (60-90E)": (60, 90), "Maritime Continent (100-140E)": (100, 140),
               "West Pacific (140-180E)": (140, 180), "Central Pacific (180-150W)": (180, 210),
               "East Pacific (150-100W)": (210, 260)}
    out["olr_last7"] = {k: round(float(raw[(LONS >= a) & (LONS <= b)].mean()), 1) for k, (a, b) in regions.items()}
    return out


def lon_name(lo):
    lo = lo % 360
    for a, b, n in ((40, 100, "Indian Ocean"), (100, 145, "Maritime Continent"), (145, 180, "West Pacific"),
                    (180, 215, "Central Pacific"), (215, 280, "East Pacific"), (280, 330, "South America/Atlantic"),
                    (330, 360, "Atlantic/Africa"), (0, 40, "Africa")):
        if a <= lo < b:
            break
    else:
        n = "?"
    return f"{n} ({fmt_lon(lo)})"


def fmt_lon(lo):
    lo = lo % 360
    return f"{lo:.0f}E" if lo <= 180 else f"{360 - lo:.0f}W"


# ── jet diagnostics ───────────────────────────────────────────────────────────
JLATS = LATS[lat_slice(*CVARS["u250"][3:])]


def jet_axis(u, lon_lo=120, lon_hi=230, floor=30.0, max_step=5.0):
    """Jet axis traced as one continuous line through the Pacific sector.
    Starts at the strongest wind, then steps east and west following the nearest wind
    maximum within max_step degrees of latitude of the previous point, so the line cannot
    jump to a separate branch (e.g. the subtropical jet over Mexico). The trace stops
    where the tracked core drops below `floor` m/s. Latitudes are refined between grid
    rows with a parabolic fit and lightly smoothed so the line follows the jet smoothly.
    Returns (lons, axis_lat with NaN where no jet, max wind 15-65N at each longitude)."""
    ii = np.where((LONS >= lon_lo) & (LONS <= lon_hi))[0]
    jj = np.where((JLATS >= 15) & (JLATS <= 65))[0]
    lats = JLATS[jj].astype(float)
    sub = u[jj][:, ii].astype(float)
    spd = sub.max(axis=0)
    n = sub.shape[1]
    dlat = abs(lats[1] - lats[0])
    win = max(1, int(round(max_step / dlat)))
    out = np.full(n, np.nan)

    def refine(col, j):
        if 0 < j < len(lats) - 1:
            a, b, c = col[j - 1], col[j], col[j + 1]
            den = a - 2 * b + c
            if den < 0:
                return lats[j] + float(np.clip(0.5 * (a - c) / den, -0.5, 0.5)) * (lats[1] - lats[0])
        return lats[j]

    i0 = int(np.argmax(spd))
    if spd[i0] < floor:
        return LONS[ii], out, spd
    j0 = int(np.argmax(sub[:, i0]))
    out[i0] = refine(sub[:, i0], j0)
    for step in (1, -1):
        j = j0
        i = i0 + step
        while 0 <= i < n:
            lo_j, hi_j = max(0, j - win), min(len(lats), j + win + 1)
            seg = sub[lo_j:hi_j, i]
            jn = lo_j + int(np.argmax(seg))
            if sub[jn, i] < floor:
                break
            out[i] = refine(sub[:, i], jn)
            j = jn
            i += step
    # light 3-point smoothing along the traced segment only
    ok = ~np.isnan(out)
    sm = out.copy()
    for k in np.where(ok)[0]:
        nb = [out[m] for m in (k - 1, k, k + 1) if 0 <= m < n and ok[m]]
        sm[k] = float(np.mean(nb))
    return LONS[ii], sm, spd


def jet_metrics(u_fc, u_cl):
    lo, lat_f, spd_f = jet_axis(u_fc)
    _, lat_c, spd_c = jet_axis(u_cl)
    w = lambda a, b: (lo >= a) & (lo <= b)                                          # noqa: E731

    def m(x):  # mean latitude of the traced axis, None where the jet does not reach
        x = x[~np.isnan(x)]
        return round(float(x.mean()), 1) if x.size else None
    ext = (lo >= 160) & (lo <= 220)
    # how far east the jet core (u >= 60 m/s) reaches
    core = lo[spd_f >= 60]
    return {
        "axis_lat_west_pac_fc": m(lat_f[w(130, 170)]), "axis_lat_west_pac_normal": m(lat_c[w(130, 170)]),
        "axis_lat_east_pac_fc": m(lat_f[w(180, 225)]), "axis_lat_east_pac_normal": m(lat_c[w(180, 225)]),
        "core_speed_fc": round(float(spd_f.max()), 1), "core_speed_normal": round(float(spd_c.max()), 1),
        "speed_160E_140W_fc": round(float(spd_f[ext].mean()), 1), "speed_160E_140W_normal": round(float(spd_c[ext].mean()), 1),
        "core_60ms_east_end": (fmt_lon(float(core.max())) if core.size else "none"),
    }


# ── charts ────────────────────────────────────────────────────────────────────
CREDIT = ("Philadelphia Weather Authority  |  Forecast: contains modified ECMWF AIFS-ENS data (CC BY 4.0). "
          "Normals: 1991-2020 NCEP/NCAR Reanalysis (NOAA PSL).")


def _mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def cyc(a):
    return np.concatenate([a, a[..., :1]], axis=-1)


LONC = np.append(LONS, 360)


def _coast(ax, color="#333"):
    if not os.environ.get("NO_COAST"):
        import cartopy.feature as cfeature
        ax.coastlines(linewidth=0.6, color=color)
        ax.add_feature(cfeature.BORDERS, linewidth=0.3, edgecolor=color)
        ax.add_feature(cfeature.STATES.with_scale("110m"), linewidth=0.2, edgecolor="#777")


def plot_z500(zbar, zanom, init, windows, path):
    plt = _mpl()
    import cartopy.crs as ccrs
    lat = LATS[lat_slice(*CVARS["z500"][3:])]
    proj = ccrs.PlateCarree(central_longitude=-130)
    fig = plt.figure(figsize=(12, 13.2), dpi=100)
    lev = np.arange(-300, 301, 30)
    for k, (lab, d0, d1) in enumerate(windows):
        ax = fig.add_axes([0.04, 0.645 - 0.3 * k, 0.86, 0.27], projection=proj)
        ax.set_extent([-235, -25, 15, 80], ccrs.PlateCarree())
        cf = ax.contourf(LONC, lat, cyc(zanom[k]), levels=lev, cmap="RdBu_r", extend="both", transform=ccrs.PlateCarree())
        cs = ax.contour(LONC, lat, cyc(zbar[k]) / 10, levels=np.arange(480, 600, 6), colors="k", linewidths=0.6, transform=ccrs.PlateCarree())
        ax.clabel(cs, fmt="%d", fontsize=7)
        _coast(ax)
        ax.plot(PHL[1], PHL[0], marker="*", ms=12, mfc="#ffd400", mec="#111", transform=ccrs.PlateCarree())
        ax.set_title(f"{lab}: {d0:%a %b} {d0.day} - {d1:%a %b} {d1.day}", fontsize=12, loc="left")
    cax = fig.add_axes([0.92, 0.1, 0.015, 0.78])
    cb = fig.colorbar(cf, cax=cax)
    cb.set_label("500 mb height anomaly (m)", fontsize=10)
    fig.text(0.47, 0.968, "500 mb pattern: AIFS ensemble mean", ha="center", fontsize=15, weight="bold")
    fig.text(0.47, 0.946, f"Run {init:%b} {init.day} 00Z. Red = ridge (warm, dry), blue = trough (cool, stormy). Lines: heights (dam).",
             ha="center", fontsize=10.5, color="#333")
    fig.text(0.04, 0.012, CREDIT, fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)


def plot_jet(ubar, ucl, init, windows, path):
    plt = _mpl()
    import cartopy.crs as ccrs
    proj = ccrs.PlateCarree(central_longitude=180)
    fig = plt.figure(figsize=(12, 11.6), dpi=100)
    lev = np.arange(30, 95, 5)
    for k, (lab, d0, d1) in enumerate(windows):
        ax = fig.add_axes([0.05, 0.66 - 0.3 * k, 0.84, 0.27], projection=proj)
        ax.set_extent([100, 250, 5, 70], ccrs.PlateCarree())
        cf = ax.contourf(LONC, JLATS, cyc(ubar[k]), levels=lev, cmap="YlGnBu", extend="max", transform=ccrs.PlateCarree())
        an = ubar[k] - ucl[k]
        ax.contour(LONC, JLATS, cyc(an), levels=[-20, -10], colors="#b45309", linewidths=0.9, linestyles="--", transform=ccrs.PlateCarree())
        ax.contour(LONC, JLATS, cyc(an), levels=[10, 20], colors="#7c3aed", linewidths=0.9, transform=ccrs.PlateCarree())
        lo, la_f, _ = jet_axis(ubar[k], 100, 250)
        _, la_c, _ = jet_axis(ucl[k], 100, 250)
        ax.plot(lo, la_c, color="#111", lw=2.2, ls=(0, (4, 2)), transform=ccrs.PlateCarree(), label="Normal jet axis")
        ax.plot(lo, la_f, color="#dc2626", lw=2.4, transform=ccrs.PlateCarree(), label="Forecast jet axis")
        _coast(ax)
        ax.set_title(f"{lab}: {d0:%a %b} {d0.day} - {d1:%a %b} {d1.day}", fontsize=12, loc="left")
        if k == 0:
            ax.legend(loc="lower left", fontsize=9, framealpha=0.85)
    cax = fig.add_axes([0.91, 0.1, 0.015, 0.78])
    cb = fig.colorbar(cf, cax=cax)
    cb.set_label("250 mb west-to-east wind (m/s)", fontsize=10)
    fig.text(0.47, 0.975, "The Pacific jet: where it is vs where it normally is", ha="center", fontsize=15, weight="bold")
    fig.text(0.47, 0.955, f"AIFS ensemble mean, run {init:%b} {init.day} 00Z. Purple: 10+ m/s faster than normal; "
             "orange dashed: 10+ m/s slower.", ha="center", fontsize=10.5, color="#333")
    fig.text(0.05, 0.012, CREDIT, fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)


def plot_t850(tanom_f, init, windows, frac_cold, path):
    plt = _mpl()
    import cartopy.crs as ccrs
    lat = LATS[lat_slice(*CVARS["t850"][3:])]
    proj = ccrs.LambertConformal(central_longitude=-95, central_latitude=45, standard_parallels=(33, 60), cutoff=15)
    fig = plt.figure(figsize=(12, 6.6), dpi=100)
    lev = np.arange(-27, 28, 3)
    for k, (lab, d0, d1) in enumerate(windows):
        ax = fig.add_axes([0.02 + 0.455 * k, 0.12, 0.44, 0.74], projection=proj)
        ax.set_extent([-135, -55, 22, 70], ccrs.PlateCarree())
        cf = ax.contourf(LONC, lat, cyc(tanom_f[k]), levels=lev, cmap="RdBu_r", extend="both", transform=ccrs.PlateCarree())
        _coast(ax)
        ax.plot(PHL[1], PHL[0], marker="*", ms=12, mfc="#ffd400", mec="#111", transform=ccrs.PlateCarree())
        ax.set_title(f"{lab}: {d0:%b} {d0.day} - {d1:%b} {d1.day}\n{frac_cold[k]} of members colder than normal at Philadelphia",
                     fontsize=11, loc="left")
    cax = fig.add_axes([0.925, 0.14, 0.015, 0.7])
    cb = fig.colorbar(cf, cax=cax)
    cb.set_label("850 mb temperature anomaly (°F)", fontsize=10)
    fig.text(0.47, 0.955, "Where the cold air goes: 850 mb temperature vs normal", ha="center", fontsize=15, weight="bold")
    fig.text(0.47, 0.915, f"AIFS ensemble mean, run {init:%b} {init.day} 00Z. 850 mb is about 5,000 feet up, above the daily noise near the ground.",
             ha="center", fontsize=10.5, color="#333")
    fig.text(0.02, 0.02, CREDIT, fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)


def plot_indices(obs, fc, init, path, gfc=None, g_init=None):
    plt = _mpl()
    import matplotlib.dates as mdates
    fig, axs = plt.subplots(2, 2, figsize=(12, 8.4), dpi=100)
    fig.subplots_adjust(left=0.07, right=0.98, top=0.88, bottom=0.12, hspace=0.38, wspace=0.18)
    fdays = [init + timedelta(days=d) for d in range(1, DAYS + 1)]
    for ax, name in zip(axs.ravel(), ("EPO", "WPO", "PNA", "NAO")):
        ax.axhspan(-0.5, 0.5, color="#f3f4f6", lw=0)
        ax.axhline(0, color="#6b7280", lw=0.8)
        if obs.get("dates"):
            ax.plot(obs["dates"], obs[name], color="#111827", lw=2.0, label="Observed (GFS analyses)")
        m = fc[name]
        for row in m:
            ax.plot(fdays, row, color="#60a5fa", lw=0.6, alpha=0.7)
        if gfc and name in gfc:
            gd = [g_init + timedelta(days=d) for d in range(1, DAYS + 1)]
            for row in gfc[name]:
                ax.plot(gd, row, color="#fdba74", lw=0.5, alpha=0.55)
        ax.plot(fdays, m.mean(axis=0), color="#dc2626", lw=2.4, label="AIFS-ENS mean")
        ax.plot([], [], color="#60a5fa", lw=0.8, label=f"AIFS members ({len(m)})")
        if gfc and name in gfc:
            ax.plot(gd, gfc[name].mean(axis=0), color="#c2410c", lw=2.4, ls="--", label="GEFS mean")
            ax.plot([], [], color="#fdba74", lw=0.8, label=f"GEFS members ({len(gfc[name])})")
        ax.axvline(init, color="#9ca3af", lw=0.8, ls=":")
        ax.set_title(name, fontsize=13, weight="bold", loc="left")
        neg = int((m[:, -5:].mean(axis=1) < 0).sum())
        txt = f"Days 11-15 negative: AIFS {neg}/{len(m)}"
        if gfc and name in gfc:
            txt += f", GEFS {int((gfc[name][:, -5:].mean(axis=1) < 0).sum())}/{len(gfc[name])}"
        ax.text(0.99, 0.95, txt, transform=ax.transAxes, ha="right", va="top", fontsize=9, color="#333")
        ax.set_ylim(-4, 4)
        ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
        ax.tick_params(labelsize=9)
        ax.grid(alpha=0.25)
    axs[0, 0].legend(loc="lower left", fontsize=8.5, framealpha=0.9)
    fig.text(0.5, 0.955, "Teleconnections: last 30 days and the AIFS and GEFS ensembles to day 15", ha="center", fontsize=15, weight="bold")
    fig.text(0.5, 0.92, "Standardized vs 1991-2020. Cold for the East: negative EPO, negative WPO, positive PNA, negative NAO.",
             ha="center", fontsize=10.5, color="#333")
    fig.text(0.07, 0.03, CREDIT.replace("Forecast:", "Forecasts: NOAA GEFS;") + "\nBox/point index definitions by Philadelphia Weather Authority; values track but do not exactly match CPC's.",
             fontsize=8.3, color="#555")
    fig.savefig(path)
    plt.close(fig)


def plot_tropics(tw, tp_anom, init, path):
    plt = _mpl()
    import cartopy.crs as ccrs
    import matplotlib.dates as mdates
    fig = plt.figure(figsize=(12, 14), dpi=100)
    # Hovmoller, last 90 days
    if tw is not None:
        ax = fig.add_axes([0.08, 0.5, 0.84, 0.42])
        n = 90
        d = tw["dates"][-n:]
        dn = mdates.date2num(d)
        cf = ax.contourf(LONS, dn, tw["eq"][-n:], levels=np.arange(-60, 61, 10), cmap="BrBG_r", extend="both")
        ax.contour(LONS, dn, tw["kelvin"][-n:], levels=[-24, -16, -8], colors="#1d4ed8", linewidths=1.1)
        ax.contour(LONS, dn, tw["er"][-n:], levels=[-15, -10, -6], colors="#15803d", linewidths=1.1, linestyles="--")
        ax.contour(LONS, dn, tw["mjo"][-n:], levels=[-15, -10, -6], colors="#111", linewidths=1.6)
        ax.yaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO, interval=2))
        ax.yaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
        ax.set_xticks([0, 60, 120, 180, 240, 300])
        ax.set_xticklabels(["0", "60E", "120E", "180", "120W", "60W"])
        for lo, lab in ((75, "Indian\nOcean"), (120, "Maritime\nContinent"), (160, "West\nPacific")):
            ax.text(lo, dn[-1] + 1.5, lab, ha="center", va="bottom", fontsize=8.5, color="#333")
        ax.set_ylim(dn[0], dn[-1] + 9)
        ax.grid(alpha=0.25)
        cb = fig.colorbar(cf, ax=ax, orientation="vertical", fraction=0.025, pad=0.01)
        cb.set_label("OLR anomaly (W/m²); green = more thunderstorms, brown = fewer", fontsize=9.5)
        ax.set_title(f"Observed: tropical thunderstorm activity along the equator (7.5S-7.5N), through {d[-1]:%b} {d[-1].day}", fontsize=12, loc="left")
        ax.plot([], [], color="#1d4ed8", lw=1.2, label="Kelvin waves (CCKW)")
        ax.plot([], [], color="#15803d", lw=1.2, ls="--", label="Equatorial Rossby waves")
        ax.plot([], [], color="#111", lw=1.7, label="MJO")
        ax.legend(loc="lower left", fontsize=9, framealpha=0.9, ncol=3)
    # AIFS rain anomaly weeks 1 and 2
    if tp_anom is not None:
        lat = LATS
        for k, lab in enumerate(("Week 1", "Week 2")):
            ax = fig.add_axes([0.05, 0.27 - 0.185 * k, 0.9, 0.16], projection=ccrs.PlateCarree(central_longitude=150))
            ax.set_extent([40, 280, -25, 25], ccrs.PlateCarree())
            d0 = init + timedelta(days=1 + 7 * k)
            d1 = d0 + timedelta(days=6)
            cf2 = ax.contourf(LONC, lat, cyc(tp_anom[k]), levels=[-12, -8, -5, -3, -1.5, 1.5, 3, 5, 8, 12], cmap="BrBG",
                              extend="both", transform=ccrs.PlateCarree())
            _coast(ax)
            ax.set_title(f"AIFS-ENS rain vs normal, {lab}: {d0:%b} {d0.day} - {d1:%b} {d1.day}", fontsize=10.5, loc="left")
        cax = fig.add_axes([0.25, 0.052, 0.5, 0.01])
        cb = fig.colorbar(cf2, cax=cax, orientation="horizontal")
        cb.set_label("Rain anomaly (mm/day; green = wetter, i.e. more thunderstorms)", fontsize=9.5)
    fig.text(0.5, 0.975, "Tropical forcing: where the thunderstorms are and where they are headed", ha="center", fontsize=15, weight="bold")
    fig.text(0.5, 0.955, "Thunderstorm clusters over the West Pacific tend to push the Pacific jet and build ridges near Alaska (negative EPO).",
             ha="center", fontsize=10.5, color="#333")
    fig.text(0.05, 0.008, "Philadelphia Weather Authority  |  OLR: NOAA GFS; Wheeler-Kiladis wave filtering; contains modified "
             "ECMWF AIFS-ENS data (CC BY 4.0); GPCP 1991-2020 normals.", fontsize=8.3, color="#555")
    fig.savefig(path)
    plt.close(fig)


# ── main ──────────────────────────────────────────────────────────────────────
def sgn_word(v, pos, neg):
    return pos if v > 0 else neg


def main():
    if "--climo-olr" in sys.argv:
        c = dict(np.load(CLIMO))
        doy, olr = olr_years(YEARS)
        c["olr"] = fit(doy, olr)
        np.savez_compressed(CLIMO, **c)
        log(f"Rebuilt the OLR climatology in {CLIMO}")
        return
    if "--climo" in sys.argv:
        build_climo()
        return
    OUT.mkdir(parents=True, exist_ok=True)
    init = aifs_init()
    if not os.environ.get("FORCE"):
        try:
            prev = requests.get(RAW + "summary.json", timeout=20).json()
            if prev.get("init") == init.isoformat():
                log("Already published for this AIFS run.")
                (OUT.parent / "SKIP").write_text("1")
                return
        except Exception:  # noqa: BLE001
            pass
    c = dict(np.load(CLIMO))
    fc = aifs_fetch(init)
    days = [init + timedelta(days=d) for d in range(1, DAYS + 1)]
    windows = [("Days 1-5", days[0], days[4]), ("Days 6-10", days[5], days[9]), ("Days 11-15", days[10], days[14])]
    wins = [(0, 5), (5, 10), (10, 15)]
    S = {"init": init.isoformat(), "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
         "members": int(fc["z"].shape[0])}

    # 500 mb
    jz = lat_slice(*CVARS["z500"][3:])
    zlat = LATS[jz]
    zc = np.stack([evaluate(c["z500"], d) for d in days])                   # (day, lat, lon)
    zm = fc["z"][:, :, jz, :]
    za = zm - zc[None]
    zbar = np.stack([zm[:, a:b].mean(axis=(0, 1)) for a, b in wins])
    zanom = np.stack([za[:, a:b].mean(axis=(0, 1)) for a, b in wins])
    plot_z500(zbar, zanom, init, windows, OUT / "z500.png")

    # indices: forecast and observed
    raw = raw_indices(za, zlat)                                               # (member, day)
    fcs = {}
    for name, r in raw.items():
        ms = np.array([idx_std(c, name, d) for d in days])
        fcs[name] = (r - ms[:, 0]) / ms[:, 1]
    gfc = {}
    g_init, gz = None, None
    try:
        g_init, gz = gefs_z500(jz)
    except Exception as e:  # noqa: BLE001
        log(f"GEFS z500 failed: {str(e)[:80]}")
    if gz is not None:
        gdays = [g_init + timedelta(days=d) for d in range(1, DAYS + 1)]
        ga = gz - np.stack([evaluate(c["z500"], d) for d in gdays])[None]
        for name, r in raw_indices(ga, zlat).items():
            ms = np.array([idx_std(c, name, d) for d in gdays])
            gfc[name] = (r - ms[:, 0]) / ms[:, 1]
        S["gefs_init"] = g_init.isoformat()
        S["gefs_members"] = int(gz.shape[0])
    obs = {}
    od, oz = gfs_z500_recent(jz, 32)
    if not od:
        log("GFS observed z500 unavailable; falling back to NCEP R1")
        od, oz = r1_recent("hgt", "hgt", 500, jz, 32)
    if od:
        oa = oz - np.stack([evaluate(c["z500"], d) for d in od])
        oraw = raw_indices(oa, zlat)
        obs["dates"] = od
        for name, r in oraw.items():
            ms = np.array([idx_std(c, name, d) for d in od])
            obs[name] = (r - ms[:, 0]) / ms[:, 1]
    plot_indices(obs, fcs, init, OUT / "indices.png", gfc, g_init)
    S["indices"] = {}
    for name in fcs:
        m = fcs[name]
        e = {"meaning": IDX_NOTE[name]}
        if obs.get("dates"):
            e["observed_latest"] = {"date": obs["dates"][-1].isoformat(), "value": round(float(obs[name][-1]), 2),
                                    "value_7d_ago": round(float(obs[name][-8]), 2) if len(obs[name]) > 8 else None}
        for lab, (a, b) in zip(("d1_5", "d6_10", "d11_15"), wins):
            v = m[:, a:b].mean(axis=1)
            e[lab] = {"mean": round(float(v.mean()), 2), "members_negative": int((v < 0).sum()),
                      "members_below_minus1": int((v < -1).sum()), "members_above_plus1": int((v > 1).sum())}
        if name in gfc:
            g = gfc[name]
            e["gefs"] = {}
            for lab, (a, b) in zip(("d1_5", "d6_10", "d11_15"), wins):
                v = g[:, a:b].mean(axis=1)
                e["gefs"][lab] = {"mean": round(float(v.mean()), 2), "members_negative": int((v < 0).sum()),
                                  "members": int(len(v))}
        e["daily_mean"] = [round(float(x), 2) for x in m.mean(axis=0)]
        e["min_daily_mean"] = {"value": round(float(m.mean(axis=0).min()), 2), "date": days[int(m.mean(axis=0).argmin())].isoformat()}
        S["indices"][name] = e

    # jet
    ju = lat_slice(*CVARS["u250"][3:])
    um = fc["u"][:, :, ju, :]
    uc = np.stack([evaluate(c["u250"], d) for d in days])
    ubar = np.stack([um[:, a:b].mean(axis=(0, 1)) for a, b in wins])
    ucl = np.stack([uc[a:b].mean(axis=0) for a, b in wins])
    plot_jet(ubar, ucl, init, windows, OUT / "jet.png")
    S["jet"] = {lab: jet_metrics(ubar[k], ucl[k]) for k, lab in enumerate(("d1_5", "d6_10", "d11_15"))}

    # 850 mb temperature
    jt = lat_slice(*CVARS["t850"][3:])
    tlat = LATS[jt]
    tm = fc["t"][:, :, jt, :]
    tc = np.stack([evaluate(c["t850"], d) for d in days])
    if np.nanmean(tc) > 150:                                                 # climatology stored in kelvin
        tc = tc - 273.15
    tmC = tm - 273.15
    ta = (tmC - tc[None]) * 1.8                                                # deg F
    j = int(np.argmin(np.abs(tlat - PHL[0])))
    i = int(np.argmin(np.abs(LONS - PHL[1])))
    t_win = [ta[:, a:b].mean(axis=1) for a, b in wins]
    frac = [f"{int((w[:, j, i] < 0).sum())} of {len(w)}" for w in t_win]
    plot_t850([t_win[1].mean(axis=0), t_win[2].mean(axis=0)], init, windows[1:], frac[1:], OUT / "t850.png")
    S["t850_philadelphia_F_anom"] = {lab: {"mean": round(float(w[:, j, i].mean()), 1), "members_colder": int((w[:, j, i] < 0).sum()),
                                           "members_5F_colder": int((w[:, j, i] < -5).sum())}
                                     for lab, w in zip(("d1_5", "d6_10", "d11_15"), t_win)}
    S["t850_daily_philadelphia_F_anom"] = [round(float(x), 1) for x in ta[:, :, j, i].mean(axis=0)]

    # tropics
    tw = None
    try:
        tw = tropical_waves(c)
        S["tropics_observed"] = wave_digest(tw)
    except Exception as e:  # noqa: BLE001
        log(f"OLR waves failed: {e}")
        S["tropics_observed"] = None
    tp_anom = None
    if "tp" in fc:
        tp = fc["tp"].mean(axis=0)                                             # (2, lat, lon) mm/day
        gm = []
        for k in range(2):
            mid = init + timedelta(days=4 + 7 * k)
            gm.append(c["gpcp"][mid.month - 1])
        tp_anom = tp - np.stack(gm)
        S["tropics_rain_fc"] = {}
        regions = {"Indian Ocean (60-90E)": (60, 90), "Maritime Continent (100-140E)": (100, 140),
                   "West Pacific (140-180E)": (140, 180), "Central Pacific (180-150W)": (180, 210),
                   "East Pacific (150-100W)": (210, 260)}
        jj = np.where(np.abs(LATS) <= 10 + 1e-6)[0]
        for k, lab in enumerate(("week1", "week2")):
            S["tropics_rain_fc"][lab] = {r: round(float(tp_anom[k][jj][:, (LONS >= a) & (LONS <= b)].mean()), 2)
                                         for r, (a, b) in regions.items()}
    plot_tropics(tw, tp_anom, init, OUT / "tropics.png")

    for key, url in (("plume", RAW.replace("/pattern/", "/plume/") + "summary.json"),
                     ("qbo", RAW.replace("/pattern/", "/qbo/") + "summary.json"),
                     ("epflux", RAW.replace("/pattern/", "/epflux/") + "summary.json"),
                     ("eamt", RAW.replace("/pattern/", "/eamt/") + "summary.json"),
                     ("woofnam", RAW.replace("/pattern/", "/woofnam/") + "summary.json"),
                     ("blend", RAW.replace("/pattern/", "/blend/") + "summary.json")):
        try:
            S[key] = requests.get(url, timeout=30).json()
        except Exception as e:  # noqa: BLE001
            log(f"{key} summary unavailable: {str(e)[:60]}")
    (OUT / "summary.json").write_text(json.dumps(S, indent=1))
    (OUT / "summary.md").write_text(digest(S))
    log(digest(S))


def eamt_lines(e):
    """The digest's torque section. scripts/eamt.py rewrites it in place after each new torque run."""
    ob = e["observed"]
    L = [f"## East Asian Mountain Torque (Hadleys, anomaly; AIFS run {e['aifs_init']}, GEFS run {e['gefs_init']})",
         f"Observed {ob['latest']['value']:+.1f} on {ob['latest']['date']}; last 7 days mean {ob['mean_last7']:+.1f}; "
         f"30-day range {ob['min_30d']:+.1f} to {ob['max_30d']:+.1f}."]
    for m in ("aifs", "gefs"):
        v = e[m]
        init = date.fromisoformat(e[m + "_init"])
        days = [init + timedelta(days=k + 1) for k in range(len(v["median_by_day"]))]
        L.append(f"- {m.upper()} median by day: "
                 + ", ".join(f"{d:%b} {d.day} {x:+.0f}" for d, x in zip(days, v["median_by_day"]))
                 + f"; peak {v['peak']['value']:+.1f} on {v['peak']['date']} ({v['members']} members).")
    L.append("Reading it: " + e.get("reading_it", ""))
    return L


def digest(S):
    L = []
    init = date.fromisoformat(S["init"])
    L.append(f"# Pattern drivers digest - AIFS ensemble run {init:%a %b} {init.day} 00Z ({S['members']} members)")
    L.append(f"Generated {S['generated_utc']}. Charts: {RAW}z500.png, jet.png, t850.png, indices.png, tropics.png")
    L.append("All forecast numbers: ECMWF AIFS ensemble (CC BY 4.0). Anomalies vs 1991-2020. Index values are Philadelphia Weather "
             "Authority box/point approximations, standardized; CPC's official indices can differ by a few tenths.")
    L.append("")
    L.append("## Tropics (observed)")
    t = S.get("tropics_observed")
    if t:
        L.append(f"{t.get('source') or 'OLR'} through {t['last_obs']} (negative OLR anomaly = more thunderstorms).")
        L.append("Last 7 days, OLR anomaly along the equator (W/m2): " + "; ".join(f"{k} {v:+.1f}" for k, v in t["olr_last7"].items()))
        for w in ("kelvin", "er", "mjo"):
            e = t[w]
            mv = "east" if e["drift_3d_deg"] > 0 else ("west" if e["drift_3d_deg"] < 0 else "stationary")
            L.append(f"- {e['name']}: strongest convective phase near {e['where']}, amplitude {e['amp']:+.1f} W/m2"
                     f"{'' if e['active'] else ' (weak)'}, moved {abs(e['drift_3d_deg']):.0f} degrees {mv} in 3 days.")
        L.append("Filtered values near the last observed day are less certain (real-time filtering end effect).")
    else:
        L.append("Observed OLR unavailable this run.")
    r = S.get("tropics_rain_fc")
    if r:
        L.append("")
        L.append("## Tropics (AIFS forecast rain vs normal, 10S-10N, mm/day; positive = more thunderstorms)")
        for wk, vals in r.items():
            L.append(f"- {wk}: " + "; ".join(f"{k} {v:+.1f}" for k, v in vals.items()))
    L.append("")
    L.append("## Pacific jet at 250 mb (AIFS ensemble mean vs normal)")
    for lab, nm in (("d1_5", "Days 1-5"), ("d6_10", "Days 6-10"), ("d11_15", "Days 11-15")):
        j = {k: ("n/a " if v is None else v) for k, v in S["jet"][lab].items()}
        L.append(f"- {nm}: jet axis {j['axis_lat_west_pac_fc']}N over the West Pacific (normal {j['axis_lat_west_pac_normal']}N), "
                 f"{j['axis_lat_east_pac_fc']}N over the East Pacific (normal {j['axis_lat_east_pac_normal']}N); "
                 f"core {j['core_speed_fc']} m/s (normal {j['core_speed_normal']}); mean speed 160E-140W {j['speed_160E_140W_fc']} m/s "
                 f"(normal {j['speed_160E_140W_normal']}); 60 m/s core reaches {j['core_60ms_east_end']}.")
    L.append("Reading it: an axis south of normal = equatorward-shifted jet; faster than normal east of the dateline = extended jet "
             "(mild Pacific air floods North America); slower/shorter = retracted jet (room for ridges near Alaska).")
    L.append("")
    L.append("## Teleconnections (standardized; observed GFS analyses + AIFS and GEFS ensembles)")
    for name, e in S["indices"].items():
        ob = e.get("observed_latest")
        o = f"observed {ob['value']:+.2f} on {ob['date']} (7 days earlier {ob['value_7d_ago']:+.2f}); " if ob and ob.get("value_7d_ago") is not None else ""
        parts = []
        for lab, nm in (("d1_5", "days 1-5"), ("d6_10", "days 6-10"), ("d11_15", "days 11-15")):
            v = e[lab]
            parts.append(f"{nm} {v['mean']:+.2f} ({v['members_negative']}/{S['members']} members negative)")
        gl = ""
        if e.get("gefs"):
            gl = " GEFS (run " + S.get("gefs_init", "?") + "): " + ", ".join(
                f"{nm} {e['gefs'][lab]['mean']:+.2f} ({e['gefs'][lab]['members_negative']}/{e['gefs'][lab]['members']} negative)"
                for lab, nm in (("d1_5", "days 1-5"), ("d6_10", "days 6-10"), ("d11_15", "days 11-15"))) + "."
        L.append(f"- {name}: {o}AIFS forecast " + ", ".join(parts) + f". Lowest AIFS daily mean {e['min_daily_mean']['value']:+.2f} on "
                 f"{e['min_daily_mean']['date']}.{gl} Meaning: {e['meaning']}")
    L.append("")
    L.append("## Philadelphia 850 mb temperature vs normal (deg F, AIFS ensemble)")
    for lab, nm in (("d1_5", "Days 1-5"), ("d6_10", "Days 6-10"), ("d11_15", "Days 11-15")):
        v = S["t850_philadelphia_F_anom"][lab]
        L.append(f"- {nm}: {v['mean']:+.1f}F; {v['members_colder']}/{S['members']} members colder than normal, "
                 f"{v['members_5F_colder']} at least 5F colder.")
    L.append("Daily ensemble mean, day 1 to 15: " + ", ".join(f"{x:+.0f}" for x in S["t850_daily_philadelphia_F_anom"]))
    pl = S.get("plume")
    if pl:
        L.append("")
        L.append("## Philadelphia 15-day, every ensemble member (raw model output at the nearest grid point; 1 p.m. and 7 a.m. temps in F; snow at 10:1)")
        for name, m in pl.get("models", {}).items():
            L.append(f"- {name} (run {m['init']}, {m['members']} members): 1 p.m. medians " + ", ".join(str(x) for x in m["pm_temp_median"])
                     + f" vs normal highs {m['normal_high'][0]}-{m['normal_high'][-1]}; 7 a.m. medians " + ", ".join(str(x) for x in m["am_temp_median"])
                     + f"; % of members with 1+ in. of snow by day " + ", ".join(str(x) for x in m["pct_members_1in_snow"])
                     + f"; 15-day snow median {m['snow_15d_median_in']} in., 1 in 10 members {m['snow_15d_p90_in']}+ in.; "
                     + f"{m['members_any_1in_day']} members have at least one 1-inch day.")
        L.append("Days run from the run date: " + ", ".join(next(iter(pl['models'].values()))['days']))
    e = S.get("eamt")
    if e:
        L.append("")
        L += eamt_lines(e)
    q = S.get("qbo")
    if q:
        L.append("")
        L.append(f"## QBO (equatorial zonal-mean wind, 10S-10N, GFS analyses through {q['date']})")
        for lev in ("u30", "u50"):
            v = q[lev]
            L.append(f"- {lev[1:]} hPa: {v['value']:+.1f} m/s ({v['phase']}), 7-day mean {v['mean_last7']:+.1f}, "
                     f"change over 30 days {v['trend_per_30d']:+.1f} m/s; last sign change {v['last_sign_change']}"
                     + (f"; at the current rate it changes sign around {v['projected_sign_change']}" if v.get("projected_sign_change") else "")
                     + ".")
        if q.get("zero_wind_between"):
            L.append("Zero-wind line (the regime boundary descending through the stratosphere) now between: " + ", ".join(q["zero_wind_between"]) + ".")
        if q.get("aifs_u50"):
            a = q["aifs_u50"]
            L.append(f"AIFS ensemble 50 hPa, day 15: {a['day15_mean']:+.1f} m/s ({a['change_15d']:+.1f} over 15 days).")
        L.append("Reading it: " + q.get("reading_it", ""))
    ep = S.get("epflux")
    if ep and ep.get("heat_flux_100mb_45_75N"):
        h = ep["heat_flux_100mb_45_75N"]
        L.append("")
        L.append(f"## Stratosphere wave driving (100 hPa eddy heat flux 45-75N, GFS run {ep.get('gfs_run')})")
        line = (f"- Latest ({h['latest_day']}): {h['latest']:+.1f} K m/s (wave 1 {h['latest_wave1']:+.1f}, "
                f"wave 2 {h['latest_wave2']:+.1f})")
        if h.get("normal") is not None:
            line += f"; normal {h['normal']:+.1f}, 90th percentile {h['p90']:+.1f}"
        L.append(line + ".")
        if h.get("gfs_peak"):
            L.append(f"- GFS peak in the next 16 days: {h['gfs_peak']['value']:+.1f} on {h['gfs_peak']['day']}.")
        if "gefs_median_days_above_p90" in h:
            d = h["gefs_median_days_above_p90"]
            L.append("- GEFS median above the 90th percentile on: " + (", ".join(d) if d else "no days") + ".")
        for k, v in (ep.get("polar_10mb") or {}).items():
            L.append(f"- 10 hPa {k}: zonal wind at 60N {v['zonal_wind_60N_ms']:+.1f} m/s, "
                     f"wave forcing 55-70N {v['wave_forcing_55_70N_ms_per_day']:+.2f} m/s per day.")
        L.append("Reading it: " + ep.get("reading_it", ""))
    w = S.get("woofnam")
    if w:
        p = w.get("philadelphia", {})
        L.append("")
        L.append(f"## WOOF-NAM 12 km, next 84 hours at Philadelphia (run {w.get('run')}; high-resolution short-range detail)")
        L.append(f"- Totals: {p.get('snow_10to1_in')} in snow (10:1), {p.get('liquid_in')} in liquid "
                 f"(max {p.get('max_hourly_liquid_in')} in/hr); temps {p.get('temp_f_min')} to {p.get('temp_f_max')} F.")
        L.append(f"- Hours by type: snow {p.get('snow_hours')}, sleet {p.get('sleet_hours')}, "
                 f"freezing rain {p.get('freezing_rain_hours')}, rain {p.get('rain_hours')}.")
        for pr in p.get("precip_periods", [])[:6]:
            L.append(f"- {pr['type']}: {pr['start_et']} to {pr.get('end_et', '?')} ET, {pr['liquid_in']} in liquid.")
        if p.get("warm_layer_aloft_with_surface_near_freezing"):
            L.append("- Warm layer aloft with the surface near freezing (ice risk): "
                     + ", ".join(p["warm_layer_aloft_with_surface_near_freezing"]) + ".")
        L.append("Charts: " + RAW.replace("/pattern/", "/woofnam/") + "philly.png, snow.png, qpf.png. "
                 + str(w.get("note", "")))
    b = S.get("blend")
    if b:
        L.append("")
        L.append(f"## PWA Blend, next 7 days at Philadelphia (bias-corrected multi-model; {b.get('bias_correction')}; "
                 f"{b.get('track_record_days')} verified days)")
        for d in b.get("days", []):
            ln = (f"- {d['label']}: high {d.get('high')} ({d.get('high_p10', '?'):.0f}-{d.get('high_p90', '?'):.0f})"
                  if isinstance(d.get("high_p10"), (int, float)) else f"- {d['label']}: high {d.get('high')}")
            ln += f", low {d.get('low')}"
            if d.get("precip") is not None:
                ln += f"; precip {d['precip']} in" + (f" (PoP {d['pop']}%)" if d.get("pop") is not None else "")
            if d.get("snow"):
                ln += f"; snow {d['snow']} in" + (f" (p90 {d.get('snow_p90')})" if d.get("snow_p90") is not None else "")
            ln += f"; normals {d.get('norm_high'):.0f}/{d.get('norm_low'):.0f}."
            L.append(ln)
        L.append("The blend is this site's own headline 7-day numbers; prefer it for stated highs/lows/snow when present. "
                 "Chart: " + RAW.replace("/pattern/", "/blend/") + "blend.png")
        if b.get("weathernext"):
            L.append("The blend now includes Google WeatherNext 3. When a brief uses the blend's numbers, link the Model Lab "
                     "and end with this credit: " + b.get("credit", "") + " Never state or guess WeatherNext's own numbers.")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
