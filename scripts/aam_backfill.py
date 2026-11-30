#!/usr/bin/env python3
"""
aam_backfill.py - seed data/aam_bias_state.npz from NOAA's archives so the
GEFS and GFS bias corrections work from day one, then report an honest
hold-out test of the correction.

Run after fetch_aam_latlon.py (so aam_lat_latest.txt carries its "ERA5 through"
line). Fetches, in parallel:
  - GFS analyses 00/06/12/18Z for every day in the ERA5 window not yet stored
  - GEFS geavg (all 7 lead days, 4 snapshots each) for each 00Z init in the
    last --days days not yet stored

Hold-out test: the bias is learned only from inits at least 14 days before
ERA5's last date, then applied to the later inits, so the improvement shown is
what the correction does on forecasts it never saw.
"""
import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aam_core as core  # noqa: E402


def log(m):
    print(m, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=50)
    args = ap.parse_args()

    climo_mean, climo_std, lats = core.load_climo()
    obs, era5_through = core.read_obs()
    if era5_through is None:
        sys.exit("aam_lat_latest.txt has no 'ERA5 through' line; run fetch_aam_latlon.py first.")
    st = core.load_state()
    today = datetime.now(timezone.utc).date()
    w = core.cos2_weights(lats)

    gfs_days = [d for d in sorted(obs) if d <= era5_through and d not in st["gfs"]]
    log(f"GFS analyses to fetch: {len(gfs_days)} days")
    st["gfs"].update(core.gfs_days_raw(gfs_days, climo_mean, climo_std, lats, log=log))
    core.save_state(st, len(lats), today)

    inits = [today - timedelta(days=k) for k in range(args.days, 0, -1)]
    inits = [i for i in inits if i not in st["gefs"]]
    log(f"GEFS inits to fetch: {len(inits)}")
    for k in range(0, len(inits), 5):           # save progress every 5 inits
        chunk = inits[k:k + 5]
        st["gefs"].update(core.gefs_init_raw(chunk, "geavg", climo_mean, climo_std, lats, log=log))
        core.save_state(st, len(lats), today)
        log(f"  stored inits through {chunk[-1]}  ({len(st['gefs'])} total)")

    # ── hold-out test ────────────────────────────────────────────────────────
    cutoff = era5_through - timedelta(days=14)
    bias, counts = core.gefs_lead_bias(st, obs, era5_through, len(lats), exclude_after=cutoff)
    log(f"\nHOLD-OUT TEST: bias learned from inits <= {cutoff} (pairs/lead {counts}),")
    log("applied to later inits verified against ERA5 (sigma):")
    log("lead  n   raw_global_bias  corr_global_bias  raw_lat_rms  corr_lat_rms")
    for L in range(core.N_LEADS):
        raw_d, cor_d = [], []
        for init, arr in st["gefs"].items():
            v = init + timedelta(days=L)
            if init > cutoff and v in obs and v <= era5_through and np.all(np.isfinite(arr[L])):
                raw_d.append(arr[L] - obs[v])
                cor_d.append(arr[L] - bias[L] - obs[v])
        if not raw_d:
            log(f"d{L + 1}    0")
            continue
        r, c = np.array(raw_d), np.array(cor_d)
        log(f"d{L + 1}  {len(r):3d}   {np.mean(r @ w):+.3f}            {np.mean(c @ w):+.3f}"
            f"            {np.sqrt(np.mean(r ** 2)):.3f}        {np.sqrt(np.mean(c ** 2)):.3f}")

    gb, n = core.gfs_analysis_bias(st, obs, cutoff, len(lats))
    rd = [st["gfs"][d] - obs[d] for d in st["gfs"] if d in obs and cutoff < d <= era5_through]
    if rd:
        r = np.array(rd)
        c = r - gb
        log(f"\nGFS gap-fill hold-out ({len(r)} days, bias from {n}): global bias "
            f"{np.mean(r @ w):+.3f} -> {np.mean(c @ w):+.3f}; lat rms "
            f"{np.sqrt(np.mean(r ** 2)):.3f} -> {np.sqrt(np.mean(c ** 2)):.3f}")
    log("Backfill done.")


if __name__ == "__main__":
    main()
