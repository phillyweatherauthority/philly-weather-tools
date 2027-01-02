#!/usr/bin/env python3
"""Which past winter days looked most like this one?

  analog.py load 1959 1966     every 6 hours, Nov-Apr, on a 1.5-degree grid (WeatherBench copy of ERA5) -> out/c_1959.npz
  analog.py search 2016-01-23T12   rank them all, test the method on every winter day -> out/short.json
  analog.py fine 0 10          the shortlist again at ERA5's own 0.25 degrees (part 0 of 10) -> out/f_0.npz
  analog.py rank               final list, both ways, with what fell in Philadelphia, and maps of the best
"""
import glob
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
W = {"z500": .25, "mslp": .20, "t850": .15, "vort500": .10, "jet250": .10, "rh700": .05, "wind850": .05, "t925": .05, "w700": .05}
F = list(W)
STAGE = {-24: .1, -12: .2, 0: .4, 12: .2, 24: .1}
OUT = Path("out")
log = lambda s: print(s, flush=True)      # noqa: E731


def fields(z5, p, t8, u5, v5, u2, v2, q7, t7, u8, v8, t9, w7, lat, lon):
    """The nine compared fields from raw ones, arrays (..., lat, lon), lat north to south."""
    dy = np.gradient(np.radians(lat)) * 6.371e6
    dx = np.gradient(np.radians(lon))[None, :] * 6.371e6 * np.cos(np.radians(lat))[:, None]
    vort = np.gradient(v5, axis=-1) / dx - np.gradient(u5, axis=-2) / dy[:, None]
    es = 611.2 * np.exp(17.67 * (t7 - 273.15) / (t7 - 29.65))
    rh = np.clip(q7 * 70000 / (0.622 + 0.378 * q7) / es * 100, 0, 105)
    return np.stack([z5 / 98.0665, p / 100, t8 - 273.15, vort * 1e5, np.hypot(u2, v2), rh, np.hypot(u8, v8), t9 - 273.15, w7 * 10], axis=-3).astype(np.float32)


def load(y0, y1):
    import xarray as xr
    ds = xr.open_zarr("gs://weatherbench2/datasets/era5/1959-2023_01_10-6h-240x121_equiangular_with_poles_conservative.zarr", storage_options={"token": "anon"}, chunks=None)
    if y0 == 1959:
        log(str(ds.sizes) + str(ds["geopotential"].encoding.get("chunks")))
    lat, lon = ds.latitude.values, ds.longitude.values
    la, lo = np.where((lat >= 25) & (lat <= 55.1))[0], np.where((lon >= 255) & (lon <= 305.1))[0]
    flip = lat[la][0] < lat[la][-1]
    T, X = [], []
    for y in range(y0, y1 + 1):
        t0 = time.time()
        d = ds.sel(time=slice(f"{y}-10-30", f"{y + 1}-05-02"))
        if not d.sizes["time"]:
            continue

        def g(n, lv=None):
            a = d[n]
            if lv:
                a = a.sel(level=lv)
            a = a.isel(latitude=la, longitude=lo).transpose("time", *(["level"] if lv else []), "latitude", "longitude").values
            return a[..., ::-1, :] if flip else a
        with ThreadPoolExecutor(7) as ex:
            r = {k: ex.submit(g, *a) for k, a in {"z": ("geopotential", [500]), "p": ("mean_sea_level_pressure",), "t": ("temperature", [700, 850, 925]), "u": ("u_component_of_wind", [250, 500, 850]), "v": ("v_component_of_wind", [250, 500, 850]), "q": ("specific_humidity", [700]), "w": ("vertical_velocity", [700])}.items()}
            r = {k: v.result() for k, v in r.items()}
        LA = lat[la][::-1] if flip else lat[la]
        X.append(fields(r["z"][:, 0], r["p"], r["t"][:, 1], r["u"][:, 1], r["v"][:, 1], r["u"][:, 0], r["v"][:, 0], r["q"][:, 0], r["t"][:, 0], r["u"][:, 2], r["v"][:, 2], r["t"][:, 2], r["w"][:, 0], LA, lon[lo]))
        T.append(d.time.values.astype("datetime64[h]"))
        log(f"{y}: {X[-1].shape} {time.time() - t0:.0f} s")
    np.savez_compressed(OUT / f"c_{y0}.npz", t=np.concatenate(T), x=np.concatenate(X).astype(np.float32), lat=LA, lon=lon[lo] - 360)


def weight(lat, lon):
    """Everything counts, the Northeast counts most."""
    LA, LO = np.meshgrid(lat, lon, indexing="ij")
    w = np.cos(np.radians(LA)) * (0.25 + np.exp(-((LA - 39.9) / 9) ** 2 / 2 - ((LO + 76) * .77 / 11) ** 2 / 2))
    return (w / w.sum()).astype(np.float32)


def season(t):
    d = (t - t.astype("datetime64[Y]")).astype("timedelta64[h]").astype(float) / 24
    a = 2 * np.pi * d / 365.25
    return np.stack([np.ones_like(a), np.cos(a), np.sin(a), np.cos(2 * a), np.sin(2 * a)], 1).astype(np.float32)


def sims(A, B, w):
    """Half pattern correlation, half closeness in size, for every row of A against every row of B (departures from normal, in standard deviations)."""
    s = np.sqrt(w.ravel())
    a, b = A.reshape(len(A), -1) * s, B.reshape(len(B), -1) * s
    ab, aa, bb = a @ b.T, (a * a).sum(1)[:, None], (b * b).sum(1)[None]
    ma, mb = (a @ s)[:, None], (b @ s)[None]
    cor = (ab - ma * mb) / np.sqrt(np.maximum((aa - ma ** 2) * (bb - mb ** 2), 1e-9))
    return .5 * cor + .5 * (1 - np.sqrt(np.maximum(aa + bb - 2 * ab, 0) / 2))


def snowfall():
    import requests
    z = requests.post("https://data.rcc-acis.org/StnData", json={"sid": "PHLthr", "sdate": "1959-10-01", "edate": "2027-01-01", "elems": [{"name": "snow"}, {"name": "pcpn"}]}, timeout=120).json()["data"]
    f = lambda v: np.nan if v == "M" else 0.0 if v in ("T", "S") else float(v.rstrip("A"))      # noqa: E731
    return {d: (f(s), f(p)) for d, s, p in z}


def fell(S, t):
    """Snow and liquid on the day and the days either side."""
    d = t.astype("datetime64[D]")
    r = np.array([S.get(str(d + k), (np.nan, np.nan)) for k in (-1, 0, 1)])
    return np.nansum(r[:, 0]), np.nansum(r[:, 1])


def best(score, t, n, avoid=None, gap=5):
    out = []
    for i in np.argsort(-score):
        if not np.isfinite(score[i]):
            break
        if (avoid is None or abs((t[i] - avoid).astype(int)) > 240) and all(abs((t[i] - t[k]).astype(int)) > gap * 24 for k in out):
            out.append(int(i))
            if len(out) == n:
                break
    return out


def search(target):
    f = [np.load(p) for p in sorted(glob.glob("out/**/c_*.npz", recursive=True))]
    lat, lon = f[0]["lat"], f[0]["lon"]
    t, x = np.concatenate([a["t"] for a in f]), np.concatenate([a["x"] for a in f])
    o = np.argsort(t)
    t, x = t[o], x[o]
    bad = ~np.isfinite(x).all((1, 2, 3))
    t, x = t[~bad], x[~bad]
    log(f"{len(t)} maps, {t[0]} to {t[-1]}, {bad.sum()} dropped, grid {x.shape[2:]}")
    D, w = season(t), weight(lat, lon)
    coef = np.linalg.lstsq(D, x.reshape(len(t), -1), rcond=None)[0].astype(np.float32)
    for i in range(0, len(t), 4000):
        x[i:i + 4000] -= (D[i:i + 4000] @ coef).reshape(-1, *x.shape[1:])
    sd = np.sqrt((x ** 2 * w).sum((2, 3)).mean(0))
    x /= sd[None, :, None, None]
    np.savez(OUT / "norm.npz", coef=coef.reshape(5, *x.shape[1:]), sd=sd, lat=lat, lon=lon)
    pos = {v: i for i, v in enumerate(t.tolist())}
    mid = [i for i, v in enumerate(t) if v.astype("datetime64[M]").astype(int) % 12 in (10, 11, 0, 1, 2, 3) and all((v + np.timedelta64(h, "h")).item() in pos for h in STAGE)]
    mid = np.array(mid)
    at = {h: np.array([pos[(t[i] + np.timedelta64(h, "h")).item()] for i in mid]) for h in STAGE}
    tm = t[mid]
    S = snowfall()
    # the storm asked about
    k = int(np.where(tm == np.datetime64(target, "h"))[0][0])
    part = np.zeros((len(F), len(mid)), np.float32)
    for h, hw in STAGE.items():
        for j in range(len(F)):
            part[j] += hw * sims(x[at[h][k:k + 1], j], x[at[h], j], w)[0]
    score = np.array(list(W.values())) @ part
    top = best(score, tm, 150, tm[k])
    log(f"TARGET {target}: snow {fell(S, tm[k])}")
    for r, i in enumerate(top[:25]):
        s, p = fell(S, tm[i])
        log(f"COARSE {r + 1:2d} {tm[i]} score {score[i]:.3f} snow {s:.1f} liquid {p:.2f}")
    (OUT / "short.json").write_text(json.dumps({"target": target, "t": [str(tm[i]) for i in top], "coarse": [float(score[i]) for i in top]}))
    # the method on every winter day: does the company a day keeps say anything about snow?
    b = np.where((tm.astype(int) % 24) == 12)[0]
    tb = tm[b]
    G = np.zeros((len(b), len(b)), np.float32)
    for h, hw in STAGE.items():
        for j, fw in enumerate(W.values()):
            G += hw * fw * sims(x[at[h][b], j], x[at[h][b], j], w)
    got = np.array([fell(S, v) for v in tb])
    mon = tb.astype("datetime64[M]").astype(int) % 12
    top15 = [best(G[i], tb, 15, tb[i]) for i in range(len(b))]
    for lim in (1, 3, 6, 10):
        y = got[:, 0] >= lim
        p = np.array([y[a].mean() for a in top15])
        c = np.array([y[mon == m].mean() for m in range(12)])[mon]
        bs, bc = np.mean((p - y) ** 2), np.mean((c - y) ** 2)
        log(f"TEST snow >= {lim} in: happens {y.mean() * 100:.1f}% of days; skill over normal {100 * (1 - bs / bc):.0f}%")
        for lo_, hi in ((0, .01), (.01, .15), (.15, .3), (.3, .5), (.5, 1.01)):
            m = (p >= lo_) & (p < hi)
            if m.sum():
                log(f"TEST    {lo_ * 100:.0f}-{hi * 100:.0f}% of matches had it: {m.sum()} days, it happened {y[m].mean() * 100:.0f}%")


def fine(i, n):
    import compare as C
    J = json.loads((OUT / "short.json").read_text())
    Z = np.load(OUT / "norm.npz")
    era, G = C.Era(), C.Era.G
    ja, jo = (G.lats >= 25) & (G.lats <= 55), (G.lons >= -105) & (G.lons <= -55)
    lat, lon = G.lats[ja], G.lons[jo]
    from scipy.ndimage import gaussian_filter, map_coordinates
    st = abs(Z["lat"][1] - Z["lat"][0])
    LA, LO = np.meshgrid((Z["lat"][0] - lat) / st, (lon - Z["lon"][0]) / st, indexing="ij")
    X, K = [], ([J["target"]] + J["t"])[i::n]
    for s in K:
        t, row = datetime.fromisoformat(s), []
        for h in STAGE:
            q = t + timedelta(hours=h)

            def g(name, lv=None):
                a = era.ds[name].sel(time=q).load()
                return C.S.cut(a.sel(level=lv) if lv else a).values.astype(np.float64)[..., ja, :][..., jo]
            for tries in range(4):
                try:
                    with ThreadPoolExecutor(7) as ex:
                        r = {k: ex.submit(g, *a) for k, a in {"z": ("geopotential", [500]), "p": ("mean_sea_level_pressure",), "t": ("temperature", [700, 850, 925]), "u": ("u_component_of_wind", [250, 500, 850]), "v": ("v_component_of_wind", [250, 500, 850]), "q": ("specific_humidity", [700]), "w": ("vertical_velocity", [700])}.items()}
                        r = {k: v.result() for k, v in r.items()}
                    break
                except Exception as e:      # noqa: BLE001
                    log(f"retry {q}: {str(e)[:80]}")
                    time.sleep(10)
            f = fields(r["z"][0], r["p"], r["t"][1], r["u"][1], r["v"][1], r["u"][0], r["v"][0], r["q"][0], r["t"][0], r["u"][2], r["v"][2], r["t"][2], r["w"][0], lat, lon)
            for j in (3, 5, 8):                                    # spin, humidity and lift are noisy point by point
                f[j] = gaussian_filter(f[j], 2)
            nm = np.tensordot(season(np.array([np.datetime64(q, "h")]))[0], Z["coef"], 1)
            f -= np.stack([map_coordinates(a, [LA, LO], order=1, mode="nearest") for a in nm])
            row.append(f / Z["sd"][:, None, None])
        X.append(np.stack(row).astype(np.float16))
        log(f"{s} done")
    np.savez_compressed(OUT / f"f_{i}.npz", t=np.array(K), x=np.stack(X), lat=lat, lon=lon)


def rank():
    import compare as C
    J = json.loads((OUT / "short.json").read_text())
    f = [np.load(p) for p in sorted(glob.glob("out/**/f_*.npz", recursive=True))]
    t, x = np.concatenate([a["t"] for a in f]), np.concatenate([a["x"] for a in f]).astype(np.float32)
    w, k = weight(f[0]["lat"], f[0]["lon"]), int(np.where(t == J["target"])[0][0])
    part = np.zeros((len(F), len(t)), np.float32)
    for s, hw in enumerate(STAGE.values()):
        for j in range(len(F)):
            part[j] += hw * sims(x[k:k + 1, s, j], x[:, s, j], w)[0]
    score = np.array(list(W.values())) @ part
    T = np.array([np.datetime64(v, "h") for v in t])
    top = best(score, T, 25, T[k])
    co = {v: i + 1 for i, v in enumerate(J["t"])}
    S = snowfall()
    for r, i in enumerate(top):
        s, p = fell(S, T[i])
        log(f"FINE {r + 1:2d} {t[i]} score {score[i]:.3f} (coarse rank {co[t[i]]}) snow {s:.1f} liquid {p:.2f} | " + " ".join(f"{n} {part[j, i]:.2f}" for j, n in enumerate(F)))
    a, b = [J["t"].index(t[i]) + 1 for i in top[:15]], set(J["t"][:15])
    log(f"FINE: {len([1 for i in top[:15] if t[i] in b])} of 15 also in the coarse 15; lowest coarse rank used {max(a)}")
    era = C.Era()
    for r, i in enumerate([k, *top[:5]]):
        q = datetime.fromisoformat(str(t[i]))
        d = era.hour(q)
        for n in ("sfc", "h500"):
            fig, _ = C.draw(n, era, d, None, C.stamp_of(q - timedelta(hours=5)))
            (OUT / f"m{r}_{n}.webp").write_bytes(C.webp(fig))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    a = sys.argv[1:]
    {"load": lambda: load(int(a[1]), int(a[2])), "search": lambda: search(a[1]), "fine": lambda: fine(int(a[1]), int(a[2])), "rank": rank}[a[0]]()
