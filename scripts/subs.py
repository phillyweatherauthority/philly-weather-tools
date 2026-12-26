#!/usr/bin/env python3
"""Week-by-week outlook, weeks 3 to 6, from ECMWF's AI sub-seasonal model (AIFS-SUBS), plus
the 46-day MJO phase forecast from ECMWF's extended-range ensemble.

The model's raw data is not in ECMWF's open data yet, but its charts are (CC BY 4.0, about five
days behind). The maps are cropped and relabeled in Fahrenheit and inches; the Philadelphia
numbers are read from the vector PDF of ECMWF's point chart, so they are exact, not eyeballed.

  temp.png, precip.png, z500.png   weekly anomaly maps, four weeks
  philly.png                       Philadelphia, each week's most likely value and range
  mjo.png                          MJO phase diagram
  summary.json                     numbers and wording for the page (js/pwa-subs.js)

Usage: subs.py <previous charts-data/subs dir>   ->  out/subs/      (FORCE=1 rebuilds the same run)
"""
import io
import json
import os
import shutil
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests
from PIL import Image

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

API = "https://charts.ecmwf.int/opencharts-api/v1/"
OUT, PREV = Path("out/subs"), Path(sys.argv[1] if len(sys.argv) > 1 else "prev")
INK, QUIET, PAPER = "#1e302b", "#56645a", "#fdfbf4"
LAT, LON = 39.87, -75.23
S = requests.Session()
S.headers["User-Agent"] = "phillyweatherauthority.com sub-seasonal charts"
now = datetime.now(timezone.utc)
plt.rcParams.update({"font.family": "DejaVu Sans", "figure.facecolor": PAPER, "savefig.dpi": 130})


def log(m):
    print(m, flush=True)


def get(u, **p):
    """Polite: spaced out, and waits when told to."""
    for t in range(5):
        time.sleep(6 if t == 0 else 45 * t)
        r = S.get(u, params=p or None, timeout=180)
        if r.status_code not in (429, 500, 502, 503, 504):
            r.raise_for_status()
            return r
        log(f"  {r.status_code}, waiting")
    r.raise_for_status()


def newest(product):
    ax = get(f"{API}packages/opencharts/products/{product}/axis/").json()["axis"]
    v = next(a for a in ax if a["name"] == "base_time")["values"]
    return max(datetime.strptime(x["value"], "%Y%m%d%H%M") for x in v)


def chart(product, **p):
    p = {k: v.strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(v, datetime) else v for k, v in p.items()}
    j = get(f"{API}products/{product}/", **p).json()["data"]
    return get(j["link"]["href"]).content, j["attributes"].get("description", "")


def d(t, year=False):
    return t.strftime("%b ") + str(t.day) + (t.strftime(", %Y") if year else "")


def span(a, b):                       # the week is a..b with b exclusive
    b = b - timedelta(days=1)
    return f"{d(a)} - {d(b)}"


def head(fig, title, sub):
    h = fig.get_figheight()
    fig.text(0.02, 1 - 0.18 / h, title, fontsize=17, weight="bold", color=INK, va="top")
    fig.text(0.02, 1 - 0.55 / h, sub, fontsize=10.5, color=QUIET, va="top")


def foot(fig, txt):
    fig.text(0.02, 0.1 / fig.get_figheight(), "Philadelphia Weather Authority  |  " + txt, fontsize=8, color=QUIET)


# ── maps ──────────────────────────────────────────────────────────────────────
TEMP = ["#033957", "#0077b4", "#2eb9ff", "#99dbff", "#cceeff", "#ffd2cc", "#ffa899", "#ff5230", "#b21b00", "#570b00"]
RAIN = ["#5a2a02", "#b05500", "#ff8000", "#ffb066", "#ffd8b3", "#daf1a9", "#b8e85e", "#8bce00", "#659a00", "#527000"]
MAPS = {
    "temp": ("aifs-extended-anomaly-2t", "Weekly temperature compared with normal", TEMP, ["-18", "-11", "-5", "-2", "0", "+2", "+5", "+11", "+18"], "degrees F from normal"),
    "precip": ("aifs-extended-anomaly-tp", "Weekly precipitation compared with normal", RAIN, ["-3.5", "-2.4", "-1.2", "-0.4", "0", "+0.4", "+1.2", "+2.4", "+3.5"], "inches from normal"),
    "z500": ("aifs-extended-anomaly-z500", "The upper-air pattern: ridges and troughs", None, None, None),
}


def maptop(a):
    """Row where the map frame starts."""
    dark = (a[:, 100:1900].astype(int).sum(2) < 740).mean(1)
    return next(y for y in range(230, 330) if dark[y] > 0.8)


def maps(name, run, weeks):
    prod, title, cols, ticks, unit = MAPS[name]
    fig = plt.figure(figsize=(13, 10.1))
    head(fig, title, f"ECMWF's AI sub-seasonal model, average of about 100 forecasts, run {d(run, True)}. White: " + ("no clear signal" if cols else "close to normal"))
    for k, (a, b) in enumerate(weeks):
        png, desc = chart(prod, base_time=run, valid_time=b, projection="opencharts_north_america")
        want = f"Valid time: {a:%a %d %b %Y} - {b:%a %d %b %Y}"
        if want not in desc:
            raise SystemExit(f"{name}: got '{desc}', wanted '{want}'")
        im = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
        if im.shape[:2] != (1800, 2000):
            raise SystemExit(f"{name}: chart size changed {im.shape}")
        y0 = maptop(im)
        # the map is polar stereographic, centred on 100 W; constants fitted to its own grid lines
        r = 2287 * np.tan(np.radians(90 - LAT) / 2)
        px, py = 814 + r * np.sin(np.radians(LON + 100)), y0 - 533 + r * np.cos(np.radians(LON + 100))
        ax = fig.add_axes([0.02 + (k % 2) * 0.485, 0.535 - (k // 2) * 0.405, 0.475, 0.345])
        ax.imshow(im, interpolation="lanczos", aspect="auto")
        ax.set_xlim(330, 1560)
        ax.set_ylim(y0 + 855, y0 + 135)
        ax.plot(px, py, "o", ms=8, mfc="#ecc784", mec=INK, mew=1.6)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(span(a, b), loc="left", fontsize=13, weight="bold", color=INK, pad=5)
    lg = fig.add_axes([0.25, 0.062, 0.5, 0.02])
    lg.axis("off")
    if cols:
        for i, c in enumerate(cols):
            lg.add_patch(Rectangle((i, 0), 1, 1, fc=c))
        lg.set_xlim(0, 10)
        for i, t in enumerate(ticks):
            lg.text(i + 1, -0.35, t, ha="center", va="top", fontsize=9.5, color=INK)
        lg.text(10.15, 0.5, unit, fontsize=9.5, color=INK, va="center")
    else:
        g = np.zeros((1, 200, 3))
        t = np.linspace(0, 1, 100)[:, None]
        g[0, :100] = (1 - t) * [0, 0, 1] + t * [0, 0.9, 1]
        g[0, 100:] = (1 - t) * [1, 0.65, 0] + t * [1, 0.08, 0]
        lg.imshow(g, aspect="auto", extent=(0, 10, 0, 1))
        lg.set_ylim(0, 1)
        lg.text(0, -0.35, "Trough: lower heights, cooler and stormier", va="top", fontsize=9.5, color=INK)
        lg.text(10, -0.35, "Ridge: higher heights, milder and calmer", va="top", ha="right", fontsize=9.5, color=INK)
    lg.set_ylim(0, 1)
    dots = "Dashed lines mark the strongest signals. " if cols else "Black lines are the average 500 mb flow. "
    foot(fig, "Gold dot: Philadelphia. " + dots + "Maps: ECMWF (CC BY 4.0), cropped and relabeled.")
    fig.savefig(OUT / f"{name}.png")
    plt.close(fig)


# ── Philadelphia ──────────────────────────────────────────────────────────────
def near(c, want, tol=0.03):
    return c is not None and all(abs(p - q) < tol for p, q in zip(c, want))


def panel(page, col, run):
    """One panel of the point chart, from the PDF's own shapes: the axis from its tick labels,
    then each week's percentiles and the model's normal range."""
    dr = page.get_drawings()
    boxes = [g for g in dr if g["type"] == "f" and near(g["fill"], col) and 7 < g["rect"].width < 13 and g["rect"].y1 < 500]
    lo, hi = min(g["rect"].y0 for g in boxes), max(g["rect"].y1 for g in boxes)
    frame = next(g["rect"] for g in dr if g["rect"].width > 400 and g["rect"].height > 60 and g["rect"].y0 <= lo and g["rect"].y1 >= hi)
    ticks = sorted({round(g["rect"].y0, 2) for g in dr if near(g["color"], (0.2, 0.2, 0.2), 0.05) and 5 < g["rect"].width < 8 and g["rect"].height < 0.1
                    and abs(g["rect"].x1 - frame.x0) < 1 and frame.y0 - 1 < g["rect"].y0 < frame.y1 + 1})
    lab = []
    for w in page.get_text("words"):
        if w[2] < frame.x0 - 5:
            yc = (w[1] + w[3]) / 2
            t = min(ticks, key=lambda q: abs(q - yc))
            if abs(t - yc) < 3:
                try:
                    lab.append((t, float(w[4])))
                except ValueError:
                    pass
    if len(lab) < 4:
        raise ValueError(f"only {len(lab)} axis labels")
    y, v = np.array(lab).T
    m, c = np.polyfit(y, v, 1)
    if np.abs(m * y + c - v).max() > 0.02 * np.ptp(v):
        raise ValueError("axis labels do not line up")
    val = lambda q: float(m * q + c)                                               # noqa: E731
    days = frame.width / 42.5
    out = {}
    med = [g["rect"] for g in dr if near(g["color"], (0, 0, 0)) and 7 < g["rect"].width < 13 and g["rect"].height < 0.1 and frame.y0 - 1 < g["rect"].y0 < frame.y1 + 1]
    thin = [g["rect"] for g in dr if g["type"] == "fs" and near(g["fill"], col) and 3 < g["rect"].width < 7]
    band = [g for g in dr if g["type"] == "fs" and g["rect"].width > 300 and frame.y0 - 1 < g["rect"].y0 and g["rect"].y1 < frame.y1 + 1]
    wide = max(band, key=lambda g: g["rect"].height)
    pts = [p for it in wide["items"] for p in it[1:] if hasattr(p, "x")]
    for g in boxes:
        x = (g["rect"].x0 + g["rect"].x1) / 2
        k = int(round((x - frame.x0) / days / 7))                                   # drawn at the end of its week
        mm = [r for r in med if abs((r.x0 + r.x1) / 2 - x) < 1]
        tt = [r for r in thin if abs((r.x0 + r.x1) / 2 - x) < 1 and frame.y0 - 1 < r.y0 < frame.y1 + 1]
        cl = [p.y for p in pts if abs(p.x - x) < 1]
        if len(mm) != 1 or len(tt) != 2 or len(cl) < 2:
            raise ValueError(f"week {k}: {len(mm)} medians, {len(tt)} ranges, {len(cl)} climate points")
        q = sorted(val(z) for z in (max(r.y1 for r in tt), g["rect"].y1, mm[0].y0, g["rect"].y0, min(r.y0 for r in tt)))
        out[k] = {"p10": q[0], "p25": q[1], "p50": q[2], "p75": q[3], "p90": q[4], "n10": val(max(cl)), "n90": val(min(cl))}
    if sorted(out) != [1, 2, 3, 4, 5, 6]:
        raise ValueError(f"weeks found: {sorted(out)}")
    return out


def above(w):
    """Share of forecasts above normal, read off the percentiles."""
    q = [w["p10"], w["p25"], w["p50"], w["p75"], w["p90"]]
    return 1 - float(np.interp(0, np.maximum.accumulate(q), [0.1, 0.25, 0.5, 0.75, 0.9], left=0.05, right=0.95))


def words(t, p):
    m, w = t["p50"], above(t)
    share = max(w, 1 - w)
    n = max(1, int(round(abs(m))))
    say = f"around {n} F {'above' if m > 0 else 'below'} normal"
    warm = "warmer" if m > 0 else "colder"
    if share >= 0.8:
        a = f"{warm} than normal is likely, {say}"
    elif share >= 0.6 and abs(m) >= 1:
        a = f"leans {warm}, {say} (about {round(share * 10)} in 10 forecasts)"
    else:
        a = "near normal, with no real lean either way"
    r = above(p)
    b = "Leans wetter than normal" if r >= 0.6 and p["p50"] >= 0.2 else "Leans drier than normal" if r <= 0.3 and p["p50"] <= -0.2 else "No clear signal for rain or snow"
    return a[0].upper() + a[1:] + ". " + b + "."


def philly(run, info):
    import pymupdf as fitz
    pdf, _ = chart("aifs_opencharts_extended_meteogram", base_time=run, lat=LAT, lon=LON, station_name="Philadelphia", format="pdf")
    page = fitz.open(stream=pdf, filetype="pdf")[0]
    txt = " ".join(page.get_text().split())
    if f"{run:%d %B %Y}" not in txt:
        raise ValueError("point chart is for another run")
    T, P = panel(page, (0.9, 0.36, 0.41), run), panel(page, (0.49, 0.89, 0.51), run)
    scale = lambda q, f: {k: {n: round(v * f, 2) for n, v in w.items()} for k, w in q.items()}       # noqa: E731
    T, P = scale(T, 1.8), scale(P, 1 / 25.4)
    ks = [k for k in range(1, 7) if run + timedelta(days=7 * k) > now.replace(tzinfo=None) + timedelta(days=3)]
    lab = [span(run + timedelta(days=7 * (k - 1)), run + timedelta(days=7 * k)) for k in ks]
    info["weeks"] = [{"week": k, "dates": lb, "temp_f": T[k], "precip_in": P[k], "text": words(T[k], P[k])} for k, lb in zip(ks, lab)]
    fig = plt.figure(figsize=(12, 8.6))
    head(fig, "Philadelphia, week by week", f"ECMWF's AI sub-seasonal model, about 100 forecasts, run {d(run, True)}. Weekly averages compared with normal")
    for n, (q, ttl, unit, hot, cold) in enumerate([(T, "Temperature, degrees F from normal", " F", "#c4483a", "#3f6fb5"), (P, "Precipitation, inches from normal", " in", "#2f8a55", "#b07a35")]):
        ax = fig.add_axes([0.07, 0.53 - n * 0.41, 0.9, 0.32])
        x = np.arange(len(ks))
        ax.fill_between(np.r_[-0.5, x, len(ks) - 0.5], [q[ks[0]]["n10"]] + [q[k]["n10"] for k in ks] + [q[ks[-1]]["n10"]],
                        [q[ks[0]]["n90"]] + [q[k]["n90"] for k in ks] + [q[ks[-1]]["n90"]], color="#e6e6d9", lw=0)
        ax.axhline(0, color=INK, lw=1)
        for i, k in enumerate(ks):
            w = q[k]
            c = hot if w["p50"] >= 0 else cold
            ax.plot([i, i], [w["p10"], w["p90"]], color=c, lw=5, alpha=0.4, solid_capstyle="round")
            ax.plot([i, i], [w["p25"], w["p75"]], color=c, lw=17, solid_capstyle="butt")
            ax.plot(i, w["p50"], "o", ms=9, mfc=PAPER, mec=INK, mew=1.6, zorder=5)
            v = f"{w['p50']:+.0f}" if n == 0 else f"{w['p50']:+.1f}"
            v = v.replace("+0.0", "0").replace("-0.0", "0") if n else ("0" if v in ("+0", "-0") else v)
            ax.text(i + 0.13, w["p50"] + (0.05 * (max(q[z]["p90"] for z in ks) - min(q[z]["p10"] for z in ks)) if abs(w["p50"]) < 0.4 * (1 if n == 0 else 0.1) else 0), v + unit, fontsize=12, weight="bold", color=INK, va="center")
        ax.set_xlim(-0.5, len(ks) - 0.5)
        lo, hi = min(w[z] for k in ks for w in [q[k]] for z in ("p10", "n10")), max(w[z] for k in ks for w in [q[k]] for z in ("p90", "n90"))
        ax.set_ylim(lo - 0.08 * (hi - lo), hi + 0.08 * (hi - lo))
        ax.set_xticks(x, lab, fontsize=11.5, weight="bold", color=INK)
        ax.tick_params(length=0, colors=INK)
        ax.set_facecolor(PAPER)
        for z in ("top", "right", "bottom", "left"):
            ax.spines[z].set_visible(False)
        ax.grid(axis="y", color="#d9dccf", lw=0.7)
        ax.set_axisbelow(True)
        ax.set_title(ttl, loc="left", fontsize=12.5, weight="bold", color=INK, pad=6)
    fig.text(0.07, 0.045, "Dot: middle forecast. Thick bar: half of the forecasts. Thin bar: 8 in 10. Gray band: how much a typical week varies.", fontsize=10, color=INK)
    foot(fig, "Nearest land point is in South Jersey. Data: ECMWF (CC BY 4.0), converted to F and inches.")
    fig.savefig(OUT / "philly.png")
    plt.close(fig)


def mjo(info):
    run = newest("mofc_multi_mjo_family_index")
    png, _ = chart("mofc_multi_mjo_family_index", base_time=run)
    im = Image.open(io.BytesIO(png)).convert("RGB")
    if im.size != (2000, 1800):
        raise ValueError(f"chart size changed {im.size}")
    fig = plt.figure(figsize=(9.6, 10.3))
    head(fig, "MJO forecast, six weeks out", f"ECMWF extended-range ensemble, 101 forecasts, run {d(run, True)}")
    ax = fig.add_axes([0.02, 0.075, 0.96, 0.85])
    a = np.asarray(im).astype(float) / 255
    a = a * np.array([0xfd, 0xfb, 0xf4]) / 255                                      # onto the site's paper color
    ax.imshow(a, interpolation="lanczos")
    ax.set_xlim(405, 1625)
    ax.set_ylim(1540, 355)
    ax.axis("off")
    fig.text(0.02, 0.042, "Black line: average path for 46 days. Dots: single forecasts. Gray: where it has been the last 30 days.\nInside the circle the MJO is weak.", fontsize=9.5, color=INK, linespacing=1.4)
    foot(fig, "Chart: ECMWF (CC BY 4.0), cropped.")
    fig.savefig(OUT / "mjo.png")
    plt.close(fig)
    info["mjo_run"] = f"{run:%Y-%m-%d}"


OUT.mkdir(parents=True, exist_ok=True)
old = json.loads((PREV / "summary.json").read_text()) if (PREV / "summary.json").exists() else {}
info = {"generated": now.strftime("%Y-%m-%dT%H:%MZ"), "failed": []}


def step(name, files, f, *a):
    try:
        f(*a)
        log(f"{name}: done")
        return True
    except (Exception, SystemExit):
        traceback.print_exc()
        info["failed"].append(name)
        for x in files:
            if (PREV / x).exists():
                shutil.copy(PREV / x, OUT / x)
        return False


try:
    run = newest("aifs-extended-anomaly-2t")
except Exception:
    traceback.print_exc()
    run = None
charts = ["temp.png", "precip.png", "z500.png", "philly.png"]
same = run is None or (old.get("run") == f"{run:%Y-%m-%d}" and not old.get("failed") and all((PREV / c).exists() for c in charts))
if same and not os.environ.get("FORCE"):
    log(f"no new AI sub-seasonal run ({old.get('run')})")
    for c in charts:
        if (PREV / c).exists():
            shutil.copy(PREV / c, OUT / c)
    for k in ("run", "run_text", "weeks"):
        if k in old:
            info[k] = old[k]
else:
    log(f"AI sub-seasonal run {run:%Y-%m-%d}")
    weeks = [(run + timedelta(days=7 * (k - 1)), run + timedelta(days=7 * k)) for k in (3, 4, 5, 6)]
    info["run"], info["run_text"] = f"{run:%Y-%m-%d}", f"{run:%B} {run.day}, {run.year}"
    if not step("philly", ["philly.png"], philly, run, info) and "weeks" in old:
        info.update({k: old[k] for k in ("run_text", "weeks") if k in old})
    for m in MAPS:
        step(m, [m + ".png"], maps, m, run, weeks)
if not step("mjo", ["mjo.png"], mjo, info) and "mjo_run" in old:
    info["mjo_run"] = old["mjo_run"]
(OUT / "summary.json").write_text(json.dumps(info, indent=1))
log(json.dumps(info, indent=1))
