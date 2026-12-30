#!/usr/bin/env python3
"""Runs ECMWF's AIFS-SUBS v0.1 (CC BY 4.0, huggingface.co/ecmwf/aifs-subs-0.1) on an ordinary CPU.

About 15 minutes per 46-day forecast on a free GitHub runner. The model asks for a GPU only for
its FlashAttention library; the same sliding-window attention is worked out here in plain PyTorch.

  aifs_subs.py fc FIRST COUNT     members FIRST..FIRST+COUNT-1 from today's 00Z ECMWF ensemble start
  aifs_subs.py hind YEAR MMDD     one past forecast from ERA5, for the model's drift

Writes runs/<name>.npz: daily tropical bands (850/200 mb zonal wind, outgoing longwave) for the
MJO, weekly means of temperature, precipitation, snow, 500 mb height and pressure, and daily
stratosphere numbers (scripts/strat_six.py): wind around 60N and polar-cap height at 18 levels,
and the 100 mb eddy heat flux, and the west-to-east wind averaged around every latitude for
angular momentum (scripts/aam_six.py), start included.
"""
import importlib.machinery
import json
import os
import sys
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests
import torch
import torch.nn.functional as F_
from urllib3.util.retry import Retry

torch.set_num_threads(os.cpu_count())
T0 = time.time()
CKPT = "aifs-subs-crps-0.1.ckpt"
LEV = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 70, 50, 30, 10, 5, 2]
QLEV = LEV[:11]
GFS_LEV = [70, 30, 5, 2]                                   # not in ECMWF's open data
SFC = ["10u", "10v", "2d", "2t", "msl", "skt", "sp", "tcw"]
FIXED = ["lsm", "z", "slor", "sdor"]
DAYS = int(os.environ.get("DAYS", 46))
S = requests.Session()
S.mount("https://", requests.adapters.HTTPAdapter(max_retries=Retry(total=8, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504], raise_on_status=False)))


def log(m):
    print(m, flush=True)


def flash_attn_func(q, k, v, dropout_p=0.0, softmax_scale=None, causal=False, window_size=(-1, -1), alibi_slopes=None, deterministic=False, **kw):
    if causal or kw.get("softcap") or alibi_slopes is not None:
        raise NotImplementedError
    n, w = q.shape[1], window_size[0]
    q, k, v = (z.transpose(1, 2) for z in (q, k, v))
    if w < 0 or w >= n:
        o = F_.scaled_dot_product_attention(q, k, v)
    else:
        out = []
        for s in range(0, n, w):
            e, a, z = min(n, s + w), max(0, s - w), min(n, s + 2 * w)
            near = (torch.arange(s, e)[:, None] - torch.arange(a, z)[None]).abs() <= w
            out.append(F_.scaled_dot_product_attention(q[:, :, s:e], k[:, :, a:z], v[:, :, a:z], attn_mask=near))
        o = torch.cat(out, 2)
    return o.transpose(1, 2)


for name in ("flash_attn", "flash_attn.flash_attn_interface"):
    m = types.ModuleType(name)
    m.flash_attn_func, m.__version__, m.__path__ = flash_attn_func, "2.8.3", []
    m.__spec__ = importlib.machinery.ModuleSpec(name, None)
    sys.modules[name] = m
sys.modules["flash_attn"].flash_attn_interface = sys.modules["flash_attn.flash_attn_interface"]

import earthkit.data as ekd  # noqa: E402
import earthkit.regrid as ekr  # noqa: E402


def o96(v):
    return ekr.interpolate(np.asarray(v, dtype=np.float64), {"grid": (0.25, 0.25)}, {"grid": "O96"}).astype(np.float32)


def fetch(url, picks, fn):
    with open(fn, "wb") as f:
        for a, n in picks:
            for t in range(8):
                try:
                    r = S.get(url, headers={"Range": f"bytes={a}-{a + n - 1}"}, timeout=120)
                    if r.status_code == 206 and len(r.content) == n:
                        f.write(r.content)
                        break
                except requests.RequestException:
                    pass
                time.sleep(2 * (t + 1))
            else:
                raise SystemExit(f"could not read {url}")


HOSTS = ("https://storage.googleapis.com/ecmwf-open-data", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com", "https://data.ecmwf.int/forecasts")


def index(path, tries=9):
    for i in range(tries):
        base = f"{HOSTS[i % 3]}/{path}"
        try:
            r = S.get(base + ".index", timeout=60)
            if r.status_code == 200:
                return base, [json.loads(x) for x in r.text.splitlines()]
        except requests.RequestException:
            pass
        time.sleep(2)
    raise SystemExit(f"no {path}")


def ecmwf(t, member=0):
    """Start fields from ECMWF open data: the analysis, or one member of its ensemble."""
    day = f"{t:%Y%m%d}/{t:%H}z/ifs/0p25"
    out = {}
    jobs = [("oper", "oper-fc", None, SFC + FIXED)] if not member else [("enfo", "enfo-ef", str(member), SFC), ("oper", "oper-fc", None, FIXED)]
    for st, kind, num, sfc in jobs:
        base, ix = index(f"{day}/{st}/{t:%Y%m%d%H}0000-0h-{kind}")
        want = {}
        for r in ix:
            if num is not None and r.get("number") != num:
                continue
            p, lv = r["param"], r.get("levelist")
            if r["levtype"] == "sfc" and p in sfc:
                want[p] = r
            elif r["levtype"] == "pl" and int(lv) in LEV and sfc is not FIXED and (p in ("gh", "t", "u", "v") or (p == "q" and int(lv) in QLEV)):
                want[f"{p}_{lv}"] = r
        fn = f"{st}.grib"
        fetch(base + ".grib2", [(r["_offset"], r["_length"]) for r in want.values()], fn)
        for f in ekd.from_source("file", fn):
            n, v = f.metadata("shortName"), f.to_numpy()
            if abs(f.metadata("longitudeOfFirstGridPointInDegrees")) > 90:
                v = np.roll(v, -v.shape[1] // 2, 1)
            if f.metadata("typeOfLevel") == "isobaricInhPa":
                n, v = ("z", v * 9.80665) if n == "gh" else (n, v)
                out[f"{n}_{f.metadata('level')}"] = o96(v)
            else:
                out[n] = o96(v)
    return out


def gfs(t):
    u = f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{t:%Y%m%d}/{t:%H}/atmos/gfs.t{t:%H}z.pgrb2.0p25.f000"
    r = S.get(u + ".idx", timeout=60)
    r.raise_for_status()
    L = [x.split(":") for x in r.text.splitlines()]
    fetch(u, [(int(a[1]), int(b[1]) - int(a[1])) for a, b in zip(L, L[1:]) if a[3] in ("HGT", "TMP", "UGRD", "VGRD") and a[4] in [f"{q} mb" for q in GFS_LEV]], "gfs.grib")
    out = {}
    for f in ekd.from_source("file", "gfs.grib"):
        n, v = f.metadata("shortName"), f.to_numpy()
        n, v = ("z", v * 9.80665) if n == "gh" else (n, v)
        out[f"{n}_{f.metadata('level')}"] = o96(v)
    return out


def era5(times):
    """ERA5 from Google's public copy (ARCO-ERA5)."""
    import xarray as xr
    ds = xr.open_zarr("gs://gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3", chunks=None, storage_options={"token": "anon"}, consolidated=True)
    pl = {"z": "geopotential", "t": "temperature", "u": "u_component_of_wind", "v": "v_component_of_wind", "q": "specific_humidity"}
    sf = {"10u": "10m_u_component_of_wind", "10v": "10m_v_component_of_wind", "2d": "2m_dewpoint_temperature", "2t": "2m_temperature", "msl": "mean_sea_level_pressure",
          "skt": "skin_temperature", "sp": "surface_pressure", "tcw": "total_column_water"}
    out = []
    for t in times:
        x = {}
        for k, n in sf.items():
            x[k] = o96(ds[n].sel(time=t).values)
        for k, n in pl.items():
            a = ds[n].sel(time=t).load()
            for q in (QLEV if k == "q" else LEV):
                x[f"{k}_{q}"] = o96(a.sel(level=q).values)
        out.append(x)
        log(f"ERA5 {t}")
    return out


class Rings:
    """Averages around latitude circles of the model's grid (evenly spaced points on each circle)."""
    def __init__(self, la, lo):
        self.lat = np.array([v for v in np.unique(la) if v >= 40])
        self.idx = []
        for v in self.lat:
            r = np.where(la == v)[0]
            self.idx.append(r[np.argsort(lo[r])])
        self.w = np.cos(np.radians(self.lat))

    def mean(self, f):
        return np.array([f[r].mean() for r in self.idx])

    def strat(self, f):
        cap = self.lat >= 60
        u60 = [np.interp(60, self.lat, self.mean(f[f"u_{q}"])) for q in LEV]
        pcz = [(self.mean(f[f"z_{q}"]) * self.w)[cap].sum() / self.w[cap].sum() / 9.80665 for q in LEV]
        hf = np.zeros((len(self.lat), 3))
        for j, r in enumerate(self.idx):                       # poleward heat flux: all waves, wave 1, wave 2
            c = np.fft.rfft(f["v_100"][r]) * np.conj(np.fft.rfft(f["t_100"][r]))
            c = 2 * c.real / len(r) ** 2
            hf[j] = c[1:].sum(), c[1], c[2]
        b = (self.lat >= 45) & (self.lat <= 75)
        return u60, pcz, (hf[b] * self.w[b, None]).sum(0) / self.w[b].sum()


LAT73 = np.arange(-90, 90.1, 2.5)


class Zonal:
    """West-to-east wind averaged around each latitude circle, 18 levels, every 2.5 degrees."""
    def __init__(self, la):
        self.lat, self.inv = np.unique(la, return_inverse=True)
        self.n = np.bincount(self.inv)

    def u(self, f):
        return [np.interp(LAT73, self.lat, np.bincount(self.inv, f[f"u_{q}"]) / self.n) for q in LEV]


def run(name, start, st, seed):
    from anemoi.inference.runners.simple import SimpleRunner
    global RUNNER
    if "RUNNER" not in globals():
        cpu = Path("/proc/cpuinfo").read_text()
        quick = "avx512_bf16" in cpu or "amx_bf16" in cpu     # older chips emulate 16-bit floats very slowly
        log(f"{cpu.split('model name')[1].split(chr(10))[0]}  half precision: {quick}")
        RUNNER = SimpleRunner(CKPT, device="cpu", **({} if quick else {"precision": "32"}))
    fields = {k: np.stack([st[0][k], st[1][k]]) for k in st[1]}
    if len(fields) != 95 or any(not np.isfinite(v).all() for v in fields.values()):
        raise SystemExit(f"start fields incomplete: {len(fields)}")
    torch.manual_seed(seed)
    t0, band, wk, acc = time.time(), {"u850": [], "u200": [], "olr": []}, {}, {}
    uz = []
    st_day = {"u60": [], "pcz": [], "hf100": []}
    x = np.arange(0, 360, 2.5)
    with torch.inference_mode():
        for i, s in enumerate(RUNNER.run(input_states=dict(date=start, fields=fields), lead_time=24 * DAYS), 1):
            f, la, lo = s["fields"], s["latitudes"], s["longitudes"] % 360
            if i == 1:
                lats = [v for v in np.unique(la) if abs(v) <= 15]
                rows = [np.where(la == v)[0] for v in lats]
                w = np.cos(np.radians(lats))
                w /= w.sum()
                rings, zonal = Rings(la, lo), Zonal(la)
                uz.append(zonal.u(st[1]))
            uz.append(zonal.u(f))
            tr = {"u850": f["u_850"], "u200": f["u_200"], "olr": -f["ttr"] / 86400}
            for k, v in tr.items():
                band[k].append(sum(q * np.interp(x, lo[r], v[r], period=360) for q, r in zip(w, rows)))
            for k, v in zip(st_day, rings.strat(f)):
                st_day[k].append(v)
            for k in ("2t", "tp", "sf", "z_500", "msl"):
                acc[k] = acc.get(k, 0) + f[k]
            if i % 7 == 0 and i <= 42:
                for k, v in acc.items():
                    wk.setdefault(k, []).append(v if k in ("tp", "sf") else v / 7)
                acc = {}
            if i in (1, 5, 23, DAYS):
                log(f"  {name} day {i}: {time.time() - t0:.0f} s, 2t mean {f['2t'].mean():.1f}, OLR {tr['olr'].mean():.0f}")
    Path("runs").mkdir(exist_ok=True)
    np.savez_compressed(f"runs/{name}.npz", start=f"{start:%Y%m%d}", lon=x, lat_o96=la.astype(np.float32), lon_o96=lo.astype(np.float32),
                        **{k: np.array(v, np.float32) for k, v in band.items()}, **{k: np.array(v, np.float32) for k, v in st_day.items()}, lev=LEV, lat73=LAT73, uz=np.array(uz, np.float32), **{"wk_" + k: np.array(v, np.float32) for k, v in wk.items()})


if __name__ == "__main__":
    day = timedelta(days=1)
    if sys.argv[1] == "hind":
        d = datetime.strptime(sys.argv[2] + sys.argv[3], "%Y%m%d")
        st = era5([d - day, d])
        now = datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
        fx = ecmwf(now - day)
        for x in st:
            x.update({k: fx[k] for k in FIXED})
        run(f"h{d:%Y%m%d}", d, st, 1000 + d.year)
    else:
        d = datetime.strptime(os.environ["START"], "%Y%m%d") if os.environ.get("START") else datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
        up = [gfs(d - day), gfs(d)]
        first, n = int(sys.argv[2]), int(sys.argv[3])
        # Slow machines only have time for three of their four. A fast one goes on to extra forecasts (numbers 61 and up,
        # never used twice) so the total still reaches 60 or more. The chart step uses up to 100, the number ECMWF runs.
        group = (first - 1) // 4
        extra = [61 + group + 15 * j for j in range(6)] if os.environ.get("EXTRA_MIN") else []
        for mem in [*range(first, first + n), *extra]:
            limit = float(os.environ["EXTRA_MIN"] if mem in extra else os.environ.get("BUDGET_MIN", 80))
            if mem > first and time.time() - T0 > 60 * limit:
                log(f"stopping before member {mem}")
                break
            st = []
            for t, g in zip((d - day, d), up):
                # 51: the main analysis; 52-60: members 5, 10 ... 45 again; 61 and up: the ones slow machines skip (4, 8 ... 48). New model noise each time
                x = ecmwf(t, mem if mem <= 50 else (mem - 51) * 5 if mem <= 60 else 4 + 4 * ((mem - 61) % 12))
                x.update(g)
                st.append(x)
            run(f"m{mem:02d}", d, st, mem)
