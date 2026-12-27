#!/usr/bin/env python3
"""One-time reference for the six-week vortex charts: ERA5 every fifth day, 1991-2020 (ARCO-ERA5).

  strat_base.py part Y1 Y2     wind around 60N and polar-cap (60-90N) mean height, 18 levels
  strat_base.py join DIR       -> strat_base.npz
"""
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

LEV = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 70, 50, 30, 10, 5, 2]


def part(y1, y2):
    import xarray as xr
    ds = xr.open_zarr("gs://gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3", chunks=None, storage_options={"token": "anon"}, consolidated=True)
    days = [datetime(y, 1, 1) + timedelta(days=5 * i) for y in range(y1, y2 + 1) for i in range(73)]

    def one(d):
        for n in range(4):
            try:
                u = ds["u_component_of_wind"].sel(time=d).load().sel(latitude=60, level=LEV).mean("longitude").values
                z = ds["geopotential"].sel(time=d).load().sel(latitude=slice(90, 60), level=LEV).mean("longitude")
                w = np.cos(np.radians(z.latitude.values))
                return d, u, (z.values * w).sum(-1) / w.sum() / 9.80665
            except Exception as e:  # noqa: BLE001
                print(d, str(e)[:100], flush=True)
        raise SystemExit(f"could not read {d}")

    with ThreadPoolExecutor(3) as ex:
        res = list(ex.map(one, days))
    np.savez_compressed(f"base_{y1}.npz", day=[f"{r[0]:%Y%m%d}" for r in res], u60=np.float32([r[1] for r in res]), pcz=np.float32([r[2] for r in res]))
    print(len(res), res[0][1][-3], res[0][2][5], flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "part":
        part(int(sys.argv[2]), int(sys.argv[3]))
    else:
        f = [np.load(x) for x in sorted(Path(sys.argv[2]).rglob("base_*.npz"))]
        np.savez_compressed("strat_base.npz", lev=LEV, **{k: np.concatenate([x[k] for x in f]) for k in ("day", "u60", "pcz")})
        print(sum(len(x["day"]) for x in f), "days")
