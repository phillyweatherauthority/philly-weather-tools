#!/usr/bin/env python3
"""NWS forecast snowfall and ice for each town on the snow-call map.

Reads the NWS gridded forecast (api.weather.gov gridpoints) at every town in
data/philly_towns.json and writes data/mirror/nws_town_snow.json with, per town,
the forecast snowfall and ice accretion over the next 24, 48 and 72 hours (inches)
and by calendar day (America/New_York). The snow day share kit task reads it to
propose first and final calls. Writes nothing if fewer than half the towns answer.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.request
from zoneinfo import ZoneInfo

UA = "PhillyWeatherAuthority town snow feed (phillyweatherauthority.com)"
TOWNS = os.path.join("data", "philly_towns.json")
OUT = os.path.join("data", "mirror", "nws_town_snow.json")
NOW = dt.datetime.now(dt.timezone.utc)
ET = ZoneInfo("America/New_York")


def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/geo+json"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def dur_hours(iso):
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?", iso)
    return int(m.group(1) or 0) * 24 + int(m.group(2) or 0)


def spread(values, key):
    """Hourly inches from an NWS layer of interval totals in mm."""
    hourly = {}
    for v in (values or {}).get("values", []):
        start_s, dur = v["validTime"].split("/")
        start = dt.datetime.fromisoformat(start_s)
        hrs = max(dur_hours(dur), 1)
        inch = (v["value"] or 0) / 25.4 / hrs
        for h in range(hrs):
            t = start + dt.timedelta(hours=h)
            hourly[t] = hourly.get(t, 0) + inch
    return hourly


def main():
    data = json.load(open(TOWNS))
    changed = False
    out, ok = {}, 0
    issued = None
    for t in data["towns"]:
        try:
            if "grid" not in t:
                p = get(f"https://api.weather.gov/points/{t['lat']:.4f},{t['lon']:.4f}")["properties"]
                t["grid"] = f"{p['gridId']}/{p['gridX']},{p['gridY']}"
                changed = True
            g = get(f"https://api.weather.gov/gridpoints/{t['grid']}")["properties"]
            issued = issued or g.get("updateTime")
            snow, ice = spread(g.get("snowfallAmount"), "snow"), spread(g.get("iceAccumulation"), "ice")
            rec = {"grid": t["grid"], "updateTime": g.get("updateTime")}
            for hrs in (24, 48, 72):
                end = NOW + dt.timedelta(hours=hrs)
                rec[f"snow_{hrs}h"] = round(sum(v for k, v in snow.items() if NOW <= k < end), 1)
                rec[f"ice_{hrs}h"] = round(sum(v for k, v in ice.items() if NOW <= k < end), 2)
            days = {}
            for k, v in snow.items():
                if k >= NOW - dt.timedelta(hours=1):
                    day = k.astimezone(ET).strftime("%Y-%m-%d")
                    days[day] = round(days.get(day, 0) + v, 1)
            rec["snow_by_day"] = {d: v for d, v in sorted(days.items())[:7] if v >= 0.05}
            out[t["name"]] = rec
            ok += 1
        except Exception as e:  # noqa: BLE001
            print(f"FAILED {t['name']}: {e}", file=sys.stderr)
    if changed:
        json.dump(data, open(TOWNS, "w"), indent=1)
    if ok < len(data["towns"]) / 2:
        sys.exit(f"Only {ok} towns answered; keeping the previous file.")
    body = {"source": "NWS gridded forecast via api.weather.gov (snowfallAmount, iceAccumulation)",
            "fetched_utc": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), "units": "inches",
            "note": "Totals start at fetched_utc. Use alongside the Mount Holly discussion; NWS grids are its forecast.",
            "towns": out}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(body, open(OUT, "w"), indent=1)
    top = sorted(out.items(), key=lambda kv: -kv[1]["snow_72h"])[:5]
    print(f"Wrote {ok} towns. Most snow next 72 h: " + ", ".join(f"{k} {v['snow_72h']}" for k, v in top))


if __name__ == "__main__":
    main()
