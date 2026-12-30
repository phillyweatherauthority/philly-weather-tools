"""Runs before the model, four times a day. 1) Scores finished runs against the airport snow reports.
2) Reads the newest GFS and starts the model only if it shows a quarter inch of snow near Philadelphia in the next two days.
usage: check.py DATA_DIR [YYYYMMDDHH]   (a run given by hand skips the snow check)"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, str(Path(__file__).parent))
from common import AIRPORTS, GFS, HOURS, NEAR, get, gfs_snow, hrrr_snow  # noqa: E402

D = Path(sys.argv[1])
ASK = sys.argv[2] if len(sys.argv) > 2 else ""
NOW = datetime.now(timezone.utc)
ALWAYS = {"2026122912", "2026123000"}                                     # GFS start times to run no matter how little snow they show
ET = ZoneInfo("America/New_York")
UTC = timezone.utc


def load(name, default):
    f = D / name
    return json.loads(f.read_text()) if f.exists() else default


def when(s):
    return datetime.strptime(s, "%Y%m%d%H").replace(tzinfo=UTC)


def number(x):
    if x in (None, "M", ""):
        return None
    return 0.0 if x in ("T", 0.0001) else float(x)


def observed(init, hours):
    """Snow at each airport on the run's two calendar days, or a reason it cannot be compared."""
    days = [init.date(), init.date() + timedelta(days=1)]
    d0 = datetime(days[0].year, days[0].month, days[0].day, tzinfo=ET)
    d1 = d0 + timedelta(days=2)
    end = init + timedelta(hours=hours)
    a, b = min(init, d0).astimezone(UTC), max(end, d1).astimezone(UTC) + timedelta(days=1)
    txt = get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?station=PHL&data=wxcodes"
              f"&year1={a.year}&month1={a.month}&day1={a.day}&year2={b.year}&month2={b.month}&day2={b.day}"
              "&tz=Etc/UTC&format=onlycomma&latlon=no&report_type=3").text
    for ln in txt.splitlines()[1:]:
        p = ln.split(",")
        t = datetime.strptime(p[1], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        if "SN" in p[2] and (init <= t < end) != (d0 <= t < d1):
            return None, "snow in Philadelphia outside the hours both cover"
    out = {}
    for n, _, _, st in AIRPORTS:
        rows = {}
        for y in {x.year for x in days}:
            rows.update({r["valid"]: r for r in get(f"https://mesonet.agron.iastate.edu/json/cli.py?station={st}&year={y}").json()["results"]})
        v = [number(rows.get(str(x), {}).get("snow")) for x in days]
        if None not in v:
            out[n] = round(sum(v), 1)
    return out, ""


def score():
    """One row per storm: the earliest run that covered it from start to finish."""
    runs, storms = load("runs.json", []), load("storms.json", [])
    changed = False
    for r in sorted(runs, key=lambda x: x["run"]):
        init = when(r["run"])
        if r.get("done") or NOW < init + timedelta(hours=r["hours"] + 30):
            continue
        late = NOW > init + timedelta(days=6)
        if any(when(s["run"]) <= init < when(s["run"]) + timedelta(hours=48) for s in storms):
            r["done"], changed = "same storm as an earlier run", True
            continue
        try:
            obs, why = observed(init, r["hours"])
            if obs is None:
                r["done"], changed = why, True
                continue
            if "Philadelphia" not in obs or len(obs) < 8:
                raise ValueError(f"only {len(obs)} airports have reported")
            others = {"GFS": gfs_snow(init, r["hours"]), "HRRR": hrrr_snow(init, r["hours"])}
        except Exception as e:  # noqa: BLE001
            print(f"cannot score {r['run']} yet: {e}")
            if late:
                r["done"], changed = f"not scored: {e}", True
            continue
        rows = [{"place": n, "fell": obs[n], "Philly Run": r["snow"][n], **{m: round(v[n], 1) for m, v in others.items()}} for n in obs]
        miss = {m: round(sum(abs(x[m] - x["fell"]) for x in rows) / len(rows), 1) for m in ("Philly Run", "GFS", "HRRR")}
        storms.append({"run": r["run"], "days": [str(init.date()), str(init.date() + timedelta(days=1))], "rows": rows, "miss": miss})
        r["done"], changed = "scored", True
        print("scored", r["run"], miss)
    if changed:
        (D / "runs.json").write_text(json.dumps(runs))
        (D / "storms.json").write_text(json.dumps(sorted(storms, key=lambda s: s["run"], reverse=True)))


def main():
    try:
        score()
    except Exception as e:  # noqa: BLE001  - never let scoring stop a storm run
        print(f"::warning::scoring skipped: {e}")
    done = {r["run"] for r in load("runs.json", [])}
    if ASK:
        run, most, go = when(ASK), None, True
    else:
        t = NOW - timedelta(hours=3)
        run = t.replace(hour=t.hour // 6 * 6, minute=0, second=0, microsecond=0)
        go = False
        if f"{run:%Y%m%d%H}" in done:
            print("already have this run")
        else:
            for k in range(100):                                # wait up to 100 minutes for the GFS
                if all(requests.head(GFS.format(run, f) + ".idx", timeout=30).ok for f in range(HOURS, -1, -3)):
                    break
                if k == 99:
                    print("::warning::GFS is late, so this run is skipped")
                    return
                time.sleep(60)
            snow = gfs_snow(run)
            most = max(snow[n] for n in NEAR)
            go = most >= 0.25 or f"{run:%Y%m%d%H}" in ALWAYS
            print(f"{run:%Y%m%d%H}: most GFS snow near Philadelphia {most:.2f} in ->", "RUN" if go else "no run")
            st = {"checked": f"{datetime.now(UTC):%Y-%m-%dT%H:%MZ}", "snow": bool(go)}
            if go:                                              # when the first 24 hours should be posted
                st["ready"] = f"{datetime.now(UTC) + timedelta(hours=1, minutes=5):%Y-%m-%dT%H:%MZ}"
            (D / "status.json").write_text(json.dumps(st))
    with open(os.environ.get("GITHUB_OUTPUT", "/dev/stdout"), "a") as f:
        f.write(f"go={'yes' if go else 'no'}\nrun={run:%Y%m%d%H}\n")


main()
