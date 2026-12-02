#!/usr/bin/env python3
"""Upcoming outdoor games and big events in Philadelphia, for the homepage
"Today in Philadelphia" block (data/mirror/philly_events.json).

Team schedules come from ESPN's public site API. Only events whose venue is in
Philadelphia or Chester PA and is not indoors are kept, so road games and
Sixers/Flyers games drop out on their own. Fixed-date civic events are added
by rule. Writes the file only when at least one source answered, so a bad run
never blanks out a good file.
"""
import datetime as dt
import json
import os
import sys
import urllib.request

OUT = os.path.join("data", "mirror", "philly_events.json")
UA = "PhillyWeatherAuthority events feed (phillyweatherauthority.com)"
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
NOW = dt.datetime.now(dt.timezone.utc)
HORIZON = NOW + dt.timedelta(days=14)
CITIES = {"philadelphia", "chester"}

# (label, sport path, team id, expected name fragment, extra query strings)
TEAMS = [
    ("Eagles", "football/nfl", "phi", "Eagles", ["", "?seasontype=3"]),
    ("Phillies", "baseball/mlb", "phi", "Phillies", ["", "?seasontype=3"]),
    ("Union", "soccer/usa.1", None, "Philadelphia Union", [""]),
    ("Temple", "football/college-football", "218", "Temple", [""]),
    ("Penn", "football/college-football", "219", "Penn", [""]),
    ("Army-Navy", "football/college-football", "2426", "Navy", [""]),
]


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def union_id():
    data = get(f"{ESPN}/soccer/usa.1/teams")
    for sp in data.get("sports", []):
        for lg in sp.get("leagues", []):
            for t in lg.get("teams", []):
                if "Philadelphia" in t["team"].get("displayName", ""):
                    return t["team"]["id"]
    raise RuntimeError("Philadelphia Union not found in the MLS team list")


def team_events(label, path, tid, expect, queries):
    if tid is None:
        tid = union_id()
    out = []
    for q in queries:
        data = get(f"{ESPN}/{path}/teams/{tid}/schedule{q}")
        name = data.get("team", {}).get("displayName", "")
        if expect not in name:
            raise RuntimeError(f"{label}: team id {tid} is {name!r}")
        for ev in data.get("events", []):
            comp = (ev.get("competitions") or [{}])[0]
            venue = comp.get("venue") or {}
            city = (venue.get("address") or {}).get("city", "")
            if city.lower() not in CITIES or venue.get("indoor"):
                continue
            if label == "Army-Navy" and "Army" not in ev.get("name", ""):
                continue
            try:
                start = dt.datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            if not (NOW - dt.timedelta(hours=4) <= start <= HORIZON):
                continue
            tbd = bool((comp.get("status") or {}).get("type", {}).get("detail", "").upper().count("TBD")) \
                or bool(ev.get("timeValid") is False)
            sides = {c.get("homeAway"): (c.get("team") or {}).get("shortDisplayName")
                     for c in comp.get("competitors", [])}
            title = (f"{sides['away']} at {sides['home']}" if sides.get("away") and sides.get("home")
                     else ev.get("shortName") or ev.get("name"))
            out.append({
                "team": label,
                "title": title,
                "name": ev.get("name"),
                "start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "time_tbd": tbd,
                "venue": venue.get("fullName", ""),
                "city": city,
            })
    return out


def fixed_events():
    """Civic events with fixed dates. Times are approximate starts, local."""
    out = []
    for year in (NOW.year, NOW.year + 1):
        nov1 = dt.date(year, 11, 1)
        thanks = nov1 + dt.timedelta(days=(3 - nov1.weekday()) % 7 + 21)
        for day, title, venue, hour in (
            (dt.date(year, 1, 1), "Mummers Parade", "Broad Street", 9),
            (thanks, "Thanksgiving Day Parade", "Benjamin Franklin Parkway", 8),
        ):
            # 9 a.m. Eastern in UTC: +5 h in winter (both dates are in EST)
            start = dt.datetime(day.year, day.month, day.day, hour + 5, 0, tzinfo=dt.timezone.utc)
            if NOW - dt.timedelta(hours=4) <= start <= HORIZON:
                out.append({"team": "", "title": title, "name": title,
                            "start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "time_tbd": False, "venue": venue, "city": "Philadelphia"})
    return out


def main():
    events, ok, errors = [], 0, []
    for spec in TEAMS:
        try:
            events += team_events(*spec)
            ok += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{spec[0]}: {e}")
            print(f"FAILED {spec[0]}: {e}", file=sys.stderr)
    events += fixed_events()
    if ok == 0:
        print("No schedule source answered; keeping the previous file.", file=sys.stderr)
        return
    seen, uniq = set(), []
    for e in sorted(events, key=lambda e: e["start_utc"]):
        key = (e["start_utc"], e["venue"])
        if key not in seen:
            seen.add(key)
            uniq.append(e)
    body = {"generated_utc": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "horizon_days": 14, "events": uniq, "errors": errors}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(body, f, indent=1)
    print(f"Wrote {len(uniq)} events ({ok}/{len(TEAMS)} sources ok)")
    for e in uniq:
        print(" ", e["start_utc"], e["title"], "-", e["venue"])


if __name__ == "__main__":
    main()
