#!/usr/bin/env python3
"""
aam_seam_diag.py - one-off diagnostic for the ERA5 / GEFS seam.

Compares, against the ERA5 rows already in data/aam_lat_latest.txt, the
relative AAM anomaly computed from NOAA GFS / GEFS analyses in several ways:

  gfs00_15   GFS f000, 00Z only, ERA5's 15 levels   (the current gap-fill)
  gfs4_15    GFS f000, mean of 00/06/12/18Z, 15 levels
  gfs4_12    as gfs4_15 but only GEFS's 12 levels, naive dp (current GEFS method)
  gfs4_12i   GEFS's 12 levels, log-p interpolated back to the 15 ERA5 levels
  gefs4_12i  GEFS ensemble-mean (geavg) f000/f006/f012/f018 from the 00Z cycle,
             12 levels interpolated to 15 (what the fixed forecast will do at day 1)

and prints mean bias (method - ERA5) and RMS, globally and by latitude band.
Read-only: writes nothing to data/.
"""
import sys
import tempfile
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aam_core import (ERA5_LEVELS_HPA, GEFS_LEVELS_HPA, aam_column,  # noqa: E402
                      fetch_ugrd, load_climo, read_obs)

GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"


def gfs_url(d, hh):
    return f"{GFS}/gfs.{d:%Y%m%d}/{hh:02d}/atmos/gfs.t{hh:02d}z.pgrb2.0p50.f000"


def geavg_url(d, fxx):
    return f"{GEFS}/gefs.{d:%Y%m%d}/00/atmos/pgrb2ap5/geavg.t00z.pgrb2a.0p50.f{fxx:03d}"


def main():
    climo_mean, climo_std, lats = load_climo()
    obs, era5_through = read_obs()
    if era5_through is None:
        era5_through = max(obs) - timedelta(days=8)
    days = sorted(d for d in obs if d <= era5_through)[-21:]
    print(f"ERA5 comparison days: {days[0]} .. {days[-1]} ({len(days)})", flush=True)

    jobs = []
    for d in days:
        for hh in (0, 6, 12, 18):
            jobs.append(("gfs", d, hh, gfs_url(d, hh)))
        for fxx in (0, 6, 12, 18):
            jobs.append(("gefs", d, fxx, geavg_url(d, fxx)))

    def run(job):
        kind, d, h, url = job
        try:
            levels = ERA5_LEVELS_HPA if kind == "gfs" else GEFS_LEVELS_HPA
            return job, fetch_ugrd(url, levels)
        except Exception as exc:  # noqa: BLE001
            print(f"  fail {kind} {d} {h}: {exc}", flush=True)
            return job, None

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(run, jobs))

    store = {}
    for (kind, d, h, _), res in results:
        if res is not None:
            store[(kind, d, h)] = res

    methods = {k: {} for k in ("gfs00_15", "gfs4_15", "gfs4_12", "gfs4_12i", "gefs4_12i")}
    for d in days:
        doy = min(d.timetuple().tm_yday, 365) - 1

        def anom(aam):
            return (aam - climo_mean[doy]) / climo_std[doy]

        g = [store.get(("gfs", d, hh)) for hh in (0, 6, 12, 18)]
        if all(x is not None for x in g):
            per = {k: [] for k in ("15", "12", "12i")}
            for glats, levs, u in g:
                per["15"].append(aam_column(glats, levs, u, lats, mode="native"))
                keep = np.isin(levs, GEFS_LEVELS_HPA)
                per["12"].append(aam_column(glats, levs[keep], u[keep], lats, mode="native"))
                per["12i"].append(aam_column(glats, levs[keep], u[keep], lats, mode="interp15"))
            methods["gfs00_15"][d] = anom(per["15"][0])
            methods["gfs4_15"][d] = anom(np.mean(per["15"], axis=0))
            methods["gfs4_12"][d] = anom(np.mean(per["12"], axis=0))
            methods["gfs4_12i"][d] = anom(np.mean(per["12i"], axis=0))
        e = [store.get(("gefs", d, f)) for f in (0, 6, 12, 18)]
        if all(x is not None for x in e):
            methods["gefs4_12i"][d] = anom(np.mean(
                [aam_column(a, b, c, lats, mode="interp15") for a, b, c in e], axis=0))

    w = np.cos(np.deg2rad(lats)) ** 2
    w = w / w.sum()
    bands = [("60-90N", lats >= 60), ("30-60N", (lats >= 30) & (lats < 60)),
             ("0-30N", (lats >= 0) & (lats < 30)), ("0-30S", (lats < 0) & (lats > -30)),
             ("30-60S", (lats <= -30) & (lats > -60)), ("60-90S", lats <= -60)]
    print("\nmethod      n   global_bias  global_rms | band mean bias (sigma)", flush=True)
    for name, rows in methods.items():
        ds = [d for d in rows if d in obs]
        if not ds:
            print(f"{name:10s}  0   (no data)")
            continue
        diff = np.array([rows[d] - obs[d] for d in ds])
        diff[:, np.abs(lats) > 89.99] = 0.0
        gb = diff @ w
        bands_s = "  ".join(f"{b}:{diff[:, m].mean():+.2f}" for b, m in bands)
        rms_lat = np.sqrt((diff ** 2).mean())
        print(f"{name:10s} {len(ds):2d}   {gb.mean():+.3f}       {np.sqrt((gb**2).mean()):.3f}"
              f"   | {bands_s}   lat-rms:{rms_lat:.2f}", flush=True)


if __name__ == "__main__":
    main()
