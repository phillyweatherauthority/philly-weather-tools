#!/usr/bin/env python3
"""
philly_model.py - the "Philly Model": NOAA's RRFS (3 km) cut down to the
Philadelphia region and packed so the website can draw it itself.

Every frame of every field is regridded to a regular 0.025-degree lat/lon grid
over the region and stored as one byte per grid cell. All forecast hours of a
field are stacked into one grayscale PNG, so the viewer downloads a whole run
in a few hundred KB and scrubbing hours is instant.

Output (out/philly-model/):
  meta.json            run time, hours, valid times, grid, field encodings
  <field>.png          frames stacked top to bottom (height = ny * nframes)
  outlines.json        county and state lines (copied from data/)

SOURCE  noaa-rrfs-ops-pds on AWS (operational RRFS v1, NOAA open data).
"""
import io
import json
import os
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests
from PIL import Image

BUCKET = "https://noaa-rrfs-ops-pds.s3.amazonaws.com"
OUT = Path("out/philly-model")
ROOT = Path(__file__).resolve().parent.parent

# Region: Lancaster to the shore, Dover to the Lehigh Valley
LAT0, LAT1, LON0, LON1, STEP = 38.85, 41.0, -76.45, -73.85, 0.025
LATS = np.arange(LAT1, LAT0 - 1e-9, -STEP)          # north to south (image rows)
LONS = np.arange(LON0, LON1 + 1e-9, STEP)
NY, NX = len(LATS), len(LONS)
MAX_HOUR = 84

# file name pattern and record matchers are set from the probe of the bucket;
# FILE_FMT gets (date, cycle, fhour)
FILE_FMT = "rrfs.{d}/{c:02d}/rrfs.t{c:02d}z.2dfld.3km.f{f:03d}.conus.grib2"

# field -> (idx regex, decode to physical units, encode physical -> 0..255)
# Temperatures up through the snow-making part of the sky, for the Kuchera ratio
PRS_FMT = FILE_FMT.replace("2dfld", "prslev")
LEVELS = (975, 950, 925, 900, 875, 850, 825, 800, 750, 700, 650, 600, 550, 500)

FIELDS = {
    "refc":  r":REFC:entire atmosphere",
    "crain": r":CRAIN:surface:\d+ hour fcst",
    "csnow": r":CSNOW:surface:\d+ hour fcst",
    "cicep": r":CICEP:surface:\d+ hour fcst",
    "cfrzr": r":CFRZR:surface:\d+ hour fcst",
    "t2m":   r":TMP:2 m above ground:",
    "gust":  r":GUST:surface:",
    "apcp":  r":APCP:surface:(\d+)-(\d+) (hour|day) acc",
    "asnow": r":ASNOW:surface:(\d+)-(\d+) (hour|day) acc",       # the model's own snow depth, m
    "water": r":TSNOWP:surface:(\d+)-(\d+) (hour|day) acc",      # water in the snow that fell, mm
}

# how each packed field maps bytes back to units (value = byte * scale + offset)
ENC = {
    "radar": {"units": "dBZ", "scale": 0.5, "offset": -10, "nodata": 0},
    "ptype": {"units": "class", "classes": ["none", "rain", "snow", "sleet", "freezing rain"]},
    "temp":  {"units": "F", "scale": 1, "offset": -60},
    "gust":  {"units": "mph", "scale": 1, "offset": 0},
    "qpf":   {"units": "in", "scale": 0.02, "offset": 0},
    "snow":  {"units": "in", "scale": 0.1, "offset": 0},
    "kuchera": {"units": "in", "scale": 0.1, "offset": 0},
}


def log(m):
    print(m, flush=True)


def get(url, headers=None, timeout=60, tries=4):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=headers or {}, timeout=timeout)
            if r.status_code == 200 or r.status_code == 206:
                return r
            if r.status_code in (403, 404):
                raise FileNotFoundError(url)
            last = RuntimeError(f"{r.status_code} {url}")
        except FileNotFoundError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2 * (i + 1))
    raise last


def url_for(run, f):
    return f"{BUCKET}/" + FILE_FMT.format(d=run.strftime("%Y%m%d"), c=run.hour, f=f)


def latest_run():
    now = datetime.now(timezone.utc)
    base = now.replace(minute=0, second=0, microsecond=0)
    for back in range(0, 36):
        run = base - timedelta(hours=back)
        if run.hour % 6:
            continue
        try:
            r = requests.head(url_for(run, MAX_HOUR) + ".idx", timeout=20)
            if r.status_code == 200:
                return run
        except Exception:  # noqa: BLE001
            pass
    raise SystemExit("No complete RRFS run found on AWS.")


def parse_idx(text):
    lines = [l for l in text.strip().split("\n") if l]
    recs = []
    for i, l in enumerate(lines):
        parts = l.split(":")
        start = int(parts[1])
        end = int(lines[i + 1].split(":")[1]) - 1 if i + 1 < len(lines) else None
        recs.append((l, start, end))
    return recs


class Regridder:
    """Nearest and bilinear-ish (inverse distance, 4 nearest) mapping from the
    native RRFS grid to the regular regional lat/lon grid. Built once per run."""

    def __init__(self, lat2d, lon2d):
        from scipy.spatial import cKDTree
        lon2d = np.where(lon2d > 180, lon2d - 360, lon2d)
        # crop the native grid to a margin around the region first
        m = (lat2d > LAT0 - 0.5) & (lat2d < LAT1 + 0.5) & (lon2d > LON0 - 0.6) & (lon2d < LON1 + 0.6)
        jj, ii = np.where(m)
        self.j0, self.j1, self.i0, self.i1 = jj.min(), jj.max() + 1, ii.min(), ii.max() + 1
        la = lat2d[self.j0:self.j1, self.i0:self.i1]
        lo = lon2d[self.j0:self.j1, self.i0:self.i1]
        c = np.cos(np.deg2rad(40.0))
        tree = cKDTree(np.column_stack([la.ravel(), lo.ravel() * c]))
        tl, tn = np.meshgrid(LATS, LONS, indexing="ij")
        d, k = tree.query(np.column_stack([tl.ravel(), tn.ravel() * c]), k=4)
        w = 1.0 / np.maximum(d, 1e-6) ** 2
        self.k, self.w = k, w / w.sum(axis=1, keepdims=True)
        log(f"Regridder: native window {self.j1 - self.j0}x{self.i1 - self.i0} -> {NY}x{NX}")

    def crop(self, a):
        return a[self.j0:self.j1, self.i0:self.i1].ravel()

    def smooth(self, a):
        v = self.crop(a)[self.k]
        return (v * self.w).sum(axis=1).reshape(NY, NX)

    def nearest(self, a):
        return self.crop(a)[self.k[:, 0]].reshape(NY, NX)


def decode(blob):
    """GRIB2 bytes (one or more messages) -> list of (shortName, values2d, lat2d, lon2d)."""
    import eccodes
    out = []
    pos = 0
    while pos < len(blob):
        h = eccodes.codes_new_from_message(blob[pos:])
        if h is None:
            break
        try:
            n = eccodes.codes_get(h, "totalLength")
            ny, nx = eccodes.codes_get(h, "Ny"), eccodes.codes_get(h, "Nx")
            vals = eccodes.codes_get_values(h).reshape(ny, nx)
            miss = eccodes.codes_get(h, "missingValue")
            vals = np.where(vals == miss, np.nan, vals)
            out.append((eccodes.codes_get(h, "shortName"), vals, h))
        except Exception:
            eccodes.codes_release(h)
            raise
        pos += n
    return out


def latlon_from(h):
    import eccodes
    ny, nx = eccodes.codes_get(h, "Ny"), eccodes.codes_get(h, "Nx")
    lat = eccodes.codes_get_array(h, "latitudes").reshape(ny, nx)
    lon = eccodes.codes_get_array(h, "longitudes").reshape(ny, nx)
    return lat, lon


RG = None
NEAREST = {"crain", "csnow", "cicep", "cfrzr"}


def fetch_hour(run, f, want_latlon=False):
    """Return {field: (regional 2d array, accumulation window)} for hour f.
    Fields are regridded right away so memory stays small."""
    import eccodes
    url = url_for(run, f)
    recs = parse_idx(get(url + ".idx", timeout=30).text)
    want = {}
    for name, rx in FIELDS.items():
        cands = [r for r in recs if re.search(rx, r[0])]
        if name in ("apcp", "asnow", "water") and cands:
            # prefer the run-total accumulation (0-f), else the last 1-hour bucket
            tot = [r for r in cands if f":0-{f} hour acc" in r[0] or (f % 24 == 0 and f":0-{f // 24} day acc" in r[0])]
            cands = tot or [cands[-1]]
        if cands:
            want[name] = cands[0]
    data, ll = {}, None
    for name, (line, s, e) in want.items():
        rng = f"bytes={s}-{e}" if e is not None else f"bytes={s}-"
        msgs = decode(get(url, {"Range": rng}).content)
        if not msgs:
            continue
        _, vals, h = msgs[0]
        if want_latlon and ll is None:
            ll = latlon_from(h)
        eccodes.codes_release(h)
        m = re.search(r":(\d+)-(\d+) (?:hour|day) acc", line)
        if RG is not None:
            vals = RG.nearest(vals) if name in NEAREST else RG.smooth(vals)
        data[name] = (vals, (int(m.group(1)), int(m.group(2))) if m else None)
    return f, data, ll


def warmest(run, f, t2m):
    """Warmest air between the ground and 500 mb, in kelvin: what the Kuchera ratio is based on."""
    import eccodes

    def one(kind, rx):
        url = f"{BUCKET}/" + kind.format(d=run.strftime("%Y%m%d"), c=run.hour, f=f)
        if url not in idx:
            idx[url] = parse_idx(get(url + ".idx", timeout=30).text)
        _, s, e = next(r for r in idx[url] if re.search(rx, r[0]))
        _, v, h = decode(get(url, {"Range": f"bytes={s}-{e}"}).content)[0]
        eccodes.codes_release(h)
        return RG.smooth(v)
    idx = {}
    ground = one(FILE_FMT, r":PRES:surface:") / 100
    top = t2m.copy()
    for p in LEVELS:                                             # skip levels that are below the ground
        v = one(PRS_FMT, f":TMP:{p} mb:")
        top = np.where((ground > p) & (v > top), v, top)
    return top


def kuchera_totals(run, hours, results):
    """Each hour's snow water times that hour's own ratio, added up. Same math as the Philly Run."""
    zero, last, steps = np.zeros((NY, NX)), np.zeros((NY, NX)), []
    for f in hours:
        d = results.get(f) or {}
        if "water" not in d:
            steps.append(zero)
            continue
        v, (a, _) = d["water"]
        now = np.maximum(last, v) if a == 0 else last + np.maximum(v, 0)
        steps.append(now - last)
        last = now
    wet = [f for f, s in zip(hours, steps) if s.max() > .02]
    need = sorted({g for f in wet for g in (f - 1, f) if "t2m" in (results.get(g) or {})})

    def one(f):
        try:
            return f, warmest(run, f, results[f]["t2m"][0])
        except Exception as e:  # noqa: BLE001
            log(f"  temperatures aloft f{f:03d} failed: {e}")
            return f, None
    with ThreadPoolExecutor(max_workers=8) as ex:
        warm = {f: w for f, w in ex.map(one, need) if w is not None}
    if wet and len(warm) < .8 * len(need):
        raise RuntimeError(f"only {len(warm)} of {len(need)} hours of temperatures aloft")
    total, out = zero, {}
    for f, s in zip(hours, steps):
        w = [warm[g] for g in (f - 1, f) if g in warm]
        if f in wet:
            w = sum(w) / len(w) if w else None
            ratio = 10 if w is None else np.clip(12 + np.where(w > 271.16, 2, 1) * (271.16 - w), 0, None)
            total = total + s / 25.4 * ratio
        out[f] = total
    log(f"Kuchera: snow in {len(wet)} hours, most {total.max():.1f} in")
    return out


def to_byte(x, scale, offset):
    v = np.round((x - offset) / scale)
    return np.clip(np.nan_to_num(v, nan=0), 0, 255).astype(np.uint8)


def main():
    run = latest_run()
    log(f"Using RRFS {run:%Y-%m-%d %H}Z")
    prev = os.environ.get("PREV_RUN", "")
    if prev == run.strftime("%Y-%m-%dT%H:00:00Z") and not os.environ.get("FORCE"):
        log("That run is already published; nothing to do.")
        Path("out").mkdir(exist_ok=True)
        (Path("out") / "SKIP").write_text("same run")
        return 0
    hours = list(range(1, MAX_HOUR + 1))
    global RG
    t0 = time.time()
    _, _, ll = fetch_hour(run, 1, want_latlon=True)
    if ll is None:
        raise SystemExit("No lat/lon from f001.")
    RG = Regridder(*ll)
    del ll
    results = {}

    def safe(h):
        try:
            return fetch_hour(run, h)
        except Exception as e:  # noqa: BLE001
            log(f"  f{h:03d} failed: {e}")
            return h, {}, None

    with ThreadPoolExecutor(max_workers=8) as ex:
        for f, data, _ in ex.map(safe, hours):
            results[f] = data
            if f % 12 == 0:
                log(f"  through f{f:03d}  ({time.time() - t0:.0f}s)")

    try:
        kuchera = kuchera_totals(run, hours, results)
    except Exception as e:  # noqa: BLE001
        log(f"::warning::no Kuchera map this run: {e}")
        kuchera = None
        ENC.pop("kuchera")
    # a byte holds 25 inches in tenths; a bigger storm is stored in fifths
    if kuchera and kuchera[hours[-1]].max() > 25:
        ENC["kuchera"]["scale"] = 0.2
    if max((d["asnow"][0].max() for d in results.values() if "asnow" in d), default=0) * 39.3701 > 25:
        ENC["snow"]["scale"] = 0.2
    frames = {k: [] for k in ENC}
    qpf_tot = np.zeros((NY, NX))
    snow_tot = np.zeros((NY, NX))
    have = []
    for f in hours:
        d = results.get(f) or {}
        if "refc" not in d or "t2m" not in d:
            log(f"  f{f:03d} incomplete, skipped")
            continue
        have.append(f)
        refc = d["refc"][0]
        frames["radar"].append(to_byte(np.where(refc < 5, np.nan, refc), **{k: ENC["radar"][k] for k in ("scale", "offset")}))
        # precip type: freezing rain > sleet > snow > rain, only where it is precipitating
        pt = np.zeros((NY, NX), np.uint8)
        for code, name in ((1, "crain"), (2, "csnow"), (3, "cicep"), (4, "cfrzr")):
            if name in d:
                pt = np.where(d[name][0] > 0.5, code, pt).astype(np.uint8)
        frames["ptype"].append(pt)
        frames["temp"].append(to_byte(d["t2m"][0] * 9 / 5 - 459.67, 1, -60))
        frames["gust"].append(to_byte(d["gust"][0] * 2.23694, 1, 0) if "gust" in d else np.zeros((NY, NX), np.uint8))
        for key, tot, conv, enc in (("apcp", "q", 1 / 25.4, "qpf"), ("asnow", "s", 39.3701, "snow")):
            if key not in d:
                frames[enc].append(to_byte(qpf_tot if tot == "q" else snow_tot, ENC[enc]["scale"], 0))
                continue
            vals, (a, b) = d[key]
            fld = np.maximum(vals, 0) * conv
            if a == 0:
                acc = fld
            else:  # bucket: add to running total
                acc = (qpf_tot if tot == "q" else snow_tot) + fld
            if tot == "q":
                qpf_tot = acc
            else:
                snow_tot = acc
            frames[enc].append(to_byte(acc, ENC[enc]["scale"], 0))
        if kuchera:
            frames["kuchera"].append(to_byte(kuchera[f], ENC["kuchera"]["scale"], 0))

    if len(have) < 12:
        raise SystemExit(f"Only {len(have)} usable hours; keeping the previous run.")

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for k, fr in frames.items():
        Image.fromarray(np.vstack(fr), mode="L").save(OUT / f"{k}.png", optimize=True)
        log(f"  {k}.png {(OUT / f'{k}.png').stat().st_size / 1024:.0f} KB")
    shutil.copy(ROOT / "data" / "philly_outlines.json", OUT / "outlines.json")
    # per-town summary, read by the snow day share kit task when it proposes a snow call
    towns_out = {}
    for t in json.loads((ROOT / "data" / "philly_towns.json").read_text())["towns"]:
        j, i = int(round((LAT1 - t["lat"]) / STEP)), int(round((t["lon"] - LON0) / STEP))
        if not (0 <= j < NY and 0 <= i < NX):
            continue
        col = {k: [int(fr[j, i]) for fr in v] for k, v in frames.items()}
        val = lambda k, b: b * ENC[k]["scale"] + ENC[k]["offset"]  # noqa: E731
        hours_by_type = {}
        for b_r, b_p in zip(col["radar"], col["ptype"]):
            if b_r and val("radar", b_r) >= 10 and b_p:
                name = ENC["ptype"]["classes"][b_p]
                hours_by_type[name] = hours_by_type.get(name, 0) + 1
        towns_out[t["name"]] = {
            "snow_total_in": round(val("snow", col["snow"][-1]), 1),
            **({"kuchera_total_in": round(val("kuchera", col["kuchera"][-1]), 1)} if kuchera else {}),
            "precip_total_in": round(val("qpf", col["qpf"][-1]), 2),
            "temp_min_f": int(min(val("temp", b) for b in col["temp"])),
            "temp_max_f": int(max(val("temp", b) for b in col["temp"])),
            "precip_hours_by_type": hours_by_type,
            "snow_by_hour_in": [round(val("snow", b), 1) for b in col["snow"]],
        }
    (OUT / "towns.json").write_text(json.dumps({"run_utc": run.strftime("%Y-%m-%dT%H:00:00Z"), "hours": have,
                                                "note": "RRFS raw model output at each town; totals run from the start of the run. snow_total_in is the model's own snow depth; kuchera_total_in uses the Kuchera ratio.",
                                                "towns": towns_out}, separators=(",", ":")))
    meta = {
        "model": "RRFS", "run_utc": run.strftime("%Y-%m-%dT%H:00:00Z"),
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hours": have,
        "valid_utc": [(run + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00:00Z") for h in have],
        "grid": {"lat_north": float(LATS[0]), "lon_west": float(LONS[0]), "step": STEP, "ny": NY, "nx": NX},
        "fields": ENC,
        "source": "NOAA RRFS v1 operational output, NOAA Open Data Dissemination (noaa-rrfs-ops-pds)",
    }
    (OUT / "meta.json").write_text(json.dumps(meta, separators=(",", ":")))
    log(f"Done: {len(have)} hours in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    sys.exit(main())
