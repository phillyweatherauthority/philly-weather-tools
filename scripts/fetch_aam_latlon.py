#!/usr/bin/env python3
"""
fetch_aam_latlon.py
────────────────────────────────────────────────────────────────────────────────
Computes relative AAM anomaly by latitude from ERA5 and writes
data/aam_lat_latest.txt for the PhillyWeatherAuthority Hovmöller.

TWO MODES
  --mode daily     (default) Fetch last 60 days of ERA5, then gap-fill the
                   most recent days (ERA5 lag ~5 days) using GFS f000 analysis
                   from AWS S3. Fast (~5–10 min for ERA5 + ~1 min for gap-fill).
  --mode climo     Build the 1980–2010 climatology from scratch and save
                   data/aam_climo.npz. Run once via build_aam_climo.yml.
                   Takes ~60–90 min with bulk annual CDS requests.

SOURCE  : ERA5 reanalysis-era5-pressure-levels via Copernicus CDS API.
GAP-FILL: GFS f000 analysis via NOAA AWS S3 open data (no auth required).
          Covers the ~5-day ERA5 lag period so the Hovmöller has no blank gap
          before the GEFS ensemble forecast strip.
GRID    : 2.5° × 2.5° (matches original R1/R2 resolution, smaller files)
LEVELS  : 15 key pressure levels spanning surface to stratosphere
AUTH    : CDS_API_KEY environment variable → written to ~/.cdsapirc at runtime
────────────────────────────────────────────────────────────────────────────────
"""

import argparse
import calendar
import os
import sys
import time
import tempfile
import requests
from datetime import date, timedelta, datetime, timezone
from pathlib import Path

import numpy as np
import cdsapi
from netCDF4 import Dataset, num2date  # noqa: N813

# ── constants ────────────────────────────────────────────────────────────────
OMEGA = 7.292115e-5   # Earth rotation rate (rad/s)
A     = 6.371e6       # Earth radius (m)
G     = 9.80665       # standard gravity (m/s²)

PRESSURE_LEVELS = [
    '1000','925','850','700','600','500','400','300',
    '250','200','150','100','50','20','10'
]
# Same levels as numeric list for GFS fetch
GFS_LEVELS_HPA = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 50, 20, 10]

CLIMO_START  = 1980
CLIMO_END    = 2010
WINDOW_DAYS  = 60
SMOOTH_HALF  = 15
GRID         = [2.5, 2.5]

AWS_BASE = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"

REPO_ROOT          = Path(__file__).resolve().parent.parent
DATA_DIR           = REPO_ROOT / "data"
OUTPUT_TXT         = DATA_DIR / "aam_lat_latest.txt"
TENDENCY_TXT       = DATA_DIR / "aam_tendency_latest.txt"
GLOBAL_TEND_TXT    = DATA_DIR / "aam_global_tendency_latest.txt"
GLOBAL_AAM_TXT     = DATA_DIR / "aam_global_latest.txt"
CLIMO_NPZ          = DATA_DIR / "aam_climo.npz"


# ── auth ──────────────────────────────────────────────────────────────────────
def setup_cds_auth() -> None:
    key = os.environ.get("CDS_API_KEY", "").strip()
    if not key:
        print("ERROR: CDS_API_KEY not set.", file=sys.stderr)
        sys.exit(1)
    (Path.home() / ".cdsapirc").write_text(
        f"url: https://cds.climate.copernicus.eu/api\nkey: {key}\n"
    )
    log("CDS auth configured.")


# ── helpers ───────────────────────────────────────────────────────────────────
def log(msg: str) -> None:
    print(msg, flush=True)


def pressure_dp(levels_pa: np.ndarray) -> np.ndarray:
    n  = len(levels_pa)
    dp = np.empty(n)
    for i in range(n):
        lo = levels_pa[i + 1] if i + 1 < n else levels_pa[i]
        hi = levels_pa[i - 1] if i > 0      else levels_pa[i]
        dp[i] = abs(hi - lo) / 2.0
    return dp


def doy365(d: date) -> int:
    return min(d.timetuple().tm_yday, 365)


def smooth_circular(arr: np.ndarray, half: int) -> np.ndarray:
    n   = arr.shape[0]
    out = np.empty_like(arr)
    for i in range(n):
        idx    = [(i + k) % n for k in range(-half, half + 1)]
        out[i] = arr[idx].mean(axis=0)
    return out


def iter_months(start_ym: tuple, end_ym: tuple):
    yr, mo = start_ym
    while (yr, mo) <= end_ym:
        yield yr, mo
        mo += 1
        if mo > 12:
            mo, yr = 1, yr + 1


# ── ERA5 fetch: single month ──────────────────────────────────────────────────
def fetch_month(year: int, month: int) -> tuple[np.ndarray, list[date], np.ndarray]:
    ndays     = calendar.monthrange(year, month)[1]

    client  = cdsapi.Client(quiet=True)
    request = {
        "product_type":    ["reanalysis"],
        "variable":        ["u_component_of_wind"],
        "pressure_level":  PRESSURE_LEVELS,
        "year":            [str(year)],
        "month":           [f"{month:02d}"],
        "day":             [f"{d:02d}" for d in range(1, ndays + 1)],
        "time":            ["00:00", "06:00", "12:00", "18:00"],
        "data_format":     "netcdf",
        "download_format": "unarchived",
        "grid":            GRID,
    }

    with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp:
        tmp_path = tmp.name

    for attempt in range(1, 4):
        try:
            client.retrieve("reanalysis-era5-pressure-levels", request, tmp_path)
            break
        except Exception as exc:
            log(f"  [attempt {attempt}/3] CDS error: {exc}")
            if attempt < 3:
                time.sleep(60)
            else:
                raise

    try:
        aam, lats_deg, days_list = _nc_to_aam(tmp_path)
    finally:
        os.unlink(tmp_path)

    if not days_list:
        raise RuntimeError(f"ERA5 returned no complete days for {year}-{month:02d}")
    log(f"  ERA5 {year}-{month:02d}: {len(days_list)} complete days "
        f"({days_list[0]} → {days_list[-1]})")
    return lats_deg, days_list, aam


# ── ERA5 fetch: full year (bulk) ──────────────────────────────────────────────
def fetch_year(year: int) -> tuple[np.ndarray, list[date], np.ndarray]:
    import calendar as cal_mod
    is_leap   = cal_mod.isleap(year)
    ndays     = 366 if is_leap else 365

    client  = cdsapi.Client(quiet=True)
    request = {
        "product_type":    ["reanalysis"],
        "variable":        ["u_component_of_wind"],
        "pressure_level":  PRESSURE_LEVELS,
        "year":            [str(year)],
        "month":           [f"{m:02d}" for m in range(1, 13)],
        "day":             [f"{d:02d}" for d in range(1, 32)],
        "time":            ["00:00", "06:00", "12:00", "18:00"],
        "data_format":     "netcdf",
        "download_format": "unarchived",
        "grid":            GRID,
    }

    with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp:
        tmp_path = tmp.name

    log(f"  Submitting CDS request for {year} …")
    for attempt in range(1, 4):
        try:
            client.retrieve("reanalysis-era5-pressure-levels", request, tmp_path)
            break
        except Exception as exc:
            log(f"  [attempt {attempt}/3] CDS error: {exc}")
            if attempt < 3:
                time.sleep(120)
            else:
                raise

    try:
        aam, lats_deg, days_list = _nc_to_aam(tmp_path)
    finally:
        os.unlink(tmp_path)

    if not days_list:
        raise RuntimeError(f"ERA5 returned no complete days for {year}")
    log(f"  ERA5 {year}: {len(days_list)} complete days "
        f"({days_list[0]} → {days_list[-1]})")
    return lats_deg, days_list, aam


# ── shared NetCDF → AAM processor ────────────────────────────────────────────
STEPS_PER_DAY = 4   # 00, 06, 12, 18 UTC


def _nc_times(ds) -> list[datetime]:
    """Return the valid time of every step in the file as datetimes."""
    for key in ("valid_time", "time"):
        if key in ds.variables:
            var = ds.variables[key]
            return list(num2date(
                var[:], var.units,
                calendar=getattr(var, "calendar", "standard"),
                only_use_cftime_datetimes=False,
            ))
    raise RuntimeError("No time coordinate (valid_time/time) in ERA5 file.")


def _nc_to_aam(nc_path: str) -> tuple[np.ndarray, np.ndarray, list[date]]:
    """
    Compute daily-mean AAM per latitude from an ERA5 NetCDF file.

    Steps are grouped by their ACTUAL valid date read from the file. CDS
    returns only the timesteps that exist, so a request for the current
    (incomplete) month comes back short; assuming the file covers the whole
    month assigns data to the wrong dates. Only days with all four 6-hourly
    steps are returned.

    Returns (aam shape (ndays, nlat), lats_deg, days).
    """
    ds    = Dataset(nc_path)
    try:
        u_var = ds.variables["u"]

        lats_deg = np.array(ds.variables["latitude"][:])
        lev_key  = "pressure_level" if "pressure_level" in ds.variables else "level"
        levs_hpa = np.array(ds.variables[lev_key][:])

        lev_order = np.argsort(levs_hpa)[::-1]
        levs_pa   = levs_hpa[lev_order] * 100.0
        dp        = pressure_dp(levs_pa)

        lats_rad  = np.deg2rad(lats_deg)
        prefactor = (2.0 * np.pi / G) * np.cos(lats_rad)**2 * A**3 * OMEGA

        times = _nc_times(ds)
        if len(times) != u_var.shape[0]:
            raise RuntimeError(
                f"Time coordinate length {len(times)} != u steps {u_var.shape[0]}")

        sums:   dict[date, np.ndarray] = {}
        counts: dict[date, int]        = {}
        for t, when in enumerate(times):
            u_raw = np.array(u_var[t, :, :, :])
            if hasattr(u_raw, "filled"):
                u_raw = u_raw.filled(np.nan)
            u_raw    = u_raw[lev_order, :, :]
            if np.all(np.isnan(u_raw)):
                continue                       # step present but empty
            u_zonal  = np.nanmean(u_raw, axis=2)
            vert_int = np.nansum(u_zonal * dp[:, np.newaxis], axis=0)
            d = date(when.year, when.month, when.day)
            sums[d]   = sums.get(d, 0.0) + prefactor * vert_int
            counts[d] = counts.get(d, 0) + 1
    finally:
        ds.close()

    days    = sorted(d for d, n in counts.items() if n == STEPS_PER_DAY)
    partial = sorted(d for d, n in counts.items() if n != STEPS_PER_DAY)
    if partial:
        log(f"  Dropping {len(partial)} incomplete day(s): "
            f"{partial[0]} … {partial[-1]}")
    nlat = len(lats_deg)
    aam  = np.array([sums[d] / STEPS_PER_DAY for d in days]).reshape(len(days), nlat)
    return aam, lats_deg, days


# ── GFS f000 gap-fill ─────────────────────────────────────────────────────────
def parse_gfs_idx(idx_text: str, levels_hpa: list[int]) -> list[tuple[int, int]]:
    """Parse GFS .idx file, return byte ranges for UGRD at requested levels."""
    ranges = []
    lines  = idx_text.strip().split("\n")
    target = {f"{l} mb" for l in levels_hpa}
    for i, line in enumerate(lines):
        parts = line.split(":")
        if len(parts) < 6:
            continue
        var   = parts[3].strip()
        level = parts[4].strip()
        if var == "UGRD" and level in target:
            start = int(parts[1])
            end   = int(lines[i + 1].split(":")[1]) - 1 if i + 1 < len(lines) else ""
            ranges.append((start, end))
    return ranges


def fetch_grib_bytes(url: str, byte_start: int, byte_end) -> bytes:
    rng = f"bytes={byte_start}-{byte_end}" if byte_end != "" else f"bytes={byte_start}-"
    for attempt in range(1, 4):
        try:
            r = requests.get(url, headers={"Range": rng}, timeout=30)
            if r.status_code in (200, 206):
                return r.content
        except Exception as exc:
            log(f"    [attempt {attempt}/3] fetch error: {exc}")
            if attempt < 3:
                time.sleep(10)
    raise RuntimeError(f"Failed to fetch {url} bytes {byte_start}-{byte_end}")


def gfs_f000_aam(target_date: date, climo_lats: np.ndarray) -> np.ndarray | None:
    """
    Fetch GFS f000 analysis for a given date (00Z cycle), compute AAM per
    latitude, interpolate to climo grid. Returns (nlat,) or None on failure.

    GFS f000 is available on AWS at:
    s3://noaa-gfs-bdp-pds/gfs.YYYYMMDD/00/atmos/gfs.t00z.pgrb2.0p50.f000
    """
    date_str = target_date.strftime("%Y%m%d")
    fname    = "gfs.t00z.pgrb2.0p50.f000"
    base_url = f"{AWS_BASE}/gfs.{date_str}/00/atmos/{fname}"
    idx_url  = base_url + ".idx"

    try:
        idx_resp = requests.get(idx_url, timeout=10)
        if idx_resp.status_code != 200:
            log(f"  GFS f000 index not found for {target_date} (HTTP {idx_resp.status_code})")
            return None

        byte_ranges = parse_gfs_idx(idx_resp.text, GFS_LEVELS_HPA)
        if not byte_ranges:
            log(f"  No UGRD levels found in GFS index for {target_date}")
            return None

        grib_chunks = [fetch_grib_bytes(base_url, s, e) for s, e in byte_ranges]
        grib_bytes  = b"".join(grib_chunks)

        # Parse GRIB2 via cfgrib
        import xarray as xr
        import cfgrib as _cfgrib

        with tempfile.NamedTemporaryFile(suffix=".grib2", delete=False) as f:
            f.write(grib_bytes)
            tmp = f.name

        try:
            ds_list = _cfgrib.open_datasets(tmp, backend_kwargs={"indexpath": ""})
            ds = None
            for d in ds_list:
                if "u" in d and "isobaricInhPa" in d.coords:
                    ds = d
                    break
            if ds is None:
                ds = xr.open_dataset(
                    tmp, engine="cfgrib",
                    backend_kwargs={"indexpath": ""},
                    filter_by_keys={"typeOfLevel": "isobaricInhPa", "shortName": "u"},
                )
            u         = ds["u"].values
            lats_gfs  = ds.coords["latitude"].values
            if u.ndim == 2:
                u = u[np.newaxis, :, :]
            actual_levs_hpa = ds.coords["isobaricInhPa"].values \
                if "isobaricInhPa" in ds.coords else np.array(GFS_LEVELS_HPA[:u.shape[0]])
        finally:
            os.unlink(tmp)
            for ext in [".idx", ".923a8.idx"]:
                p = tmp + ext
                if os.path.exists(p):
                    os.unlink(p)

        # Compute AAM on native GFS 0.5° grid
        levels_pa = actual_levs_hpa.astype(np.float64) * 100.0
        lev_order = np.argsort(levels_pa)[::-1]
        levs_sort = levels_pa[lev_order]
        u_sort    = u[lev_order, :, :]
        dp        = pressure_dp(levs_sort)
        lats_rad  = np.deg2rad(lats_gfs)
        prefactor = (2.0 * np.pi / G) * np.cos(lats_rad)**2 * A**3 * OMEGA
        u_zonal   = np.nanmean(u_sort, axis=2)
        vert_int  = np.nansum(u_zonal * dp[:, np.newaxis], axis=0)
        aam_gfs   = prefactor * vert_int   # (nlat_gfs,)

        # Interpolate GFS 0.5° → ERA5 2.5° climo grid
        sort_idx      = np.argsort(lats_gfs)
        lats_asc      = lats_gfs[sort_idx]
        aam_asc       = aam_gfs[sort_idx]
        climo_asc_idx = np.argsort(climo_lats)
        climo_asc     = climo_lats[climo_asc_idx]
        interp_asc    = np.interp(climo_asc, lats_asc, aam_asc)
        result        = np.empty_like(interp_asc)
        result[climo_asc_idx] = interp_asc

        return result

    except Exception as exc:
        log(f"  WARNING: GFS f000 fetch failed for {target_date}: {exc}")
        return None


def fetch_gfs_gap(last_era5_date: date, climo_lats: np.ndarray,
                  climo_mean: np.ndarray, climo_std: np.ndarray,
                  era5_obs: dict | None = None) -> tuple[list[date], np.ndarray]:
    """
    Fill the days after ERA5's last date (ERA5 runs ~5 days behind) with the
    NOAA GFS analysis, made comparable to ERA5 in three ways:

    1. Each day is the mean of the 00/06/12/18Z analyses, exactly like the ERA5
       daily mean. The old 00Z-only snapshot aliased the atmospheric tides and
       roughly doubled the error against ERA5 (seam diagnostic, Nov 2026:
       latitude RMS 0.25 sigma with 00Z only vs 0.13 with four cycles).
       Days missing any of the four cycles are left out, so the last filled day
       is normally yesterday.
    2. The same 15 pressure levels and layer weights as ERA5.
    3. The remaining mean offset of the GFS analysis from ERA5, per latitude,
       is learned from recent days where both exist (stored in
       data/aam_bias_state.npz) and subtracted.
    """
    import aam_core as core

    today = datetime.now(timezone.utc).date()
    start = last_era5_date - timedelta(days=4)       # overlap days teach the bias
    days = [start + timedelta(days=i) for i in range((today - start).days + 1)]
    state = core.load_state()
    need = [d for d in days if d not in state["gfs"] or d > last_era5_date - timedelta(days=1)]
    log(f"GFS 4-cycle analysis for {len(need)} day(s) ({start} -> {today}) …")
    state["gfs"].update(core.gfs_days_raw(need, climo_mean, climo_std, climo_lats, log=log))

    bias, n = core.gfs_analysis_bias(state, era5_obs or {}, last_era5_date, len(climo_lats))
    log(f"  GFS-minus-ERA5 bias from {n} overlap days: global "
        f"{float(bias @ core.cos2_weights(climo_lats)):+.3f} sigma")
    core.save_state(state, len(climo_lats), today)

    gap_dates = sorted(d for d in state["gfs"] if d > last_era5_date and d <= today)
    if not gap_dates:
        log("  No complete GFS days after ERA5 — no gap-fill.")
        return [], np.empty((0, len(climo_lats)))
    gap = np.array([state["gfs"][d] - bias for d in gap_dates])
    gap = np.clip(gap, -4.0, 4.0)
    log(f"  Gap-fill: {len(gap_dates)} day(s), {gap_dates[0]} -> {gap_dates[-1]}.")
    return gap_dates, gap


# ── climatology build ─────────────────────────────────────────────────────────
def build_climatology() -> None:
    log(f"Building ERA5 climatology {CLIMO_START}–{CLIMO_END} …")
    lats         = None
    day_sum      = None
    day_sum2     = None
    day_count    = None
    resume_from  = CLIMO_START
    resume_month = 1

    ckpt = DATA_DIR / "aam_climo_checkpoint.npz"
    if ckpt.exists():
        try:
            c         = np.load(ckpt)
            lats      = c["lats"]
            day_sum   = c["day_sum"]
            day_sum2  = c["day_sum2"]
            day_count = c["day_count"]
            if "last_year" in c.files and "last_month" in c.files:
                last_yr  = int(c["last_year"])
                last_mo  = int(c["last_month"])
                if last_mo == 12:
                    resume_from  = last_yr + 1
                    resume_month = 1
                else:
                    resume_from  = last_yr
                    resume_month = last_mo + 1
                log(f"Checkpoint found — resuming from {resume_from}-{resume_month:02d}.")
            elif "last_year" in c.files:
                resume_from  = int(c["last_year"]) + 1
                resume_month = 1
                log(f"Checkpoint found — resuming from year {resume_from}.")
            else:
                log("Checkpoint found but incomplete — starting from scratch.")
                lats = day_sum = day_sum2 = day_count = None
                resume_month = 1
        except Exception as exc:
            log(f"Checkpoint unreadable ({exc}) — starting from scratch.")

    for yr in range(resume_from, CLIMO_END + 1):
        start_mo = resume_month if yr == resume_from else 1
        for mo in range(start_mo, 13):
            log(f"  {yr}-{mo:02d} …")
            try:
                mo_lats, days_list, aam_mo = fetch_month(yr, mo)
            except Exception as exc:
                log(f"  WARNING: skipping {yr}-{mo:02d}: {exc}")
                continue

            if lats is None:
                nlat      = len(mo_lats)
                lats      = mo_lats
                day_sum   = np.zeros((365, nlat), dtype=np.float64)
                day_sum2  = np.zeros((365, nlat), dtype=np.float64)
                day_count = np.zeros(365, dtype=np.int32)

            for i, d in enumerate(days_list):
                doy = doy365(d) - 1
                day_sum[doy]   += aam_mo[i]
                day_sum2[doy]  += aam_mo[i] ** 2
                day_count[doy] += 1

            _save_climo_checkpoint(lats, day_sum, day_sum2, day_count,
                                   last_year=yr, last_month=mo)
            log(f"  Checkpoint saved after {yr}-{mo:02d}.")

    if day_count is None:
        log("ERROR: no data was collected — all months failed. Check CDS quota.", file=sys.stderr)
        sys.exit(1)

    _finalise_climatology(lats, day_sum, day_sum2, day_count)


def _save_climo_checkpoint(lats, day_sum, day_sum2, day_count,
                           last_year: int = None, last_month: int = None) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    kwargs = dict(lats=lats, day_sum=day_sum, day_sum2=day_sum2, day_count=day_count)
    if last_year  is not None: kwargs["last_year"]  = np.array(last_year)
    if last_month is not None: kwargs["last_month"] = np.array(last_month)
    np.savez_compressed(DATA_DIR / "aam_climo_checkpoint.npz", **kwargs)


def _finalise_climatology(lats, day_sum, day_sum2, day_count) -> None:
    safe_n     = np.where(day_count > 0, day_count, 1)
    mean_raw   = day_sum  / safe_n[:, np.newaxis]
    var_raw    = day_sum2 / safe_n[:, np.newaxis] - mean_raw**2
    std_raw    = np.sqrt(np.maximum(var_raw, 0.0))
    climo_mean = smooth_circular(mean_raw, SMOOTH_HALF)
    climo_std  = smooth_circular(std_raw,  SMOOTH_HALF)
    global_mean_std = float(np.nanmean(climo_std))
    std_floor       = 0.02 * global_mean_std
    climo_std       = np.where(climo_std > std_floor, climo_std, std_floor)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        CLIMO_NPZ,
        climo_mean=climo_mean, climo_std=climo_std, lats=lats
    )
    log(f"Climatology saved → {CLIMO_NPZ}")

    ckpt = DATA_DIR / "aam_climo_checkpoint.npz"
    if ckpt.exists():
        ckpt.unlink()


def load_climatology() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if not CLIMO_NPZ.exists():
        log("ERROR: aam_climo.npz not found. Run the build-climo workflow first.", file=sys.stderr)
        sys.exit(1)
    try:
        data = np.load(CLIMO_NPZ)
        return data["climo_mean"], data["climo_std"], data["lats"]
    except Exception as exc:
        log(f"ERROR: could not load climatology: {exc}", file=sys.stderr)
        sys.exit(1)


# ── daily fetch ───────────────────────────────────────────────────────────────
def fetch_recent(window_days: int) -> tuple[np.ndarray, list[date], np.ndarray]:
    today  = date.today()
    start  = today - timedelta(days=window_days + 7)
    months = list(iter_months((start.year, start.month), (today.year, today.month)))

    log(f"Fetching ERA5 for last {window_days} days …")
    lats      = None
    all_dates : list[date]       = []
    all_aam   : list[np.ndarray] = []
    cutoff    = today - timedelta(days=window_days)

    for yr, mo in months:
        log(f"  {yr}-{mo:02d} …")
        try:
            yr_lats, days_list, aam_mo = fetch_month(yr, mo)
        except Exception as exc:
            log(f"  WARNING: could not fetch {yr}-{mo:02d}: {exc}")
            continue
        if lats is None:
            lats = yr_lats
        for i, d in enumerate(days_list):
            if cutoff <= d <= today:
                all_dates.append(d)
                all_aam.append(aam_mo[i])

    if not all_dates:
        log("ERROR: no recent ERA5 data retrieved.", file=sys.stderr)
        sys.exit(1)

    return lats, all_dates, np.array(all_aam)


def zero_poles(lats: np.ndarray, anom: np.ndarray) -> np.ndarray:
    """
    cos²φ is zero at ±90°, so AAM and its climatological spread vanish there
    and the standardised anomaly is 0/0 noise. Set it to zero.
    """
    out = anom.copy()
    out[:, np.abs(lats) > 89.99] = 0.0
    return out


# ── output ────────────────────────────────────────────────────────────────────
def write_output(dates: list[date], lats: np.ndarray, anom: np.ndarray,
                 era5_through: date | None = None) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Relative AAM anomaly by latitude — ERA5 reanalysis + GFS f000 gap-fill",
        "# Source: ECMWF Copernicus CDS (ERA5) + NOAA AWS S3 (GFS f000 analysis)",
        f"# Climatology base: {CLIMO_START}–{CLIMO_END} (31-day centred smoothing)",
        "# Units: standardised sigma departures",
        f"# Generated: {date.today().isoformat()}",
        f"# ERA5 through: {era5_through.isoformat() if era5_through else 'unknown'}",
        "# Gap-fill after that date: GFS analysis, mean of 00/06/12/18Z, ERA5-bias-corrected",
        "# Lats: " + " ".join(f"{lat:.2f}" for lat in lats),
    ]
    for d, row in zip(dates, anom):
        vals = " ".join(f"{v:8.4f}" for v in row)
        lines.append(f"{d.year:04d}.{d.month:02d}.{d.day:02d}  {vals}")
    OUTPUT_TXT.write_text("\n".join(lines) + "\n")
    log(f"Wrote {len(dates)} rows → {OUTPUT_TXT}")


# ── tendency output ───────────────────────────────────────────────────────────
def compute_tendency(dates: list[date], anom: np.ndarray) -> tuple[list[date], np.ndarray]:
    tend       = np.diff(anom, axis=0)
    tend_dates = dates[1:]
    tend       = np.clip(tend, -2.0, 2.0)
    return tend_dates, tend


def write_tendency(dates: list[date], lats: np.ndarray, tend: np.ndarray) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Relative AAM tendency by latitude — ERA5 reanalysis + GFS f000 gap-fill",
        "# Source: ECMWF Copernicus CDS (ERA5) + NOAA AWS S3 (GFS f000 analysis)",
        f"# Climatology base: {CLIMO_START}–{CLIMO_END}",
        "# Units: sigma per day (day-to-day difference of standardised AAM anomaly)",
        f"# Generated: {date.today().isoformat()}",
        "# Lats: " + " ".join(f"{lat:.2f}" for lat in lats),
    ]
    for d, row in zip(dates, tend):
        vals = " ".join(f"{v:8.4f}" for v in row)
        lines.append(f"{d.year:04d}.{d.month:02d}.{d.day:02d}  {vals}")
    TENDENCY_TXT.write_text("\n".join(lines) + "\n")
    log(f"Wrote {len(dates)} tendency rows → {TENDENCY_TXT}")


# ── global tendency ───────────────────────────────────────────────────────────
def compute_global_tendency(
    dates: list[date], lats: np.ndarray, tend: np.ndarray
) -> tuple[list[date], np.ndarray]:
    lats_rad = np.deg2rad(lats)
    cos2     = np.cos(lats_rad) ** 2
    dlat     = np.abs(np.gradient(lats_rad))
    weights  = cos2 * dlat
    weights /= weights.sum()
    global_tend = tend @ weights
    return dates, global_tend


def write_global_tendency(dates: list[date], global_tend: np.ndarray) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Global relative AAM tendency — ERA5 reanalysis + GFS f000 gap-fill",
        "# Source: ECMWF Copernicus CDS (ERA5) + NOAA AWS S3 (GFS f000 analysis)",
        f"# Climatology base: {CLIMO_START}–{CLIMO_END}",
        "# Units: cos²φ-weighted mean sigma/day across all latitudes",
        f"# Generated: {date.today().isoformat()}",
    ]
    for d, v in zip(dates, global_tend):
        lines.append(f"{d.year:04d}.{d.month:02d}.{d.day:02d}  {v:10.6f}")
    GLOBAL_TEND_TXT.write_text("\n".join(lines) + "\n")
    log(f"Wrote {len(dates)} global tendency rows → {GLOBAL_TEND_TXT}")


# ── main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode", choices=["daily", "climo"], default="daily",
        help="'daily' fetches recent data; 'climo' builds the climatology."
    )
    parser.add_argument(
        "--window", type=int, default=WINDOW_DAYS,
        help=f"Rolling window in days for daily mode (default: {WINDOW_DAYS})."
    )
    args = parser.parse_args()

    setup_cds_auth()
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if args.mode == "climo":
        build_climatology()
        return

    # ── daily mode ────────────────────────────────────────────────────────────
    climo_mean, climo_std, climo_lats = load_climatology()
    lats, dates, aam_recent           = fetch_recent(args.window)

    if not np.allclose(climo_lats, lats):
        log("ERROR: climatology lat grid does not match ERA5 data grid.", file=sys.stderr)
        sys.exit(1)

    log("Computing standardised anomalies …")
    anom = np.empty_like(aam_recent)
    for i, d in enumerate(dates):
        doy     = doy365(d) - 1
        anom[i] = (aam_recent[i] - climo_mean[doy]) / climo_std[doy]
    anom = np.clip(anom, -4.0, 4.0)

    # ── GFS f000 gap-fill ─────────────────────────────────────────────────────
    last_era5_date = dates[-1]
    gap_dates, gap_anom = fetch_gfs_gap(
        last_era5_date, climo_lats, climo_mean, climo_std,
        era5_obs={d: zero_poles(lats, anom[i:i + 1])[0] for i, d in enumerate(dates)},
    )

    # Merge ERA5 + gap-fill
    if gap_dates:
        all_dates = dates + gap_dates
        all_anom  = np.vstack([anom, gap_anom])
        log(f"Merged ERA5 ({len(dates)} days) + GFS gap-fill ({len(gap_dates)} days) "
            f"= {len(all_dates)} total days.")
    else:
        all_dates = dates
        all_anom  = anom

    all_anom = zero_poles(lats, all_anom)

    write_output(all_dates, lats, all_anom, era5_through=last_era5_date)

    # Global observed AAM (cos²φ-weighted)
    lats_rad   = np.deg2rad(lats)
    cos2_w     = np.cos(lats_rad) ** 2
    dlat_w     = np.abs(np.gradient(lats_rad))
    weights_g  = cos2_w * dlat_w
    weights_g /= weights_g.sum()
    global_aam = all_anom @ weights_g
    g_lines    = [
        "# Global relative AAM anomaly — ERA5 reanalysis + GFS f000 gap-fill",
        "# Units: cos²φ-weighted mean sigma",
        f"# Generated: {date.today().isoformat()}",
        "# Cols: date  sigma",
    ]
    for d, v in zip(all_dates, global_aam):
        g_lines.append(f"{d.year:04d}.{d.month:02d}.{d.day:02d}  {v:10.6f}")
    GLOBAL_AAM_TXT.write_text("\n".join(g_lines) + "\n")
    log(f"Wrote global AAM → {GLOBAL_AAM_TXT}")

    log("Computing AAM tendency …")
    tend_dates, tend = compute_tendency(all_dates, all_anom)
    write_tendency(tend_dates, lats, tend)

    log("Computing global tendency …")
    gtend_dates, global_tend = compute_global_tendency(tend_dates, lats, tend)
    write_global_tendency(gtend_dates, global_tend)

    log("Done.")


if __name__ == "__main__":
    main()
