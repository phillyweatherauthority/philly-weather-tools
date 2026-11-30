"""
aam_core.py - shared pieces for the AAM pipeline (GFS gap-fill, GEFS forecast,
seam diagnostics).

Why this module exists
----------------------
The observed series (ERA5) and its 1980-2010 climatology integrate zonal wind
over 15 pressure levels. NOAA GEFS publishes only 12 of them (no 20, 150 or
600 hPa). Integrating GEFS over its own 12 levels gives each layer a different
pressure weight than ERA5 does (10 hPa, for example, gets 20 hPa of weight
instead of 5), and because the stratospheric and jet-level winds differ by
latitude, that shows up as a latitude-dependent offset against the ERA5
climatology: the "seam".

aam_column(mode="interp15") fixes this by interpolating the zonal-mean wind
linearly in log-pressure onto the 15 ERA5 levels and integrating with exactly
the ERA5 weights, so GEFS, GFS and ERA5 are all on the same vertical footing.
"""
from __future__ import annotations

import os
import tempfile
import time
from datetime import date
from pathlib import Path

import numpy as np
import requests

OMEGA = 7.292115e-5
A = 6.371e6
G = 9.80665

ERA5_LEVELS_HPA = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 50, 20, 10]
GEFS_LEVELS_HPA = [1000, 925, 850, 700, 500, 400, 300, 250, 200, 100, 50, 10]

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
CLIMO_NPZ = DATA_DIR / "aam_climo.npz"
OBS_TXT = DATA_DIR / "aam_lat_latest.txt"


def pressure_dp(levels_pa: np.ndarray) -> np.ndarray:
    """Same layer weights as the ERA5 pipeline (levels sorted high p -> low p)."""
    n = len(levels_pa)
    dp = np.empty(n)
    for i in range(n):
        lo = levels_pa[i + 1] if i + 1 < n else levels_pa[i]
        hi = levels_pa[i - 1] if i > 0 else levels_pa[i]
        dp[i] = abs(hi - lo) / 2.0
    return dp


_ERA5_PA = np.array(sorted(ERA5_LEVELS_HPA, reverse=True), dtype=float) * 100.0
_ERA5_DP = pressure_dp(_ERA5_PA)


def doy_index(d: date) -> int:
    return min(d.timetuple().tm_yday, 365) - 1


def load_climo():
    z = np.load(CLIMO_NPZ)
    return z["climo_mean"], z["climo_std"], z["lats"]


def read_obs(path: Path = OBS_TXT):
    """Return ({date: anomaly row}, era5_through or None) from aam_lat_latest.txt."""
    rows, era5_through = {}, None
    if not path.exists():
        return rows, None
    for line in path.read_text().splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            if s.lower().startswith("# era5 through:"):
                try:
                    era5_through = date.fromisoformat(s.split(":", 1)[1].strip())
                except ValueError:
                    pass
            continue
        p = s.split()
        if len(p) < 2:
            continue
        y, m, d = (int(x) for x in p[0].split("."))
        rows[date(y, m, d)] = np.array([float(v) for v in p[1:]])
    return rows, era5_through


# ── GRIB fetch ────────────────────────────────────────────────────────────────
def _get(url, headers=None, timeout=30, tries=3):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=headers or {}, timeout=timeout)
            if r.status_code in (200, 206):
                return r
            last = f"HTTP {r.status_code}"
            if r.status_code == 404:
                break
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def ugrd_ranges(idx_text: str, levels_hpa) -> list[tuple[int, str]]:
    want = {f"{l} mb" for l in levels_hpa}
    lines = idx_text.strip().split("\n")
    out = []
    for i, line in enumerate(lines):
        parts = line.split(":")
        if len(parts) < 6:
            continue
        if parts[3].strip() == "UGRD" and parts[4].strip() in want:
            start = int(parts[1])
            end = str(int(lines[i + 1].split(":")[1]) - 1) if i + 1 < len(lines) else ""
            out.append((start, end))
    return out


def fetch_ugrd(url: str, levels_hpa):
    """Fetch the UGRD records at the given levels from one GRIB2 file.
    Returns (lats, levels_hpa array, u[level, lat, lon])."""
    import cfgrib

    idx = _get(url + ".idx", timeout=15).text
    ranges = ugrd_ranges(idx, levels_hpa)
    if not ranges:
        raise RuntimeError("no UGRD records in index")
    blob = b"".join(_get(url, {"Range": f"bytes={s}-{e}"}).content for s, e in ranges)
    with tempfile.NamedTemporaryFile(suffix=".grib2", delete=False) as f:
        f.write(blob)
        tmp = f.name
    try:
        ds = None
        for d in cfgrib.open_datasets(tmp, backend_kwargs={"indexpath": ""}):
            if "u" in d and "isobaricInhPa" in d.coords:
                ds = d
                break
        if ds is None:
            raise RuntimeError("no isobaric u in GRIB")
        u = np.asarray(ds["u"].values, dtype=float)
        levs = np.atleast_1d(np.asarray(ds.coords["isobaricInhPa"].values, dtype=float))
        if u.ndim == 2:
            u = u[np.newaxis]
        return np.asarray(ds.coords["latitude"].values, dtype=float), levs, u
    finally:
        os.unlink(tmp)


# ── AAM ───────────────────────────────────────────────────────────────────────
def interp_logp(u_zonal: np.ndarray, levs_hpa: np.ndarray) -> np.ndarray:
    """Interpolate zonal-mean u (nlev, nlat) linearly in log p onto the 15 ERA5
    levels. Levels present in the source are reproduced exactly."""
    order = np.argsort(levs_hpa)
    lp_src = np.log(np.asarray(levs_hpa, float)[order])
    src = u_zonal[order]
    lp_dst = np.log(_ERA5_PA / 100.0)
    out = np.empty((len(lp_dst), src.shape[1]))
    for j in range(src.shape[1]):
        out[:, j] = np.interp(lp_dst, lp_src, src[:, j])
    return out


def aam_column(glats, levs_hpa, u, out_lats, mode="interp15"):
    """Relative AAM per latitude on out_lats (same constants as the ERA5 pipeline).

    mode "interp15": put the wind on ERA5's 15 levels first (use for GEFS).
    mode "native":   integrate over whatever levels are given (legacy behaviour).
    """
    levs_hpa = np.asarray(levs_hpa, float)
    u_zonal = np.nanmean(u, axis=2)
    if mode == "interp15":
        u_on = interp_logp(u_zonal, levs_hpa)
        dp = _ERA5_DP
    else:
        order = np.argsort(levs_hpa)[::-1]
        u_on = u_zonal[order]
        dp = pressure_dp(levs_hpa[order] * 100.0)
    vert = np.nansum(u_on * dp[:, None], axis=0)
    aam = (2.0 * np.pi / G) * np.cos(np.deg2rad(glats)) ** 2 * A ** 3 * OMEGA * vert
    s = np.argsort(glats)
    o = np.argsort(out_lats)
    res = np.empty(len(out_lats))
    res[o] = np.interp(np.asarray(out_lats)[o], np.asarray(glats)[s], aam[s])
    return res


def cos2_weights(lats: np.ndarray) -> np.ndarray:
    r = np.deg2rad(lats)
    w = np.cos(r) ** 2 * np.abs(np.gradient(r))
    return w / w.sum()


# ── NOAA sources ──────────────────────────────────────────────────────────────
GFS_BASE = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
GEFS_BASE = "https://noaa-gefs-pds.s3.amazonaws.com"
N_LEADS = 7


def gfs_anl_url(d: date, hh: int) -> str:
    return f"{GFS_BASE}/gfs.{d:%Y%m%d}/{hh:02d}/atmos/gfs.t{hh:02d}z.pgrb2.0p50.f000"


def gefs_url(init: date, member: str, fxx: int) -> str:
    """member: 'geavg' (31-member mean), 'gec00', 'gep01'..'gep30'."""
    return (f"{GEFS_BASE}/gefs.{init:%Y%m%d}/00/atmos/pgrb2ap5/"
            f"{member}.t00z.pgrb2a.0p50.f{fxx:03d}")


def lead_hours(lead: int) -> list[int]:
    """Forecast hours for lead day 1..7 from the 00Z cycle: the four valid
    times 00/06/12/18Z of that UTC date, matching the ERA5 daily mean (which
    averages 00/06/12/18Z). Four evenly spaced samples cancel the diurnal and
    semidiurnal tides that bias a 00Z-only or unevenly sampled daily mean."""
    base = 24 * (lead - 1)
    return [base, base + 6, base + 12, base + 18]


# ── bias state (history of raw GFS-analysis and GEFS anomalies) ───────────────
STATE_NPZ = DATA_DIR / "aam_bias_state.npz"
KEEP_DAYS = 80


def load_state():
    """{'gfs': {date: row}, 'gefs': {init_date: (N_LEADS, nlat)}}"""
    st = {"gfs": {}, "gefs": {}}
    if not STATE_NPZ.exists():
        return st
    z = np.load(STATE_NPZ)
    for o, row in zip(z["gfs_dates"], z["gfs_raw"]):
        st["gfs"][date.fromordinal(int(o))] = row
    for o, arr in zip(z["gefs_inits"], z["gefs_raw"]):
        st["gefs"][date.fromordinal(int(o))] = arr
    return st


def save_state(st, nlat: int, today: date):
    cut = today.toordinal() - KEEP_DAYS
    g = sorted(d for d in st["gfs"] if d.toordinal() >= cut)
    e = sorted(d for d in st["gefs"] if d.toordinal() >= cut)
    np.savez_compressed(
        STATE_NPZ,
        gfs_dates=np.array([d.toordinal() for d in g], dtype=np.int64),
        gfs_raw=np.array([st["gfs"][d] for d in g]).reshape(len(g), nlat),
        gefs_inits=np.array([d.toordinal() for d in e], dtype=np.int64),
        gefs_raw=np.array([st["gefs"][d] for d in e]).reshape(len(e), N_LEADS, nlat),
    )


def _smooth_lat(x: np.ndarray) -> np.ndarray:
    """1-2-1 smoothing along the last (latitude) axis, ends held."""
    y = x.copy()
    y[..., 1:-1] = 0.25 * x[..., :-2] + 0.5 * x[..., 1:-1] + 0.25 * x[..., 2:]
    return y


SHRINK_N = 5      # bias estimate is scaled by n / (n + SHRINK_N)
MIN_N = 5         # fewer pairs than this: no estimate for that lead
WINDOW = 45       # use pairs whose valid date is within this many days of ERA5's end


def _mean_bias(pairs):
    if len(pairs) < MIN_N:
        return None, len(pairs)
    d = np.nanmean(np.array(pairs), axis=0)
    n = len(pairs)
    return _smooth_lat(d) * n / (n + SHRINK_N), n


def gfs_analysis_bias(st, obs, era5_through, nlat):
    """Mean (GFS 4-cycle analysis anomaly - ERA5 anomaly) per latitude."""
    if era5_through is None:
        return np.zeros(nlat), 0
    lo = era5_through.toordinal() - WINDOW
    pairs = [st["gfs"][d] - obs[d] for d in st["gfs"]
             if d in obs and d <= era5_through and d.toordinal() > lo]
    b, n = _mean_bias(pairs)
    return (b if b is not None else np.zeros(nlat)), n


def gefs_lead_bias(st, obs, era5_through, nlat, exclude_after=None):
    """Mean (GEFS raw anomaly at lead L - ERA5 anomaly on the valid date), per
    lead and latitude, shape (N_LEADS, nlat). Leads without enough ERA5-verified
    pairs borrow the nearest lead that has them. Smoothed across leads (1-2-1).
    exclude_after: ignore inits after this date (for honest hold-out testing)."""
    from datetime import timedelta
    out = np.full((N_LEADS, nlat), np.nan)
    counts = []
    if era5_through is None:
        return np.zeros((N_LEADS, nlat)), [0] * N_LEADS
    lo = era5_through.toordinal() - WINDOW
    for L in range(N_LEADS):
        pairs = []
        for init, arr in st["gefs"].items():
            if exclude_after is not None and init > exclude_after:
                continue
            v = init + timedelta(days=L)
            if v in obs and v <= era5_through and v.toordinal() > lo and np.all(np.isfinite(arr[L])):
                pairs.append(arr[L] - obs[v])
        b, n = _mean_bias(pairs)
        counts.append(n)
        if b is not None:
            out[L] = b
    have = [L for L in range(N_LEADS) if np.all(np.isfinite(out[L]))]
    if not have:
        return np.zeros((N_LEADS, nlat)), counts
    for L in range(N_LEADS):
        if L not in have:
            out[L] = out[min(have, key=lambda h: abs(h - L))]
    sm = out.copy()
    for L in range(N_LEADS):
        lo_i, hi_i = max(L - 1, 0), min(L + 1, N_LEADS - 1)
        sm[L] = 0.25 * out[lo_i] + 0.5 * out[L] + 0.25 * out[hi_i]
    return sm, counts


def fetch_aam_many(jobs, out_lats, workers=8, log=print):
    """jobs: list of (key, url, levels_hpa). Fetches in parallel and returns
    {key: AAM row on out_lats (15-level ERA5 weighting) or None}."""
    from concurrent.futures import ThreadPoolExecutor

    def one(job):
        key, url, levels = job
        try:
            glats, levs, u = fetch_ugrd(url, levels)
            return key, aam_column(glats, levs, u, out_lats, mode="interp15")
        except Exception as exc:  # noqa: BLE001
            log(f"    miss {key}: {str(exc)[:120]}")
            return key, None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        return dict(ex.map(one, jobs))


def to_anom(aam_row, d: date, climo_mean, climo_std):
    i = doy_index(d)
    std = climo_std[i]
    with np.errstate(divide="ignore", invalid="ignore"):
        a = (aam_row - climo_mean[i]) / std
    a[~np.isfinite(a) | (std <= 0)] = 0.0      # the poles: cos^2 = 0, so 0/0
    return a


def gfs_days_raw(days, climo_mean, climo_std, lats, log=print):
    """{date: GFS analysis anomaly averaged over 00/06/12/18Z}; days missing
    any of the four cycles are left out."""
    jobs = [((d, hh), gfs_anl_url(d, hh), ERA5_LEVELS_HPA) for d in days for hh in (0, 6, 12, 18)]
    res = fetch_aam_many(jobs, lats, log=log)
    out = {}
    for d in days:
        rows = [res.get((d, hh)) for hh in (0, 6, 12, 18)]
        if all(r is not None for r in rows):
            out[d] = zero_poles(lats, to_anom(np.mean(rows, axis=0), d, climo_mean, climo_std))
    return out


def gefs_init_raw(inits, member, climo_mean, climo_std, lats, log=print):
    """{init: (N_LEADS, nlat) raw anomaly of one GEFS member/mean, NaN rows
    where a lead day is incomplete}."""
    from datetime import timedelta
    jobs = [((i, L, h), gefs_url(i, member, h), GEFS_LEVELS_HPA)
            for i in inits for L in range(1, N_LEADS + 1) for h in lead_hours(L)]
    res = fetch_aam_many(jobs, lats, log=log)
    out = {}
    for i in inits:
        arr = np.full((N_LEADS, len(lats)), np.nan)
        for L in range(1, N_LEADS + 1):
            rows = [res.get((i, L, h)) for h in lead_hours(L)]
            if all(r is not None for r in rows):
                arr[L - 1] = zero_poles(lats, to_anom(np.mean(rows, axis=0),
                                                      i + timedelta(days=L - 1), climo_mean, climo_std))
        if np.isfinite(arr).any():
            out[i] = arr
    return out


def zero_poles(lats, arr):
    arr = np.array(arr, dtype=float)
    arr[..., np.abs(lats) > 89.99] = 0.0
    return arr
