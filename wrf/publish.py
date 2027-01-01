"""Draws the Philly Run hour by hour: radar and snow so far. usage: publish.py WORK_DIR DATA_DIR [HOURS_SO_FAR]
With HOURS_SO_FAR the model is still running: draws what is finished and leaves runs.json and status.json alone.
Outputs in DATA_DIR/play: r000.webp (radar), k000.webp (snow, Kuchera ratio), s000.webp (snow at 10 to 1), play.json, philly-run.mp4, philly-run-tall.mp4; adds the run to runs.json."""
import glob
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.patheffects as pe  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import LineCollection  # noqa: E402
from PIL import Image  # noqa: E402
from scipy.ndimage import gaussian_filter, zoom  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(1, str(Path(__file__).parent.parent / "scripts"))
from brand import banner, mark  # noqa: E402
from common import AIRPORTS, HOURS  # noqa: E402

WORK, DATA = Path(sys.argv[1]), Path(sys.argv[2])
PART = int(sys.argv[3]) if len(sys.argv) > 3 else 0
INK, GRAY, BRAND, ORANGE = "#112F40", "#445F6F", "#056F73", "#E8702A"
CUTS = [.1, 1, 2, 3, 4, 6, 8, 12, 18, 24, 30, 36, 48]                # same snow colors as the Weenie Model
COLS = ["#DDF2F1", "#B3E5DE", "#7AD3CD", "#42B8C1", "#238EAE", "#2468A1", "#394694", "#6B3991", "#A33D85", "#D14C79", "#EA766F", "#F8A56A"]
DBZ = [10, 15, 20, 25, 30, 35, 40, 75]
RAIN = ["#CDE8C4", "#93CF87", "#4FAE4B", "#1F8538", "#F2D544", "#EE9A35", "#D8472E"]
SNOW = ["#D7E9F7", "#A9D0EE", "#6FAFE0", "#3C84C8", "#2459A3", "#3B3795", "#6A2C8E"]
BOX = (-77.45, -72.85, 38.70, 41.46)
TOWNS = ("Philadelphia", "Trenton", "Wilmington", "Allentown", "Reading", "Atlantic City", "Harrisburg", "Baltimore", "Newark")
HALO = [pe.withStroke(linewidth=3, foreground="white")]


def warmest(d, k):
    """Warmest air between the ground and 500 mb, in kelvin: what the Kuchera ratio is based on."""
    p = np.asarray(d["P"][k], "f4") + np.asarray(d["PB"][k], "f4")
    temp = (np.asarray(d["T"][k], "f4") + 300) * (p / 1e5) ** .2857
    return np.maximum(np.where(p >= 5e4, temp, 0).max(0), np.asarray(d["T2"][k], "f4"))


def read():
    files = sorted(glob.glob(str(WORK / "wrfout_d02*")))               # one file per hour
    if PART:
        files = files[:PART + 1]
    if files:
        import netCDF4
        t, rows, la, lo = [], [], None, None
        for f in files:
            with netCDF4.Dataset(f) as d:
                if la is None:
                    la, lo = np.asarray(d["XLAT"][0]), np.asarray(d["XLONG"][0])
                for k in range(len(d["Times"])):
                    t.append(datetime.strptime(b"".join(d["Times"][k]).decode(), "%Y-%m-%d_%H:%M:%S"))
                    rows.append([np.asarray(d[n][k], "f4") for n in ("SNOWNC", "RAINNC", "T2")] + [np.asarray(d["REFL_10CM"][k], "f4").max(0), warmest(d, k)])
        return (t, la, lo) + tuple(np.stack(x) for x in zip(*rows))
    w = np.load(WORK / "proto.npz", allow_pickle=True)                 # a saved run
    t = [datetime.strptime(x, "%Y-%m-%d_%H:%M:%S") for x in w["t"]]
    return t, np.array(w["lat"]), np.array(w["lon"]), w["SNOWNC"], w["RAINNC"], w["T2"], w["refl"], w["warm"] if "warm" in w else None


t, la, lo, snownc, rainnc, t2, refl, warm = read()
n = len(t) - 1
if n < (PART or 30):
    sys.exit(f"the model stopped after {n} hours, too short to publish")
if not np.isfinite(snownc).all() or not 180 < t2.min() < t2.max() < 330:
    sys.exit("the model output is not believable, so nothing was published")
init = t[0].replace(tzinfo=timezone.utc)
run = f"{init:%Y%m%d%H}"
inches = snownc / 2.54                                                   # mm of water to inches of snow at 10:1
views = "rs"
if warm is not None:                                                     # Kuchera: each hour's snow gets its own ratio from that hour's warmest air
    w = (warm[1:] + warm[:-1]) / 2
    ratio = np.clip(12 + np.where(w > 271.16, 2, 1) * (271.16 - w), 0, None)
    kuchera = np.concatenate([inches[:1] * 0, np.cumsum(np.clip(np.diff(inches, axis=0), 0, None) * ratio / 10, axis=0)])
    views = "rks"
else:
    kuchera = inches
spot = {a: np.unravel_index(np.argmin((la - y) ** 2 + ((lo - x) * .77) ** 2), la.shape) for a, y, x, _ in AIRPORTS}
phl = inches[(slice(None),) + spot["Philadelphia"]]
phl_k = kuchera[(slice(None),) + spot["Philadelphia"]]
lines = json.loads((Path(__file__).parent / "outlines.json").read_text())

fig = plt.figure(figsize=(9.6, 9.6), dpi=100, facecolor="white")
ax = fig.add_axes([.012, .125, .976, .765])
fig.text(.02, .966, "The Philly Run", fontsize=20, weight="bold", color=INK, va="center")
kind = fig.text(.98, .966, "", fontsize=13, weight="bold", color=BRAND, va="center", ha="right")
clock = fig.text(.02, .919, "", fontsize=15, color=INK, va="center")
hour = fig.text(.98, .919, "", fontsize=12.5, color=GRAY, va="center", ha="right")
fig.text(.02, .095, "Philly snow so far", fontsize=11.5, color=GRAY, va="center")
sofar = fig.text(.02, .055, "", fontsize=25, weight="bold", color=INK, va="center")
fig.text(.98, .014, "WRF, started from NOAA GFS  |  Experimental", fontsize=9, color=GRAY, va="center", ha="right")
mark(fig, .98, .132)
keys = {"r": [], "s": []}
for lab, cols, x0 in (("Rain", RAIN, .27), ("Snow", SNOW, .52)):
    keys["r"].append(fig.text(x0, .075, lab, fontsize=11, color=GRAY, va="center"))
    for i, c in enumerate(cols):
        keys["r"].append(fig.add_artist(plt.Rectangle((x0 + .05 + i * .024, .065), .024, .02, facecolor=c, transform=fig.transFigure)))
keys["r"].append(fig.text(.98, .075, "Dashed line: 32\u00b0", fontsize=11, color="#B3261E", va="center", ha="right"))
for i, c in enumerate(COLS):
    keys["s"].append(fig.add_artist(plt.Rectangle((.29 + i * .057, .065), .057, .02, facecolor=c, transform=fig.transFigure)))
    keys["s"].append(fig.text(.29 + i * .057, .048, f"{CUTS[i]:g}", fontsize=9.5, color=GRAY, va="center", ha="center"))
ratio_note = fig.text(.29, .1, "", fontsize=10, color=GRAY, va="center")
keys["s"].append(ratio_note)
keys["k"] = keys["s"]


FINE = 5                                                                 # draw on points 0.6 km apart, so edges are curves and not 3 km squares
la5, lo5 = zoom(la, FINE, order=1), zoom(lo, FINE, order=1)


def smooth(a, sig=.7):
    return zoom(gaussian_filter(a, sig), FINE, order=3, mode="nearest")


def paint(a, cuts, cols, clip=None):
    """Smooth color fills. Each color is laid over the one below it, which leaves no gaps between them."""
    for c, col in zip(cuts, cols):
        if a.max() > c:
            q = ax.contourf(lo5, la5, a, levels=[c, 1e6], colors=[col], zorder=2)
            if clip is not None:
                q.set_clip_path(clip, transform=ax.transData)


def base():
    ax.clear()
    ax.add_collection(LineCollection([np.array(x) for x in lines["county"]], colors="#24334040", lw=.6, zorder=3))
    ax.add_collection(LineCollection([np.array(x) for x in lines["state"]], colors="#243340", lw=1.1, zorder=3))
    ax.set_xlim(BOX[0], BOX[1])
    ax.set_ylim(BOX[2], BOX[3])
    ax.set_aspect("auto")
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_edgecolor("#B0C3CC")


out = DATA / "play"
out.mkdir(parents=True, exist_ok=True)
for f in out.glob("*"):
    f.unlink()
tmp = WORK / "png"
tmp.mkdir(exist_ok=True)
times = []
for k in range(1, n + 1):
    v = (init + timedelta(hours=k))
    e = v.astimezone(ZoneInfo("America/New_York"))
    times.append(f"{v:%Y-%m-%dT%H:%MZ}")
    clock.set_text(f"{e:%A, %B} {e.day}, {e.hour % 12 or 12} {e:%p}")
    hour.set_text(f"Hour {k} of {HOURS if PART else n}")
    for view in views:
        depth, total = (inches, phl) if view == "s" else (kuchera, phl_k)
        sofar.set_text(f"{total[k]:.1f}\u2033")
        base()
        for q in "rs":
            for a in keys[q]:
                a.set_visible((q == "r") == (view == "r"))
        if view == "r":
            kind.set_text("Radar the model expects")
            wet, frozen = rainnc[k] - rainnc[k - 1], snownc[k] - snownc[k - 1]
            snowy = np.where(wet > .02, frozen / np.maximum(wet, .02) >= .5, t2[k] < 274.2)
            z = smooth(np.clip(refl[k], 0, None))
            paint(z, DBZ[:-1], RAIN)
            line = smooth(snowy.astype("f4"), 1)
            if line.max() > .5:
                q = ax.contourf(lo5, la5, line, levels=[.5, 9], colors=["white"], zorder=2)
                paint(z, DBZ[:-1], SNOW, q.get_paths()[0])
            ax.contour(lo, la, gaussian_filter(t2[k], 1.5), levels=[273.15], colors="#B3261E", linewidths=1.3, linestyles="dashed", zorder=4)
        else:
            kind.set_text("Snow so far, Kuchera" if view == "k" else "Snow so far, 10 to 1")
            ratio_note.set_text("Inches, Kuchera ratio (warmer air = wetter, flatter snow)" if view == "k" else "Inches, 10 to 1 ratio")
            paint(smooth(depth[k], .6), CUTS[:-1], COLS)
        for name, y, x, _ in AIRPORTS:
            if name not in TOWNS:
                continue
            up = 1 if name == "Philadelphia" else -1
            if view != "r":
                x_in = depth[k][spot[name]]
                ax.text(x, y, f"{x_in:.0f}" if x_in >= .95 or x_in < .05 else f"{x_in:.1f}", ha="center", va="center", fontsize=14, weight="bold", color=INK, path_effects=HALO, zorder=6)
            else:
                ax.plot(x, y, marker="*" if up > 0 else "o", ms=15 if up > 0 else 4.5, color=ORANGE if up > 0 else INK, mec="white", mew=.8, zorder=6)
            ax.text(x, y + up * .115, name, ha="center", va="center", fontsize=10.5, color=INK, path_effects=HALO, zorder=6)
        fig.canvas.draw()
        im = Image.fromarray(np.asarray(fig.canvas.buffer_rgba())[:, :, :3])
        im.save(out / f"{view}{k - 1:03d}.webp", quality=80, method=4)
        im.save(tmp / f"{view}{k - 1:03d}.png")
plt.close(fig)

# Videos carry the site's name across the top: wide (radar beside snow) and tall (radar over snow, for phones)
video, tall = out / "philly-run.mp4", out / "philly-run-tall.mp4"
try:
    import imageio_ffmpeg
    for k in range(n):
        a, b = (Image.open(tmp / f"{q}{k:03d}.png") for q in ("r", views[1]))
        banner([a, b], 1920, 120).save(tmp / f"wide{k:03d}.png")
        a = a.crop((0, 0, 960, 930))                                     # the credit line is on the lower map
        a, b = (x.resize((round(x.width * .886), round(x.height * .886)), Image.LANCZOS) for x in (a, b))
        banner([a, b], 1080, 225, text_y=150, size=60, height=1920, down=True).save(tmp / f"tall{k:03d}.png")
    for name, f in (("wide", video), ("tall", tall)):
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-framerate", "4", "-i", str(tmp / (name + "%03d.png")),
                        "-vf", "tpad=stop_mode=clone:stop_duration=3", "-r", "24", "-c:v", "libx264", "-crf", "22", "-pix_fmt", "yuv420p",
                        "-metadata", "copyright=Philadelphia Weather Authority, phillyweatherauthority.com", "-movflags", "+faststart", str(f)], check=True)
except Exception as err:  # noqa: BLE001
    print(f"::warning::video not made: {err}")
fall = np.diff(phl)
snow = {a: round(float(inches[(n,) + s]), 1) for a, s in spot.items()}
info = {"run": run, "id": f"{run}-{datetime.now(timezone.utc):%H%M%S}", "frames": n, "hours": n, "times": times, "storm": int(np.argmax(fall)) if fall.max() > .05 else None,
        "snow": snow, "video": video.exists(), "tall": tall.exists(), "end": times[-1]}
if warm is not None:
    info["kuchera"] = {a: round(float(kuchera[(n,) + s]), 1) for a, s in spot.items()}
if PART:
    info["of"] = HOURS
(out / "play.json").write_text(json.dumps(info))
if PART:
    print(f"{run}: first {n} hours, Philadelphia {phl_k[-1]:.1f} in Kuchera, {phl[-1]:.1f} at 10 to 1")
    sys.exit()
np.savez_compressed(DATA / "fields.npz", t=[f"{x:%Y-%m-%d_%H:%M:%S}" for x in t], lat=la, lon=lo, **{"SNOWNC": np.round(snownc, 2), "RAINNC": np.round(rainnc, 2), "T2": np.round(t2, 1), "refl": np.round(refl, 1)},
                    **({"warm": np.round(warm, 1)} if warm is not None else {}))    # kept so the maps can be redrawn without running the model again
rf = DATA / "runs.json"
runs = [r for r in (json.loads(rf.read_text()) if rf.exists() else []) if r["run"] != run]
runs.append({"run": run, "hours": n, "snow": snow, **({"kuchera": info["kuchera"]} if warm is not None else {})})
rf.write_text(json.dumps(sorted(runs, key=lambda r: r["run"])[-120:]))
sf = DATA / "status.json"
if sf.exists():
    st = json.loads(sf.read_text())
    st.pop("ready", None)
    sf.write_text(json.dumps(st))
print(f"{run}: {n} hours, Philadelphia {phl_k[-1]:.1f} in Kuchera, {phl[-1]:.1f} at 10 to 1" + ("" if n == HOURS else " (short run)"))
