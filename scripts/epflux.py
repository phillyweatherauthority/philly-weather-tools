#!/usr/bin/env python3
"""EP flux and 100 hPa heat flux for phillyweatherauthority.com.

Replaces NOAA PSL's EP-flux page, which stopped when the NCEP/NCAR Reanalysis 1 ended
(March 17, 2026). Everything here is computed from the live GFS (analyses and forecasts)
and GEFS, with a 1991-2020 normal from the old reanalysis.

Outputs (out/epflux/, charts-data branch):
  epflux.png     Northern Hemisphere EP-flux cross-sections, 1000-1 hPa: today (mean of the
                 last four GFS analyses), day 5 and day 10 (GFS). Arrows: wave activity
                 (Eliassen-Palm flux); shading: the zonal-wind acceleration its divergence
                 implies (blue = waves decelerating the westerlies); thin lines: zonal-mean wind.
  heatflux.png   100 hPa eddy heat flux 45-75N (the classic sudden-stratospheric-warming
                 precursor): last 75 days observed with wave 1 and 2, GFS and all 31 GEFS
                 members to day 16, against the 1991-2020 normal and 10-90% range.
  summary.json   numbers for the scheduled tasks; hf_cache.npz / climo.npz: history.

EP flux in pressure coordinates (Edmon, Hoskins and McIntyre 1980):
  F_phi = -a cos(phi) [u'v'],  F_p = a cos(phi) f [v'theta'] / (d[theta]/dp),
  du/dt from waves = div(F) / (a cos(phi)).
Usage: epflux.py            (daily)
       epflux.py --climo    (one-time: build the 1991-2020 heat-flux normal from R1)
"""
import io
import json
import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from pattern_drivers import idx_range  # noqa: E402
from wind200_map import GFS, get, log  # noqa: E402

OUT = Path("out/epflux")
RAW = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/epflux/"
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
PSL = "https://psl.noaa.gov/thredds/dodsC/Datasets"
LEVS = [1, 2, 3, 5, 7, 10, 15, 20, 30, 50, 70, 100, 150, 200, 250, 300, 400, 500, 700, 850, 1000]
A = 6.371e6
OMEGA = 7.292e-5
KAPPA = 0.2857
HF_LAT = (45.0, 75.0)
HIST_DAYS = 75
CREDIT = ("Philadelphia Weather Authority  |  Computed from NOAA GFS and GEFS; normal 1991-2020 from the "
          "NCEP/NCAR Reanalysis (NOAA PSL).")


# ── fetching ──────────────────────────────────────────────────────────────────
def decode_nh(blob):
    """Decode a global regular lat/lon GRIB message; return (lats 0..90 ascending, field[lat, lon])."""
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        la0 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
        la1 = eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees")
        v = eccodes.codes_get_values(h).reshape(ny, nx)
    finally:
        eccodes.codes_release(h)
    lats = np.linspace(la0, la1, ny)
    if lats[0] > lats[-1]:
        lats, v = lats[::-1], v[::-1]
    keep = lats >= -0.01
    return lats[keep], v[keep]


def fetch_levels(base, levs, vars_=("UGRD", "VGRD", "TMP")):
    """{var: (nlev, nlat, nlon)} for the given levels from one GRIB file with an .idx."""
    idx = get(base + ".idx", tries=3).text
    out, lats = {}, None
    for var in vars_:
        rows = []
        for lev in levs:
            rng = idx_range(idx, f":{var}:{lev} mb:")
            if not rng:
                raise RuntimeError(f"{var} {lev} mb missing")
            lats, a = decode_nh(get(base, {"Range": rng}, tries=3).content)
            rows.append(a)
        out[var] = np.stack(rows)
    return lats, out


def gfs_base(init, fh):
    return f"{GFS}/gfs.{init:%Y%m%d}/{init:%H}/atmos/gfs.t{init:%H}z.pgrb2.1p00.f{fh:03d}"


def exists(url):
    try:
        get(url, tries=1, timeout=30)
        return True
    except Exception:  # noqa: BLE001
        return False


def latest_gfs(need_fh=384):
    now = datetime.now(timezone.utc)
    for back in range(0, 48, 6):
        t = (now - timedelta(hours=back)).replace(minute=0, second=0, microsecond=0)
        t = t.replace(hour=(t.hour // 6) * 6)
        if exists(gfs_base(t, need_fh) + ".idx"):
            return t
    raise SystemExit("no complete GFS run")


# ── EP flux ───────────────────────────────────────────────────────────────────
class Moments:
    """Accumulates zonal means and eddy covariances over several times."""

    def __init__(self):
        self.n = 0
        self.s = {}

    def add(self, lats, f):
        p = np.array(LEVS, float)[:, None, None]
        th = f["TMP"] * (1000.0 / p) ** KAPPA
        u, v = f["UGRD"], f["VGRD"]
        ua, va, ta = (x - x.mean(axis=2, keepdims=True) for x in (u, v, th))
        terms = {"u": u.mean(axis=2), "th": th.mean(axis=2), "uv": (ua * va).mean(axis=2), "vth": (va * ta).mean(axis=2)}
        for k, x in terms.items():
            self.s[k] = self.s.get(k, 0) + x
        self.n += 1
        self.lats = lats

    def mean(self):
        return {k: x / self.n for k, x in self.s.items()}


@np.errstate(divide="ignore", invalid="ignore")
def ep_flux(lats, m):
    p = np.array(LEVS, float) * 100.0
    phi = np.radians(lats)
    cos = np.cos(phi)
    f = 2 * OMEGA * np.sin(phi)
    dthdp = np.gradient(m["th"], p, axis=0)
    dthdp = np.where(dthdp > -1e-5, -1e-5, dthdp)                 # keep stable stratification
    fphi = -A * cos * m["uv"]
    fp = A * cos * f * m["vth"] / dthdp
    div = np.gradient(fphi * cos, phi, axis=1) / (A * cos) + np.gradient(fp, p, axis=0)
    acc = div / (A * cos) * 86400.0
    bad = (lats < 10) | (lats > 85)
    acc[:, bad] = np.nan
    return fphi, fp, acc


def section_for(times):
    """Mean EP-flux section from a list of (init, fh)."""
    M = Moments()

    def one(t):
        try:
            return fetch_levels(gfs_base(*t), LEVS)
        except Exception as e:  # noqa: BLE001
            log(f"skip {t[0]:%Y%m%d%H} f{t[1]}: {str(e)[:60]}")
            return None
    with ThreadPoolExecutor(4) as ex:
        for r in ex.map(one, times):
            if r:
                M.add(*r)
    if M.n == 0:
        return None
    m = M.mean()
    fphi, fp, acc = ep_flux(M.lats, m)
    return {"lats": M.lats, "u": m["u"], "fphi": fphi, "fp": fp, "acc": acc, "n": M.n}


# ── heat flux at 100 hPa ──────────────────────────────────────────────────────
def hf_from(lats, v, t):
    """45-75N area mean of [v'T'] and its wave-1 and wave-2 parts. v, t: (nlat, nlon)."""
    j = (lats >= HF_LAT[0]) & (lats <= HF_LAT[1])
    w = np.cos(np.radians(lats[j]))
    V, T = np.fft.rfft(v[j], axis=1), np.fft.rfft(t[j], axis=1)
    n = v.shape[1]
    ck = 2 * np.real(V * np.conj(T)) / n ** 2                      # covariance by wavenumber
    tot = ck[:, 1:].sum(axis=1)
    if n % 2 == 0:
        tot -= 0.5 * ck[:, -1]
    wm = lambda x: float((x * w).sum() / w.sum())                    # noqa: E731
    return wm(tot), wm(ck[:, 1]), wm(ck[:, 2])


def hf_file(base):
    idx = get(base + ".idx", tries=3).text
    out = {}
    for var in ("VGRD", "TMP"):
        rng = idx_range(idx, f":{var}:100 mb:")
        if not rng:
            raise RuntimeError("100 mb missing")
        lats, out[var] = decode_nh(get(base, {"Range": rng}, tries=3).content)
    return hf_from(lats, out["VGRD"], out["TMP"])


def hf_history():
    cache = {}
    try:
        z = np.load(io.BytesIO(requests.get(RAW + "hf_cache.npz", timeout=60).content))
        for k, row in zip(z["dates"], z["hf"]):
            cache[date(int(k) // 10000, int(k) // 100 % 100, int(k) % 100)] = [float(x) for x in row]
        log(f"heat-flux cache: {len(cache)} days")
    except Exception as e:  # noqa: BLE001
        log(f"heat-flux cache unavailable ({str(e)[:50]}); backfilling")
    today = datetime.now(timezone.utc).date()
    need = [today - timedelta(days=k) for k in range(HIST_DAYS + 30, 0, -1)]

    def day(d):
        vals = []
        for hh in (0, 6, 12, 18):
            t = datetime(d.year, d.month, d.day, hh, tzinfo=timezone.utc)
            try:
                vals.append(hf_file(gfs_base(t, 0)))
            except Exception:  # noqa: BLE001
                pass
        return d, (np.mean(vals, axis=0).tolist() if len(vals) >= 2 else None)
    todo = [d for d in need if d not in cache]
    log(f"heat flux: fetching {len(todo)} days")
    with ThreadPoolExecutor(8) as ex:
        for d, row in ex.map(day, todo):
            if row:
                cache[d] = row
    days = [d for d in need if d in cache]
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "hf_cache.npz", dates=np.array([int(f"{d:%Y%m%d}") for d in days]),
                        hf=np.array([cache[d] for d in days], np.float32))
    return days, np.array([cache[d] for d in days])


def hf_gfs(init):
    """GFS daily-mean heat flux for days 1-16 (from 6-hourly output)."""
    fhs = list(range(6, 385, 6))
    with ThreadPoolExecutor(12) as ex:
        res = list(ex.map(lambda fh: (fh, _try(lambda: hf_file(gfs_base(init, fh)))), fhs))
    byday = {}
    for fh, r in res:
        if r:
            d = (init + timedelta(hours=fh)).date()
            byday.setdefault(d, []).append(r)
    return {d: np.mean(v, axis=0) for d, v in byday.items() if len(v) >= 2}


def _try(fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


def hf_gefs(init):
    """GEFS members' daily heat flux (from 12-hourly 0.5 deg output), {member: {date: hf}}."""
    names = ["gec00"] + [f"gep{n:02d}" for n in range(1, 31)]
    fhs = list(range(12, 385, 12))

    def one(it):
        m, fh = it
        base = f"{GEFS}/gefs.{init:%Y%m%d}/{init:%H}/atmos/pgrb2ap5/{m}.t{init:%H}z.pgrb2a.0p50.f{fh:03d}"
        return m, fh, _try(lambda: hf_file(base))
    with ThreadPoolExecutor(16) as ex:
        res = list(ex.map(one, [(m, fh) for m in names for fh in fhs]))
    out = {}
    for m, fh, r in res:
        if r:
            d = (init + timedelta(hours=fh)).date()
            out.setdefault(m, {}).setdefault(d, []).append(r[0])
    return {m: {d: float(np.mean(v)) for d, v in dd.items()} for m, dd in out.items()}


# ── normal (one-time build) ───────────────────────────────────────────────────
def build_climo():
    """1991-2020 daily heat flux from R1 daily means; mean and 10/90 percentiles by day of year."""
    from netCDF4 import Dataset
    vals = {}
    for y in range(1991, 2021):
        try:
            with Dataset(f"{PSL}/ncep.reanalysis.dailyavgs/pressure/vwnd.{y}.nc") as dv, \
                    Dataset(f"{PSL}/ncep.reanalysis.dailyavgs/pressure/air.{y}.nc") as dt:
                levs = np.asarray(dv["level"][:], float)
                k = int(np.argmin(np.abs(levs - 100)))
                lat = np.asarray(dv["lat"][:], float)
                j = np.where((lat >= HF_LAT[0] - 0.1) & (lat <= HF_LAT[1] + 0.1))[0]
                v = np.asarray(dv["vwnd"][:, k, j.min():j.max() + 1, :], float)
                t = np.asarray(dt["air"][:, k, j.min():j.max() + 1, :], float)
                la = lat[j.min():j.max() + 1]
                for n in range(v.shape[0]):
                    doy = min(365, (date(y, 1, 1) + timedelta(days=n)).timetuple().tm_yday)
                    vals.setdefault(doy, []).append(hf_from(la, v[n], t[n])[0])
            log(f"climo {y} done")
        except Exception as e:  # noqa: BLE001
            log(f"climo {y} failed: {str(e)[:80]}")
    doys = np.arange(1, 366)
    raw = {q: np.array([np.percentile(vals.get(d, [np.nan]), q) for d in doys]) for q in (10, 50, 90)}
    mean = np.array([np.mean(vals.get(d, [np.nan])) for d in doys])

    def smooth(x, w=15):                                            # circular running mean
        xx = np.concatenate([x[-w:], x, x[:w]])
        return np.convolve(xx, np.ones(2 * w + 1) / (2 * w + 1), mode="same")[w:-w]
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "climo.npz", mean=smooth(mean), p10=smooth(raw[10]), p90=smooth(raw[90]))
    log("climo written")


def load_climo():
    p = OUT / "climo.npz"
    if not p.exists():
        try:
            r = requests.get(RAW + "climo.npz", timeout=60)
            r.raise_for_status()
            OUT.mkdir(parents=True, exist_ok=True)
            p.write_bytes(r.content)
        except Exception:  # noqa: BLE001
            return None
    z = np.load(p)
    return {k: z[k] for k in ("mean", "p10", "p90")}


def climo_on(cl, d):
    i = min(365, d.timetuple().tm_yday) - 1
    return float(cl["mean"][i]), float(cl["p10"][i]), float(cl["p90"][i])


# ── charts ────────────────────────────────────────────────────────────────────
def plot_sections(secs, titles, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 6.6), dpi=100, sharey=True)
    fig.subplots_adjust(left=0.06, right=0.91, top=0.80, bottom=0.17, wspace=0.06)
    lev = [-40, -20, -10, -5, -2, -1, -0.5, 0.5, 1, 2, 5, 10, 20, 40]
    cmap = plt.get_cmap("RdBu_r")
    norm = BoundaryNorm(lev, cmap.N, extend="both")
    p = np.array(LEVS, float)
    # Arrows in plot space (Edmon et al. 1980): on a log-pressure axis the vector (p*F_phi, F_p) has the
    # right divergence; both parts are then multiplied by (1000/p)^0.6 so the thin stratosphere stays visible.
    vecs = []
    for s in secs:
        if s is None:
            continue
        pa = p[:, None] * 100.0
        mag = ((1000.0 / p) ** 0.6)[:, None]
        s["dx"] = pa * s["fphi"] / (A * math.pi / 2) * mag
        s["dy"] = -s["fp"] / math.log(1000.0) * mag
        vecs.append(np.hypot(s["dx"], s["dy"])[:, (s["lats"] >= 10) & (s["lats"] <= 85)])
    vmax = np.nanpercentile(np.concatenate([v.ravel() for v in vecs]), 98) if vecs else 1
    k = 0.075 / vmax
    cf = None
    for ax, s, t in zip(axes, secs, titles):
        ax.set_title(t, fontsize=12, loc="left")
        if s is None:
            ax.text(0.5, 0.5, "Not available", transform=ax.transAxes, ha="center")
            ax.set_xticks([])
            continue
        lat = s["lats"]
        cf = ax.contourf(lat, p, s["acc"], levels=lev, cmap=cmap, norm=norm, extend="both")
        cs = ax.contour(lat, p, s["u"], levels=np.arange(-60, 101, 10), colors="#333", linewidths=0.6)
        ax.clabel(cs, fmt="%d", fontsize=7)
        jj = np.where((lat >= 10) & (lat <= 85) & (np.round(lat) % 5 == 0))[0]
        X, Y = np.meshgrid(lat[jj] / 90.0, (math.log10(1000) - np.log10(p)) / 3.0)
        U, V = s["dx"][:, jj] * k, s["dy"][:, jj] * k
        keep = np.hypot(U, V) > 0.004
        ov = ax.inset_axes([0, 0, 1, 1], zorder=5)                  # linear 0-1 overlay so arrows keep direction
        ov.set_xlim(0, 1)
        ov.set_ylim(0, 1)
        ov.axis("off")
        ov.patch.set_alpha(0)
        ov.quiver(X[keep], Y[keep], U[keep], V[keep], angles="xy", scale_units="xy", scale=1,
                  width=0.0045, headwidth=3.5, headlength=4, color="#111")
        ax.set_yscale("log")
        ax.set_ylim(1000, 1)
        ax.set_xlim(0, 90)
        ax.set_yticks([1000, 500, 200, 100, 50, 20, 10, 5, 2, 1])
        ax.set_yticklabels(["1000", "500", "200", "100", "50", "20", "10", "5", "2", "1"])
        ax.set_xticks([0, 15, 30, 45, 60, 75, 90])
        ax.set_xticklabels(["0", "15N", "30N", "45N", "60N", "75N", "90N"])
        ax.axhline(100, color="#555", lw=0.6, ls=":")
        ax.grid(alpha=0.2)
    axes[0].set_ylabel("Pressure (mb)")
    if cf is not None:
        cax = fig.add_axes([0.925, 0.17, 0.013, 0.66])
        fig.colorbar(cf, cax=cax, ticks=[-40, -10, -2, -0.5, 0.5, 2, 10, 40]).set_label("Wave forcing of the zonal wind (m/s per day)", fontsize=9.5)
    fig.text(0.06, 0.95, "EP flux: where planetary waves carry energy, and what they do to the polar vortex",
             fontsize=15, weight="bold")
    fig.text(0.06, 0.875, "Arrows: Eliassen-Palm flux, the direction planetary-wave energy is moving. Arrows bending up toward "
             "60N above 100 mb mean waves are pushing into the polar vortex.\nShading: blue where the waves slow the "
             "westerly winds, red where they speed them up. Lines: zonal-mean wind (m/s).", fontsize=9.8, color="#333")
    fig.text(0.06, 0.06, "Arrows are drawn larger with height (by (1000/pressure)^0.6) so the thin stratosphere stays "
             "visible; the same scale is used in all three panels.", fontsize=9, color="#555")
    fig.text(0.06, 0.025, CREDIT, fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)


def plot_heatflux(days, hist, gfs, gefs, cl, init, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    fig, ax = plt.subplots(figsize=(12.5, 6.4), dpi=100)
    fig.subplots_adjust(left=0.07, right=0.98, top=0.82, bottom=0.17)
    end = max([days[-1]] + list(gfs.keys()))
    allx = [days[-1] - timedelta(days=HIST_DAYS - 1) + timedelta(days=i)
            for i in range((end - days[-1]).days + HIST_DAYS)]
    if cl is not None:
        m = [climo_on(cl, d) for d in allx]
        ax.fill_between(allx, [x[1] for x in m], [x[2] for x in m], color="#c9c3a8", alpha=0.55, lw=0,
                        label="1991-2020: 10-90% range")
        ax.plot(allx, [x[0] for x in m], color="#7a6f45", lw=1.4, ls="--", label="1991-2020 normal")
    hx = [d for d in days if d >= allx[0]]
    hi = [days.index(d) for d in hx]
    ax.bar(hx, hist[hi, 1], width=0.8, color="#e8a33d", alpha=0.75, label="Observed: wave 1")
    ax.bar(hx, hist[hi, 2], width=0.8, bottom=hist[hi, 1], color="#4a86c5", alpha=0.75, label="Observed: wave 2")
    ax.plot(hx, hist[hi, 0], color="#111", lw=2.4, label="Observed total (GFS analyses)")
    if gefs:
        for k, (mm, dd) in enumerate(gefs.items()):
            xs = sorted(dd)
            ax.plot(xs, [dd[x] for x in xs], color="#5b7fa8", lw=0.7, alpha=0.45,
                    label="GEFS members (31)" if k == 0 else None)
        xs = sorted({x for dd in gefs.values() for x in dd})
        med = [np.median([dd[x] for dd in gefs.values() if x in dd]) for x in xs]
        ax.plot(xs, med, color="#1f4f8a", lw=2.2, label="GEFS median")
    if gfs:
        xs = sorted(gfs)
        ax.plot(xs, [gfs[x][0] for x in xs], color="#c0392b", lw=2.2, label="GFS")
    ax.axvline(days[-1] + timedelta(hours=12), color="#555", lw=1, ls=":")
    ax.axhline(0, color="#999", lw=0.8)
    ax.set_ylabel("Eddy heat flux [v'T'] at 100 mb, 45-75N (K m/s)")
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %-d"))
    ax.grid(alpha=0.25)
    ax.legend(loc="upper left", fontsize=8.8, ncol=3, framealpha=0.9)
    fig.text(0.07, 0.94, "Heat flux into the stratosphere: the sudden-warming warning light", fontsize=15, weight="bold")
    fig.text(0.07, 0.875, "Upward-moving planetary waves show up as poleward heat flux at 100 mb. A stretch well above the "
             "normal range often comes\nbefore a weakened or split polar vortex. "
             f"GFS run {init:%b %-d %HZ}; GEFS 31 members.", fontsize=9.8, color="#333")
    fig.text(0.07, 0.05, "Wave 1 is a single lobe around the pole (vortex displacement); wave 2 is two lobes "
             "(vortex split).", fontsize=9, color="#555")
    fig.text(0.07, 0.02, CREDIT, fontsize=8.5, color="#555")
    fig.savefig(path)
    plt.close(fig)


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if "--climo" in sys.argv:
        build_climo()
    init = latest_gfs()
    log(f"GFS run {init:%Y-%m-%d %HZ}")
    if not os.environ.get("FORCE"):
        try:
            prev = requests.get(RAW + "summary.json", timeout=30).json()
            if prev.get("gfs_run") == f"{init:%Y-%m-%dT%HZ}":
                log("already published")
                Path("out/SKIP").write_text("")
                return
        except Exception:  # noqa: BLE001
            pass
    cl = load_climo()
    days, hist = hf_history()
    log(f"heat flux history: {len(days)} days, last {days[-1]}")
    gfs = hf_gfs(init)
    gefs = {}
    for back in (0, 6, 12, 18):
        gi = init - timedelta(hours=back)
        if exists(f"{GEFS}/gefs.{gi:%Y%m%d}/{gi:%H}/atmos/pgrb2ap5/gep30.t{gi:%H}z.pgrb2a.0p50.f384.idx"):
            log(f"GEFS run {gi:%Y-%m-%d %HZ}")
            gefs = hf_gefs(gi)
            break
    log(f"GFS days {len(gfs)}, GEFS members {len(gefs)}")
    plot_heatflux(days, hist, gfs, gefs, cl, init, OUT / "heatflux.png")

    ana = [(init - timedelta(hours=6 * k), 0) for k in range(4)]
    secs = [section_for(ana), section_for([(init, fh) for fh in (108, 114, 120, 126)]),
            section_for([(init, fh) for fh in (228, 234, 240, 246)])]
    v0 = init.date()
    titles = [f"Today (analyses ending {init:%b %-d %HZ})",
              f"Day 5 forecast ({v0 + timedelta(days=5):%a %b %-d})",
              f"Day 10 forecast ({v0 + timedelta(days=10):%a %b %-d})"]
    plot_sections(secs, titles, OUT / "epflux.png")

    # summary for the scheduled tasks
    last = days[-1]
    s = {"gfs_run": f"{init:%Y-%m-%dT%HZ}", "heat_flux_100mb_45_75N": {}}
    h = s["heat_flux_100mb_45_75N"]
    h["latest_day"] = str(last)
    h["latest"] = round(float(hist[-1, 0]), 1)
    h["latest_wave1"], h["latest_wave2"] = round(float(hist[-1, 1]), 1), round(float(hist[-1, 2]), 1)
    if cl is not None:
        mn, p10, p90 = climo_on(cl, last)
        h["normal"], h["p90"] = round(mn, 1), round(p90, 1)
        h["pct_of_normal"] = round(100 * float(hist[-1, 0]) / mn) if mn > 1 else None
    if gfs:
        pk = max(gfs, key=lambda d: gfs[d][0])
        h["gfs_peak"] = {"day": str(pk), "value": round(float(gfs[pk][0]), 1)}
    if gefs and cl is not None:
        xs = sorted({x for dd in gefs.values() for x in dd})
        above = [x for x in xs if np.median([dd[x] for dd in gefs.values() if x in dd]) > climo_on(cl, x)[2]]
        h["gefs_median_days_above_p90"] = [str(x) for x in above]
    for name, sec in zip(("today", "day5", "day10"), secs):
        if sec is None:
            continue
        lat = sec["lats"]
        j = (lat >= 55) & (lat <= 70)
        k10 = LEVS.index(10)
        s.setdefault("polar_10mb", {})[name] = {
            "zonal_wind_60N_ms": round(float(sec["u"][k10, int(np.argmin(np.abs(lat - 60)))]), 1),
            "wave_forcing_55_70N_ms_per_day": round(float(np.nanmean(sec["acc"][k10, j])), 2)}
    s["reading_it"] = ("Heat flux above the 90th percentile for several days, with upward EP flux and negative wave "
                       "forcing (deceleration) near 10 mb at 60N, signals a weakening polar vortex and raises sudden "
                       "stratospheric warming odds; effects on the surface pattern typically lag 1-3 weeks.")
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))
    log(json.dumps(s)[:900])


if __name__ == "__main__":
    main()
