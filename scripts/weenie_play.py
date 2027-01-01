"""Plays the Weenie Model's winning member: storm track, rain and snow every 6 hours for 15 days.

From April through October (heat mode) it plays temperature instead of rain and snow.
Called by weenie.py once the winning member is known, so only that member is downloaded.
Outputs in out/weenie/play/: f000.webp ... (one per 6 hours), play.json, weenie.mp4 (to share).
"""
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np

from brand import banner, mark
from grib_units import water_mm
from pattern_drivers import idx_range
from snow_rule import snow_part
from wind200_map import ECMWF, get, log

GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
BOX = (20.0, 54.0, -108.0, -54.0)
PHL = (39.95, -75.17)
SIZE = 960
INK, GRAY, BRAND, ORANGE = "#112F40", "#445F6F", "#056F73", "#E8702A"
# liquid in 6 hours, inches
RAIN = ([.01, .05, .1, .25, .5, 1], ["#D5E8C8", "#AFD69B", "#7FBF6E", "#4E9F4F", "#2B7A3B", "#145428"])
SNOW = ([.01, .05, .1, .25, .5, 1], ["#C9E4F5", "#93C6EA", "#5B9BD8", "#3F68BC", "#54379A", "#8B2C8F"])


def decode(blob):
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        ny, nx = eccodes.codes_get(h, "Nj"), eccodes.codes_get(h, "Ni")
        la0 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
        la1 = eccodes.codes_get(h, "latitudeOfLastGridPointInDegrees")
        lo0 = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees")
        v = water_mm(h, eccodes.codes_get_values(h)).reshape(ny, nx)
    finally:
        eccodes.codes_release(h)
    lats = np.linspace(la0, la1, ny)
    lons = (lo0 + np.arange(nx) * 360.0 / nx + 180) % 360 - 180
    j = np.where((lats >= BOX[0]) & (lats <= BOX[1]))[0]
    i = np.where((lons >= BOX[2]) & (lons <= BOX[3]))[0]
    j, i = j[np.argsort(lats[j])], i[np.argsort(lons[i])]
    return lats[j], lons[i], v[np.ix_(j, i)]


def fetch_aifs(init, n, steps):
    """{step: (pressure hPa, precipitation mm, snowfall water mm)} for the 6 hours ending at each step."""
    kind = "pf" if n else "cf"

    def one(s):
        base = f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/aifs-ens/0p25/enfo/{init:%Y%m%d%H}0000-{s}h-enfo-{kind}"
        out = {}
        for line in get(base + ".index", tries=3).text.splitlines():
            if not line.startswith("{"):
                continue
            r = json.loads(line)
            if r.get("levtype") == "sfc" and r.get("param") in ("msl", "tp", "sf") and int(r.get("number", 0) or 0) == n:
                b = get(base + ".grib2", {"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}, tries=3).content
                out[r["param"]] = decode(b)
        return s, out
    with ThreadPoolExecutor(12) as ex:
        got = {s: o for s, o in ex.map(one, steps) if len(o) == 3}
    if len(got) < len(steps):
        raise RuntimeError(f"AIFS member {n}: {len(got)} of {len(steps)} steps")
    la, lo, _ = got[steps[0]]["msl"]
    res, prev = {}, {k: np.zeros((len(la), len(lo))) for k in ("tp", "sf")}
    for s in steps:
        d = {}
        for k in ("tp", "sf"):
            now = got[s][k][2]
            d[k] = np.clip(now - prev[k], 0, None)
            prev[k] = now
        res[s] = (got[s]["msl"][2] / 100, np.maximum(d["tp"], d["sf"]), d["sf"])
    return la, lo, res


def fetch_gefs(init, n, steps):
    m = f"gep{n:02d}" if n else "gec00"

    def one(s):
        base = f"{GEFS}/gefs.{init:%Y%m%d}/{init:%H}/atmos/pgrb2ap5/{m}.t{init:%H}z.pgrb2a.0p50.f{s:03d}"
        idx = get(base + ".idx", tries=3).text
        line = next((ln for ln in idx.splitlines() if ":APCP:surface:" in ln), "")
        mt = re.search(r"(\d+)-(\d+) hour acc", line)
        f = [decode(get(base, {"Range": idx_range(idx, k)}, tries=3).content) for k in
             (":PRMSL:mean sea level:", ":APCP:surface:", ":CSNOW:surface:", ":TMP:2 m above ground:")]
        return s, int(mt.group(1)) if mt else s - 6, f
    with ThreadPoolExecutor(12) as ex:
        got = {s: (st, f) for s, st, f in ex.map(one, steps)}
    la, lo, z = got[steps[0]][1][0]
    res, total, prev = {}, np.zeros_like(z), (None, None)
    for s in steps:                                            # same bookkeeping as weenie.gefs()
        st, (p, ap, cs, t2) = got[s]
        ap, cs, t2 = ap[2], cs[2], t2[2]
        bucket = ap if st == s - 6 else np.clip(ap - total, 0, None)
        total = ap if st == 0 else total + bucket
        res[s] = (p[2] / 100, bucket, snow_part(bucket, cs, t2, *prev))
        prev = (cs, t2)
    return la, lo, res


def fetch_heat(member, init, n, steps):
    """{step: (pressure hPa, 2 m temperature F)} at each step, from either model."""
    euro = member.startswith("European")
    m = f"gep{n:02d}" if n else "gec00"

    def one(s):
        if euro:
            base = f"{ECMWF}/{init:%Y%m%d}/{init:%H}z/aifs-ens/0p25/enfo/{init:%Y%m%d%H}0000-{s}h-enfo-{'pf' if n else 'cf'}"
            rng = {}
            for line in get(base + ".index", tries=3).text.splitlines():
                r = json.loads(line) if line.startswith("{") else {}
                if r.get("levtype") == "sfc" and r.get("param") in ("msl", "2t") and int(r.get("number", 0) or 0) == n:
                    rng[r["param"]] = f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"
            url, want = base + ".grib2", [rng["msl"], rng["2t"]]
        else:
            url = f"{GEFS}/gefs.{init:%Y%m%d}/{init:%H}/atmos/pgrb2ap5/{m}.t{init:%H}z.pgrb2a.0p50.f{s:03d}"
            idx = get(url + ".idx", tries=3).text
            want = [idx_range(idx, k) for k in (":PRMSL:mean sea level:", ":TMP:2 m above ground:")]
        if None in want:
            raise RuntimeError(f"{member}: hour {s} is incomplete")
        (la, lo, p), (_, _, t) = [decode(get(url, {"Range": w}, tries=3).content) for w in want]
        return s, la, lo, (p / 100, (t - 273.15) * 1.8 + 32)
    with ThreadPoolExecutor(12) as ex:
        got = list(ex.map(one, steps))
    return got[0][1], got[0][2], {s: f for s, _, _, f in got}


def centers(p, la, lo, sign):
    """Lows (sign 1) or highs (-1): the extreme point within about 5 degrees, away from the edge."""
    from scipy.ndimage import minimum_filter
    q = p * sign
    k = int(round(10 / abs(la[1] - la[0]))) | 1
    jj, ii = np.where(q == minimum_filter(q, k, mode="nearest"))
    lim = 1012 if sign > 0 else -1020
    return [(la[j], lo[i], p[j, i]) for j, i in zip(jj, ii) if q[j, i] < lim]


def play(member, init, out, mode="snow"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patheffects as pe
    import matplotlib.pyplot as plt
    import cartopy.crs as crs
    import cartopy.feature as feature
    from PIL import Image
    from scipy.interpolate import RegularGridInterpolator
    from scipy.ndimage import gaussian_filter

    out.mkdir(parents=True, exist_ok=True)
    m = re.search(r"#(\d+)", member)
    n = int(m.group(1)) if m else 0
    steps = list(range(6, 361, 6))
    heat = mode == "heat"
    la, lo, F = fetch_heat(member, init, n, steps) if heat else (fetch_aifs if member.startswith("European") else fetch_gefs)(init, n, steps)
    from weenie import at, heat_colors                                         # same Philadelphia number as the map
    if heat:
        fall = total = np.array([at(la, lo, F[s][1], *PHL) for s in steps])              # Philadelphia's temperature
        tcuts = list(range(20, 111, 5))
        tcols = heat_colors(tcuts)
    else:
        fall = np.array([at(la, lo, F[s][2], *PHL) / 25.4 * 10 for s in steps])
        total = np.cumsum(fall)
    name = member.replace("European AI", "ECMWF AIFS").replace("American GEFS", "NOAA GEFS")
    est = ZoneInfo("America/New_York")

    geo, proj = crs.PlateCarree(), crs.LambertConformal(-80, 38)
    fig = plt.figure(figsize=(SIZE / 100, SIZE / 100), dpi=100, facecolor="white")
    ax = fig.add_axes([0, .155, 1, .735], projection=proj)
    hw = 1.72e6
    hh = hw * .735
    ax.set_xlim(-hw, hw)
    ax.set_ylim(-hh + 6e4, hh + 6e4)
    ax.set_facecolor("#E3ECF1")
    ax.spines["geo"].set_edgecolor("#B0C3CC")
    ax.add_feature(feature.LAND.with_scale("50m"), facecolor="#FAFAF8", edgecolor="none", zorder=0)
    ax.add_feature(feature.LAKES.with_scale("50m"), facecolor="#E3ECF1", edgecolor="none", zorder=.5)
    ax.add_feature(feature.STATES.with_scale("50m"), facecolor="none", edgecolor="#5C7482", linewidth=.6, zorder=3)
    ax.add_feature(feature.COASTLINE.with_scale("50m"), edgecolor="#2F4858", linewidth=.9, zorder=3)
    xs = np.linspace(-hw, hw, 480)
    ys = np.linspace(-hh + 6e4, hh + 6e4, 353)
    ll = geo.transform_points(proj, *np.meshgrid(xs, ys))
    pts = (ll[:, :, 1], ll[:, :, 0])
    on = lambda f: RegularGridInterpolator((la, lo), f, bounds_error=False)(pts)      # noqa: E731
    px, py = proj.transform_point(PHL[1], PHL[0], geo)
    white = [pe.withStroke(linewidth=3, foreground="white")]
    ax.plot([px], [py], marker="*", ms=17, color=ORANGE, mec="white", mew=1.2, zorder=9)
    ax.text(.015, .025, "NOT A FORECAST", transform=ax.transAxes, ha="left", va="bottom", fontsize=11.5, weight="bold", color="white", zorder=12,
            bbox=dict(boxstyle="square,pad=0.4", facecolor=ORANGE, edgecolor="none"))
    fig.text(.025, .965, "The Weenie Model, played out", fontsize=18, weight="bold", color=INK, va="center")
    fig.text(.975, .965, name, fontsize=12.5, weight="bold", color=BRAND, va="center", ha="right")
    when = fig.text(.025, .917, "", fontsize=14.5, color=INK, va="center")
    hour = fig.text(.975, .917, "", fontsize=12.5, color=GRAY, va="center", ha="right")
    # snow in Philadelphia so far, or its temperature
    bx = fig.add_axes([.27, .062, .7, .072])
    if heat:
        X, Y, base = np.array(steps) / 24, total, total.min() - 4
        bx.set_ylim(base, total.max() + 4)
    else:
        X, Y, base = np.r_[0, steps] / 24, np.r_[0, total], 0
        bx.set_ylim(0, max(1.0, total[-1] * 1.12))
    bx.set_xlim(0, 15)
    bx.plot(X, Y, color="#9DB4BF", lw=1.4)
    for sp in ("top", "right", "left"):
        bx.spines[sp].set_visible(False)
    bx.spines["bottom"].set_color("#9DB4BF")
    bx.set_yticks([])
    bx.set_xticks(range(0, 16, 3), [f"Day {d}" if d else "Start" for d in range(0, 16, 3)], fontsize=9.5, color=GRAY)
    bx.tick_params(length=0)
    fig.text(.025, .125, "Philly temperature" if heat else "Philly snow so far", fontsize=11.5, color=GRAY, va="center")
    sofar = fig.text(.025, .083, "", fontsize=25, weight="bold", color=INK, va="center")
    if heat:
        fig.text(.025, .02, "°F", fontsize=9.5, color=GRAY, va="center")
        for i, c in enumerate(tcols):
            fig.add_artist(plt.Rectangle((.055 + i * .021, .012), .021, .016, facecolor=c, transform=fig.transFigure))
            if i % 4 == 3:
                fig.text(.055 + i * .021, .037, f"{tcuts[i - 1]}", fontsize=8.5, color=GRAY, va="center", ha="center")
    for (cuts, cols), x0, lab in () if heat else ((RAIN, .025, "Rain or ice"), (SNOW, .275, "Snow")):
        fig.text(x0, .02, lab, fontsize=9.5, color=GRAY, va="center")
        off = .1 if lab != "Snow" else .055
        for i, c in enumerate(cols):
            fig.add_artist(plt.Rectangle((x0 + off + i * .021, .012), .021, .016, facecolor=c, transform=fig.transFigure))
    fig.text(.975, .02, "Data: NOAA, ECMWF (CC BY 4.0)", fontsize=9, color=GRAY, va="center", ha="right")

    mark(fig, .985, .166)

    pngs, art = [], []
    for k, s in enumerate(steps):
        for a in art:
            a.remove()
        art = []
        p = F[s][0]
        if heat:
            art.append(ax.contourf(xs, ys, on(F[s][1]), levels=tcuts, colors=tcols, extend="both", antialiased=False, zorder=1.5))
            layers = ()
        else:
            _, pr, sn = F[s]
            snowy = sn >= pr * .5
            layers = ((RAIN, np.where(snowy, 0, pr)), (SNOW, np.where(snowy, pr, 0)))
        for (cuts, cols), fld in layers:
            q = on(gaussian_filter(fld / 25.4, .6 * .5 / abs(la[1] - la[0])))
            if np.nanmax(q) > cuts[0]:
                art.append(ax.contourf(xs, ys, q, levels=cuts, colors=cols, extend="max", antialiased=False, zorder=1.5))
        ps = gaussian_filter(p, 1.0 * .5 / abs(la[1] - la[0]))
        c = ax.contour(xs, ys, on(ps), levels=np.arange(920, 1068, 4), colors="#3B5566", linewidths=.75, alpha=.8, zorder=4)
        art.append(c)
        for sign, ch, col in ((1, "L", "#C0312B"), (-1, "H", "#1F5FA8")):
            for a, o, v in centers(ps, la, lo, sign):
                x, y = proj.transform_point(o, a, geo)
                if abs(x) < hw * .94 and -hh * .92 < y - 6e4 < hh * .92:
                    art.append(ax.text(x, y, ch, color=col, fontsize=23, weight="bold", ha="center", va="center", path_effects=white, zorder=10))
                    art.append(ax.text(x, y - hh * .075, f"{v:.0f}", color=col, fontsize=9.5, weight="bold", ha="center", va="center", path_effects=white, zorder=10))
        t = (init + timedelta(hours=s)).astimezone(est)
        when.set_text(f"{t:%A, %B} {t.day}, {t.hour % 12 or 12} {t:%p}")
        hour.set_text(f"Hour {s} of 360")
        sofar.set_text(f"{total[k]:.0f}°" if heat else f"{total[k]:.1f}\u2033")
        upto = k + 1 if heat else k + 2
        art.append(bx.fill_between(X[:upto], Y[:upto], base, color="#F9B04E" if heat else "#42B8C1", alpha=.45, lw=0))
        art += bx.plot([s / 24], [total[k]], "o", color=ORANGE, ms=7, clip_on=False)
        fig.canvas.draw()
        im = Image.fromarray(np.asarray(fig.canvas.buffer_rgba())[:, :, :3])
        im.save(out / f"f{k:03d}.webp", quality=80, method=4)
        q = out / f"tmp{k:03d}.png"
        banner([im], SIZE, 72).save(q)                                         # the video has the site's name across the top
        pngs.append(q)
    plt.close(fig)
    big = int(np.argmax(fall)) if heat or fall.max() > .05 else None
    try:
        import imageio_ffmpeg
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-framerate", "5", "-i", str(out / "tmp%03d.png"),
                        "-vf", "tpad=stop_mode=clone:stop_duration=2", "-r", "25", "-c:v", "libx264", "-crf", "21", "-pix_fmt", "yuv420p",
                        "-metadata", "copyright=Philadelphia Weather Authority, phillyweatherauthority.com", "-movflags", "+faststart",
                        str(out / "weenie.mp4")], check=True)
    except Exception as e:  # noqa: BLE001
        log(f"video not made: {e}")
    for q in pngs:
        q.unlink()
    info = {"id": f"{init:%Y%m%d%H}-{'a' if member.startswith('European') else 'g'}{n}{'-heat' if heat else ''}", "member": name, "frames": len(steps), "mode": mode, "storm": big,
            **({"peak_f": round(float(total.max()))} if heat else {"total_in": round(float(total[-1]), 1)}),
            "video": (out / "weenie.mp4").exists(), "times": [(init + timedelta(hours=s)).strftime("%Y-%m-%dT%H:%MZ") for s in steps]}
    (out / "play.json").write_text(json.dumps(info))
    log(f"play: {name}, {len(steps)} frames, {f'peak {total.max():.0f} F' if heat else f'{total[-1]:.1f} in'}, storm frame {big}")
