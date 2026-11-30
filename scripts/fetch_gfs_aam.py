#!/usr/bin/env python3
"""
fetch_gfs_aam.py
────────────────────────────────────────────────────────────────────────────────
7-day GEFS relative AAM forecast by latitude, on the same footing as the ERA5
observed series so the two join without a seam.

SOURCE   NOAA GEFS, 00Z cycle, AWS open data (noaa-gefs-pds), 0.5 deg pgrb2a.

MEAN     'geavg' (NOAA's 31-member ensemble mean). AAM is linear in u, so the
         AAM of the mean wind equals the mean of the members' AAM. Falls back
         to the mean of the members fetched for the spread.
SPREAD   gec00 + gep01..gep21 (22 members), std dev across members.

MATCHING ERA5 (each item measured by scripts/aam_seam_diag.py, Nov 2026)
  1. Levels: GEFS publishes 12 of ERA5's 15 levels (no 20/150/600 hPa). Wind is
     interpolated in log-p onto the 15 ERA5 levels and integrated with ERA5's
     layer weights (aam_core.aam_column). The old 12-level integral carried a
     -0.16 sigma global bias (-0.29 sigma in the tropics).
  2. Daily mean: valid times 00/06/12/18Z of each date, like ERA5. The old
     06/12/00Z(+1) sampling skipped 18Z and aliased the atmospheric tides.
  3. Model bias: what remains is learned per latitude and per lead day from
     past GEFS forecasts checked against ERA5 (data/aam_bias_state.npz, seeded
     by scripts/aam_backfill.py) and subtracted at every lead. This replaces
     the old linear ramp, which pinned day 1 to the observed row and decayed the
     correction to zero by day 7: that re-introduced the full bias at day 7 and
     injected a fake trend (offset / 6 per day) into the tendency forecast.

OUTPUT   data/aam_fcst_{mean,std,global,tend_mean,tend_std,global_tend}_latest.txt
         (formats unchanged, so the viewers keep working).
────────────────────────────────────────────────────────────────────────────────
"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aam_core as core  # noqa: E402

N_MEMBERS = 22
SPREAD_HOURS = (6, 18)        # spread is a difference across members, so two
                              # snapshots per day are enough and keep runs short

DATA = core.DATA_DIR
FCST_MEAN_TXT = DATA / "aam_fcst_mean_latest.txt"
FCST_STD_TXT = DATA / "aam_fcst_std_latest.txt"
FCST_GLOBAL_TXT = DATA / "aam_fcst_global_latest.txt"
FCST_TEND_MEAN_TXT = DATA / "aam_fcst_tend_mean_latest.txt"
FCST_TEND_STD_TXT = DATA / "aam_fcst_tend_std_latest.txt"
FCST_GLOBAL_TEND_TXT = DATA / "aam_fcst_global_tend_latest.txt"


def log(msg):
    print(msg, flush=True)


def latest_init() -> date:
    """Newest 00Z cycle whose last needed geavg file is published."""
    last = core.lead_hours(core.N_LEADS)[-1]
    now = datetime.now(timezone.utc).date()
    for back in range(3):
        d = now - timedelta(days=back)
        try:
            if requests.head(core.gefs_url(d, "geavg", last) + ".idx", timeout=10).status_code == 200:
                log(f"Using GEFS cycle {d:%Y-%m-%d} 00Z")
                return d
        except Exception:  # noqa: BLE001
            pass
    raise RuntimeError("No complete recent 00Z GEFS cycle on AWS.")


def member_spread(init, climo_mean, climo_std, lats):
    """(N_LEADS, nlat) ensemble std dev in sigma, NaN where too few members."""
    names = ["gec00"] + [f"gep{m:02d}" for m in range(1, N_MEMBERS)]
    jobs = [((mem, L, h), core.gefs_url(init, mem, 24 * (L - 1) + h), core.GEFS_LEVELS_HPA)
            for mem in names for L in range(1, core.N_LEADS + 1) for h in SPREAD_HOURS]
    log(f"Fetching {len(jobs)} member files for the spread …")
    res = core.fetch_aam_many(jobs, lats, workers=8, log=log)
    spread = np.full((core.N_LEADS, len(lats)), np.nan)
    member_mean = np.full((core.N_LEADS, len(lats)), np.nan)
    for L in range(1, core.N_LEADS + 1):
        daily = []
        for mem in names:
            rows = [res.get((mem, L, h)) for h in SPREAD_HOURS]
            if all(r is not None for r in rows):
                daily.append(np.mean(rows, axis=0))
        if len(daily) >= 5:
            stack = np.array(daily)
            i = core.doy_index(init + timedelta(days=L - 1))
            with np.errstate(divide="ignore", invalid="ignore"):
                s = stack.std(axis=0, ddof=1) / climo_std[i]
                m = (stack.mean(axis=0) - climo_mean[i]) / climo_std[i]
            s[~np.isfinite(s)] = 0.0
            m[~np.isfinite(m)] = 0.0
            spread[L - 1] = core.zero_poles(lats, s)
            member_mean[L - 1] = core.zero_poles(lats, m)
        log(f"  lead {L}: {len(daily)}/{N_MEMBERS} members")
    return spread, member_mean


def write_rows(path, header, dates, arr):
    lines = list(header)
    for d, row in zip(dates, arr):
        lines.append(f"{d:%Y.%m.%d}  " + " ".join(f"{v:8.4f}" for v in row))
    path.write_text("\n".join(lines) + "\n")
    log(f"Wrote {len(dates)} rows -> {path.name}")


def main():
    climo_mean, climo_std, lats = core.load_climo()
    obs, era5_through = core.read_obs()
    state = core.load_state()
    nlat = len(lats)

    init = latest_init()
    log("Fetching the GEFS ensemble mean (geavg), 4 snapshots per day …")
    raw = core.gefs_init_raw([init], "geavg", climo_mean, climo_std, lats, log=log).get(init)
    spread, member_mean = member_spread(init, climo_mean, climo_std, lats)

    if raw is None:
        raw = np.full((core.N_LEADS, nlat), np.nan)
    missing = ~np.all(np.isfinite(raw), axis=1)
    if missing.any():
        log(f"geavg incomplete for leads {list(np.where(missing)[0] + 1)} — using member mean there.")
        raw[missing] = member_mean[missing]
    good = np.all(np.isfinite(raw), axis=1)
    if not good.any():
        print("ERROR: no GEFS data retrieved.", file=sys.stderr)
        sys.exit(1)

    # remember today's raw forecast so future runs can verify it against ERA5
    if not missing.any():
        state["gefs"][init] = raw.copy()
        core.save_state(state, nlat, datetime.now(timezone.utc).date())

    bias, counts = core.gefs_lead_bias(state, obs, era5_through, nlat)
    log("Bias pairs per lead: " + ", ".join(f"d{L + 1}:{n}" for L, n in enumerate(counts)))
    w = core.cos2_weights(lats)
    log("Global bias removed per lead (sigma): " +
        ", ".join(f"{b:+.3f}" for b in bias @ w))

    mean = np.clip(raw - bias, -4.0, 4.0)
    mean = core.zero_poles(lats, mean)
    std = np.clip(np.nan_to_num(spread, nan=0.0), 0.0, 2.0)

    keep = np.where(good)[0]
    dates = [init + timedelta(days=int(L)) for L in keep]
    mean, std = mean[keep], std[keep]

    corrected = min(counts) >= core.MIN_N if counts else False
    note = (f"lead-dependent GEFS-minus-ERA5 bias removed (pairs per lead: "
            f"{', '.join(str(n) for n in counts)}; ERA5 through {era5_through})"
            if any(n >= core.MIN_N for n in counts) else
            "none yet (too few past forecasts verified against ERA5)")
    header = [
        "# GFS Ensemble (GEFS) relative AAM forecast anomaly",
        "# Source: NOAA GEFS 00Z via AWS open data; mean = geavg, spread = 22 members",
        "# Vertical: 12 GEFS levels interpolated (log-p) to the 15 ERA5 levels",
        "# Daily mean: valid 00/06/12/18Z (mean); 06/18Z (spread)",
        f"# Bias correction: {note}",
        "# Units: standardised sigma departures from ERA5 1980-2010 climatology",
        f"# Init: {init.isoformat()} 00Z",
        f"# Generated: {date.today().isoformat()}",
        "# Lats: " + " ".join(f"{lat:.2f}" for lat in lats),
    ]
    write_rows(FCST_MEAN_TXT, header + ["# Field: Ensemble mean"], dates, mean)
    write_rows(FCST_STD_TXT, header + ["# Field: Ensemble std dev"], dates, std)

    gm, gs = mean @ w, std @ w
    lines = ["# GEFS global relative AAM forecast",
             "# Units: cos2phi-weighted mean sigma / std sigma",
             f"# Bias correction: {note}",
             f"# Generated: {date.today().isoformat()}",
             "# Cols: date  mean_sigma  std_sigma"]
    lines += [f"{d:%Y.%m.%d}  {m:10.6f}  {s:10.6f}" for d, m, s in zip(dates, gm, gs)]
    FCST_GLOBAL_TXT.write_text("\n".join(lines) + "\n")

    if len(dates) > 1:
        tmean = np.clip(np.diff(mean, axis=0), -2.0, 2.0)
        tstd = np.clip(np.abs(np.diff(std, axis=0)), 0.0, 1.0)
        tdates = dates[1:]
        th = ["# GEFS relative AAM tendency forecast by latitude",
              "# Units: sigma/day",
              f"# Generated: {date.today().isoformat()}",
              "# Lats: " + " ".join(f"{lat:.2f}" for lat in lats)]
        write_rows(FCST_TEND_MEAN_TXT, th, tdates, tmean)
        write_rows(FCST_TEND_STD_TXT, th, tdates, tstd)
        lines = ["# GEFS global relative AAM tendency forecast",
                 "# Units: sigma/day",
                 f"# Generated: {date.today().isoformat()}",
                 "# Cols: date  mean_sigma  std_sigma"]
        lines += [f"{d:%Y.%m.%d}  {m:10.6f}  {s:10.6f}"
                  for d, m, s in zip(tdates, tmean @ w, tstd @ w)]
        FCST_GLOBAL_TEND_TXT.write_text("\n".join(lines) + "\n")

    if not corrected:
        log("NOTE: some leads used a borrowed or zero bias; run aam_backfill to seed history.")
    log("Done.")


if __name__ == "__main__":
    main()
