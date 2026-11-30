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
