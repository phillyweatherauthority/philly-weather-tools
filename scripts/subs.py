#!/usr/bin/env python3
"""MJO phase forecast from ECMWF's extended-range ensemble (their published chart, CC BY 4.0), shown
under our own AIFS-SUBS version for comparison -> out/subs/mjo.png

Usage: subs.py <previous charts-data/subs dir>
"""
import io
import json
import shutil
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests
from PIL import Image

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

API = "https://charts.ecmwf.int/opencharts-api/v1/"
OUT, PREV = Path("out/subs"), Path(sys.argv[1] if len(sys.argv) > 1 else "prev")
INK, QUIET, PAPER = "#1e302b", "#56645a", "#fdfbf4"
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


def head(fig, title, sub):
    h = fig.get_figheight()
    fig.text(0.02, 1 - 0.18 / h, title, fontsize=17, weight="bold", color=INK, va="top")
    fig.text(0.02, 1 - 0.55 / h, sub, fontsize=10.5, color=QUIET, va="top")


def foot(fig, txt):
    fig.text(0.02, 0.1 / fig.get_figheight(), "Philadelphia Weather Authority  |  " + txt, fontsize=8, color=QUIET)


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
old = json.loads((PREV / "mjo_ecmwf.json").read_text()) if (PREV / "mjo_ecmwf.json").exists() else {}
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


if not step("mjo", ["mjo.png"], mjo, info) and "mjo_run" in old:
    info["mjo_run"] = old["mjo_run"]
(OUT / "mjo_ecmwf.json").write_text(json.dumps(info, indent=1))
log(json.dumps(info, indent=1))
