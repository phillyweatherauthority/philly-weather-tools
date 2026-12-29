"""Fetch only the GFS fields WPS needs. usage: gfs.py YYYYMMDDHH HOURS OUTDIR"""
import re, sys, time, requests
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
run, hours, out = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]); out.mkdir(parents=True, exist_ok=True)
B = f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{run[:8]}/{run[8:]}/atmos/gfs.t{run[8:]}z.pgrb2.0p25.f"
WANT = [r":(HGT|TMP|UGRD|VGRD|RH):[\d.]+ mb:", r":(TMP|RH):2 m above ground:", r":(UGRD|VGRD):10 m above ground:", r":(PRES|TMP|WEASD|SNOD|LAND|ICEC|HGT):surface:", r":(PRMSL|MSLET):", r":(TSOIL|SOILW):"]
def get(u, h=None):
    for k in range(6):
        try:
            r = requests.get(u, headers=h, timeout=60); r.raise_for_status(); return r
        except Exception as e: err = e; time.sleep(2 * k + 1)
    raise err
def one(f):
    u = f"{B}{f:03d}"; L = get(u + ".idx").text.splitlines(); off = [int(x.split(":")[1]) for x in L] + [None]; R = []
    for i, x in enumerate(L):
        if any(re.search(w, x) for w in WANT):
            if R and R[-1][1] == off[i]: R[-1][1] = off[i + 1]
            else: R.append([off[i], off[i + 1]])
    return f, b"".join(get(u, {"Range": f"bytes={a}-{'' if b is None else b - 1}"}).content for a, b in R)
with ThreadPoolExecutor(5) as ex:
    for f, d in ex.map(one, range(0, hours + 1, 3)): (out / f"gfs.f{f:03d}").write_bytes(d); print(f, round(len(d) / 1e6), "MB", flush=True)
