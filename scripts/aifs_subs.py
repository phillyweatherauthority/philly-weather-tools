import sys, types, time, os, json, math, inspect
from datetime import datetime, timedelta, timezone
import numpy as np, requests, torch, torch.nn.functional as FN
torch.set_num_threads(os.cpu_count())
stat = {"n": 0, "t": 0.0}

def flash_attn_func(q, k, v, dropout_p=0.0, softmax_scale=None, causal=False, window_size=(-1, -1), alibi_slopes=None, deterministic=False, **kw):
    """Sliding-window attention on a CPU: same math as FlashAttention, worked out in blocks."""
    t0 = time.time(); b, n, h, d = q.shape; w = window_size[0]
    if stat["n"] == 0: print("attn", q.shape, q.dtype, window_size, kw, softmax_scale, causal, flush=True)
    q, k, v = (z.transpose(1, 2) for z in (q, k, v))
    if w < 0 or w >= n:
        o = FN.scaled_dot_product_attention(q, k, v)
    else:
        B = max(w, 256); out = []
        for s in range(0, n, B):
            e = min(n, s + B); a, z = max(0, s - w), min(n, e + w)
            i = torch.arange(s, e)[:, None]; j = torch.arange(a, z)[None]
            out.append(FN.scaled_dot_product_attention(q[:, :, s:e], k[:, :, a:z], v[:, :, a:z], attn_mask=(i - j).abs() <= w))
        o = torch.cat(out, 2)
    stat["n"] += 1; stat["t"] += time.time() - t0
    return o.transpose(1, 2)

m = types.ModuleType("flash_attn"); m.flash_attn_func = flash_attn_func; m.__version__ = "2.8.3"
import importlib.machinery
m.__spec__ = importlib.machinery.ModuleSpec("flash_attn", None); sys.modules["flash_attn"] = m; m.__path__ = []
fi = types.ModuleType("flash_attn.flash_attn_interface"); fi.flash_attn_func = flash_attn_func; m.flash_attn_interface = fi; sys.modules["flash_attn.flash_attn_interface"] = fi

import earthkit.data as ekd, earthkit.regrid as ekr
import anemoi.models.layers.attention as A
src = inspect.getsource(A); i=src.find('class FlashAttentionWrapper'); print(src[i:i+3500], flush=True)

LEV = [1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 70, 50, 30, 10, 5, 2]
QL = LEV[:11]; GFSL = [70, 30, 5, 2]
SFC = ["10u", "10v", "2d", "2t", "msl", "skt", "sp", "tcw", "lsm", "z", "slor", "sdor"]
S = requests.Session()

def ranges(url, picks, fn):
    """Download chosen byte ranges into one GRIB file."""
    with open(fn, "wb") as f:
        for a, n in picks:
            for t in range(6):
                r = S.get(url, headers={"Range": f"bytes={a}-{a + n - 1}"}, timeout=120)
                if r.status_code == 206 and len(r.content) == n: f.write(r.content); break
                time.sleep(3 * (t + 1))
            else: raise SystemExit(f"{url} {r.status_code}")

def regrid(v): return ekr.interpolate(v, {"grid": (0.25, 0.25)}, {"grid": "O96"})

def ecmwf(t):
    for i in range(12):
        host = ("https://storage.googleapis.com/ecmwf-open-data", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com", "https://data.ecmwf.int/forecasts")[i % 3]
        base = f"{host}/{t:%Y%m%d}/{t:%H}z/ifs/0p25/oper/{t:%Y%m%d%H}0000-0h-oper-fc"
        r = S.get(base + ".index", timeout=60); print(host, r.status_code, flush=True)
        if r.status_code == 200: break
        time.sleep(5)
    ix = [json.loads(l) for l in r.text.splitlines()]
    want = {}
    for r in ix:
        p, l = r["param"], r.get("levelist")
        if l is None and p in SFC: want[p] = r
        elif l and r["levtype"] == "pl" and int(l) in LEV and (p in ("gh", "t", "u", "v") or (p == "q" and int(l) in QL)): want[f"{p}_{l}"] = r
    ranges(base + ".grib2", [(r["_offset"], r["_length"]) for r in want.values()], "ec.grib")
    out = {}
    for f in ekd.from_source("file", "ec.grib"):
        n, tl = f.metadata("shortName"), f.metadata("typeOfLevel")
        v = f.to_numpy(); v = np.roll(v, -v.shape[1] // 2, 1) if abs(f.metadata("longitudeOfFirstGridPointInDegrees")) > 90 else v
        if tl == "isobaricInhPa":
            l = f.metadata("level"); v, n = (v * 9.80665, "z") if n == "gh" else (v, n); out[f"{n}_{l}"] = regrid(v)
        else: out[n] = regrid(v)
    return out

def gfs(t):
    u = f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{t:%Y%m%d}/{t:%H}/atmos/gfs.t{t:%H}z.pgrb2.0p25.f000"
    L = [x.split(":") for x in S.get(u + ".idx", timeout=60).text.splitlines()]
    picks = [(int(a[1]), int(b[1]) - int(a[1])) for a, b in zip(L, L[1:]) if a[3] in ("HGT", "TMP", "UGRD", "VGRD") and a[4] in [f"{l} mb" for l in GFSL]]
    ranges(u, picks, "g.grib"); out = {}
    for f in ekd.from_source("file", "g.grib"):
        n, v = f.metadata("shortName"), f.to_numpy()
        out[f"{'z' if n == 'gh' else n}_{f.metadata('level')}"] = regrid(v * 9.80665 if n == "gh" else v)
    return out

now = datetime.now(timezone.utc).replace(tzinfo=None)
D = (now - timedelta(hours=10)).replace(hour=0, minute=0, second=0, microsecond=0)
t0 = time.time(); st = []
for t in (D - timedelta(days=1), D):
    x = ecmwf(t); x.update(gfs(t)); st.append(x); print(t, len(x), round(time.time() - t0), "s", flush=True)
fields = {k: np.stack([st[0][k], st[1][k]]).astype(np.float32) for k in st[1]}
print(sorted(fields)); print({k: [float(fields[k][1].mean().round(1))] for k in ("z_500", "z_70", "z_50", "z_30", "z_10", "z_5", "z_2", "t_2", "t_5", "t_10", "u_10", "2t")})

from anemoi.inference.runners.simple import SimpleRunner
r = SimpleRunner("aifs-subs-crps-0.1.ckpt", device="cpu")
def flat(v): return v.item() if hasattr(v, "item") else v
mm = r.model; at = [z for z in mm.modules() if type(z).__name__ in ('MultiHeadSelfAttention', 'MultiHeadCrossAttention')]; print('attn layers', len(at), {k: v for k, v in vars(at[0]).items() if not k.startswith('_')} if at else '', 'params M', sum(q.numel() for q in mm.parameters()) / 1e6, flush=True)
torch.manual_seed(1); t1 = time.time()
NS = int(os.environ.get("STEPS", 4))
with torch.inference_mode():
    for i, s in enumerate(r.run(input_states=dict(date=D, fields=fields), lead_time=24 * NS)):
        f = s["fields"]; print(s["date"], round(time.time() - t1, 1), "s", "attn", round(stat["t"], 1), stat["n"], {k: [round(float(np.nanmin(f[k])), 1), round(float(np.nanmean(f[k])), 1), round(float(np.nanmax(f[k])), 1)] for k in ("2t", "z_500", "u_850", "u_200", "ttr", "tp") if k in f}, len(f), flush=True)
import resource; print("peak GB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6)
