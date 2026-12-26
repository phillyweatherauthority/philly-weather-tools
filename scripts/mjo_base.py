#!/usr/bin/env python3
"""One-time reference for the MJO index (RMM, Wheeler and Hendon 2004) -> mjo_base.npz

Tropical-band (15S-15N) daily 850 and 200 mb zonal wind (ERA5) and OLR (NOAA interpolated):
seasonal cycle for 1991-2020, and the index's two spatial patterns. The patterns are recovered by
regressing observed anomalies on the published daily index, then checked by projecting the
observations back and comparing with it.
"""
import re
import sys
import time
from datetime import date, timedelta

import numpy as np
import requests

sys.path.insert(0, "scripts")
import pattern_drivers as pd  # noqa: E402
from pattern_drivers import arr, design, fit, lat_slice, LATS, LONS, PSL  # noqa: E402

SCALE = {"olr": 15.1, "u850": 1.81, "u200": 4.81}          # W/m2 and m/s, from the 2004 paper
JS = lat_slice(-15, 15)
W = np.cos(np.radians(LATS[JS]))
W /= W.sum()
Y0, Y1 = 1991, 2025
log = lambda m: print(m, flush=True)                        # noqa: E731


def published():
    for u in ("http://www.bom.gov.au/climate/mjo/graphics/rmm.74toRealtime.txt", "http://www.bom.gov.au/clim_data/IDCKGEM000/rmm.74toRealtime.txt",
              "https://www.bom.gov.au/climate/mjo/graphics/rmm.74toRealtime.txt"):
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) phillyweatherauthority.com"}, timeout=90)
            rows = [x.split() for x in r.text.splitlines() if re.match(r"\s*(19|20)\d\d\s+\d+\s+\d+\s", x)]
            log(f"{u} {r.status_code} {len(rows)}")
            if len(rows) > 10000:
                return {date(int(q[0]), int(q[1]), int(q[2])): (float(q[3]), float(q[4])) for q in rows if abs(float(q[3])) < 50}
        except Exception as e:                              # noqa: BLE001
            log(f"{u} {str(e)[:100]}")
    raise SystemExit("no published RMM")


def main():
    pub = published()
    log(f"published {min(pub)} to {max(pub)}")
    import io
    import tempfile
    import xarray as xr
    from netCDF4 import Dataset, num2date
    ds = xr.open_zarr("gs://weatherbench2/datasets/era5/1959-2022-6h-64x32_equiangular_conservative.zarr", storage_options={"token": "anon"}, consolidated=True)
    q = ds["u_component_of_wind"].sel(level=[850, 200], time=slice(f"{Y0}-01-01", "2022-12-31"))
    lat = q.latitude.values
    q = q.sel(latitude=[v for v in lat if abs(v) < 15.5]).load()
    log(f"ERA5 {q.shape} {q.time.values[0]} {q.time.values[-1]} lats {q.latitude.values}")
    q = q.resample(time="1D").mean()
    days = [date.fromisoformat(str(t)[:10]) for t in q.time.values]
    w = np.cos(np.radians(q.latitude.values))
    q = q.transpose("time", "level", "latitude", "longitude")
    b = np.einsum("j,tkjx->tkx", w / w.sum(), q.values)
    grid = lambda a: np.stack([np.interp(LONS, q.longitude.values, r, period=360) for r in a])      # noqa: E731
    lv = list(q.level.values)
    u = {"u850": grid(b[:, lv.index(850)]), "u200": grid(b[:, lv.index(200)])}
    f = tempfile.mktemp(suffix=".nc")
    for t in range(12):
        try:
            with requests.get("https://downloads.psl.noaa.gov/Datasets/interp_OLR/olr.day.mean.nc", stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(f, "wb") as fh:
                    for c in r.iter_content(1 << 20):
                        fh.write(c)
            break
        except Exception as e:                              # noqa: BLE001
            log(f"OLR file: {str(e)[:100]}")
            time.sleep(60)
    with Dataset(f) as nc:
        ts = num2date(nc["time"][:], nc["time"].units)
        td = [date(t.year, t.month, t.day) for t in ts]
        i0 = td.index(date(Y0, 1, 1))
        lat = np.asarray(nc["lat"][:], float)
        jj = np.where(np.abs(lat) <= 15.01)[0]
        w = np.cos(np.radians(lat[jj]))
        a = arr(nc["olr"][i0:, jj[0]:jj[-1] + 1, :])
        a[(a < 50) | (a > 400)] = np.nan
        ol, od = np.nanmean(a * w[None, :, None], 1) / w.mean(), td[i0:]
    log(f"OLR {od[0]} to {od[-1]}")
    u["olr"] = np.full_like(u["u850"], np.nan)
    pos = {d: i for i, d in enumerate(days)}
    for d, row in zip(od, ol):
        if d in pos:
            u["olr"][pos[d]] = row
    doy = np.array([d.timetuple().tm_yday for d in days], float)
    base = np.array([d.year <= 2020 for d in days])
    out, z = {}, []
    for k in ("olr", "u850", "u200"):
        c = fit(doy[base], u[k][base])
        out["clim_" + k] = c
        an = u[k] - design(doy) @ c
        cs = np.nancumsum(np.vstack([np.zeros((1, 144)), an]), 0)
        run = np.full_like(an, np.nan)
        run[120:] = an[120:] - (cs[120:-1] - cs[:-121]) / 120
        z.append(run / SCALE[k])
    X = np.concatenate(z, 1)
    ok = np.array([d in pub for d in days]) & np.isfinite(X).all(1)
    R = np.array([pub.get(d, (np.nan, np.nan)) for d in days])
    tr = ok & np.array([d.year % 2 == 1 for d in days])
    te = ok & ~tr
    for name, sel in (("odd years", tr), ("all", ok)):
        E = np.linalg.lstsq(R[sel], X[sel], rcond=None)[0]                            # 2 x 432: anomaly per unit index
        E /= np.linalg.norm(E, axis=1, keepdims=True)
        pc = X @ np.linalg.inv(E @ E.T @ np.eye(2)).T @ np.eye(2) if False else X @ E.T
        s = [np.polyfit(pc[sel, i], R[sel, i], 1)[0] for i in range(2)]
        pr = pc * s
        chk = te if name == "odd years" else ok
        for i in range(2):
            log(f"{name}: RMM{i + 1} r={np.corrcoef(pr[chk, i], R[chk, i])[0, 1]:.3f} rmse={np.sqrt(np.mean((pr[chk, i] - R[chk, i]) ** 2)):.2f} sd={pr[chk, i].std():.2f}/{R[chk, i].std():.2f}")
        log(f"  E1.E2={E[0] @ E[1]:.3f}  scale={s}")
    # winds only, for days with no cloud data
    out.update(eof=E.astype(np.float32), amp=np.array(s), days=np.array([int(f"{d:%Y%m%d}") for d in days]), scale=np.array([SCALE[k] for k in ("olr", "u850", "u200")]),
               **{"obs_" + k: v.astype(np.float32) for k, v in u.items()})
    np.savez_compressed("mjo_base.npz", **out)
    last = [d for d in days if d in pub][-1]
    log(f"last published day in range {last} {pub[last]}, ours {pr[pos[last]]}")
    np.savetxt("rmm_pub_tail.txt", [[int(f"{d:%Y%m%d}"), *pub[d]] for d in sorted(pub)[-800:]], fmt=["%d", "%.4f", "%.4f"])


main()
