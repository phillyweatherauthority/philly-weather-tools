#!/usr/bin/env python3
"""Fixed prep work for the site's Claude tasks, so Claude spends usage on writing only.

Runs after the data mirror and writes to data/prep/:
  brief_packet.md    everything the daily brief needs in one file: dates, slug, freshness
                     checks, NWS forecast, finished 7-day table, discussion, alerts, drivers
  gate_game_day.txt, gate_pattern_shift.txt, gate_snow_day.txt
                     one line each: "RUN|SKIP <generated UTC> <reason>"

Gates fail open: anything missing, stale or unreadable gives RUN, so a data problem can
never hide an event, a pattern change or a storm. Standard library only.
"""
import datetime as dt
import html
import json
import os
import re
import urllib.request
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
NOW = dt.datetime.now(UTC)
TODAY = NOW.astimezone(ET).date()
MIRROR, OUT = os.path.join("data", "mirror"), os.path.join("data", "prep")
CHARTS = "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/"
STORM = "https://public-api.wordpress.com/rest/v1.1/sites/161838059/posts/5158?fields=title"
BIG = re.compile(r"winter\s+(storm|weather)|accumulating\s+snow|snow\s+(accumulation|squall)|freezing\s+rain|"
                 r"wintry\s+mix|ice\s+storm|nor'?easter|coastal\s+(storm|low)|arctic|polar\s+vortex|"
                 r"wind\s+chill|extreme\s+cold|cold\s+weather\s+advisory", re.I)
WINTRY = re.compile(r"snow|sleet|freezing|wintry|\bice\b|flurr|blizzard", re.I)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "PhillyWeatherAuthority prep"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8")


def raw(name):
    with open(os.path.join(MIRROR, name), encoding="utf-8") as f:
        return f.read()


def body(name):
    return "\n".join(x for x in raw(name).splitlines() if not x.startswith("# ")).strip()


def head(name, key):
    m = re.search(rf"^# {key}: (.*)$", raw(name), re.M)
    return m.group(1).strip() if m else ""


def when(s):
    s = re.sub(r"Z$", "+00:00", s.strip())
    t = dt.datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def age_h(s):
    return (NOW - when(s)).total_seconds() / 3600


def need_fresh(label, stamp, hours):
    a = age_h(stamp)
    if a > hours:
        raise RuntimeError(f"{label} is {a:.0f} h old")


def need_ok(*names):
    """Raise unless the mirror fetched each file successfully in its latest run."""
    man = json.loads(raw("manifest.json"))
    need_fresh("data mirror", man["generated_utc"], 12)
    for n in names:
        if not man["sources"][n]["ok"]:
            raise RuntimeError(f"{n} failed to update")
        if n == "nws_forecast_philadelphia.json":
            need_fresh("NWS forecast", periods()["updateTime"], 24)
        if n == "nws_afd_phi_latest.txt":
            need_fresh("Mount Holly discussion", head(n, "issued"), 14)


def periods():
    text = raw("nws_forecast_philadelphia.json")
    return json.loads(text[text.index("\n{") + 1 if text.startswith("#") else 0:])["properties"]


def pop(p):
    return (p.get("probabilityOfPrecipitation") or {}).get("value") or 0


def pday(p):
    return when(p["startTime"]).astimezone(ET).date()


# ---------------------------------------------------------------- gates
def gate_game_day():
    ev = json.loads(raw("philly_events.json"))
    need_fresh("event schedule", ev["generated_utc"], 12)
    if ev.get("errors"):
        return True, "a schedule source failed: " + "; ".join(ev["errors"])[:120]
    need_ok("nws_forecast_philadelphia.json")
    fc = periods()["periods"]
    days = {TODAY + dt.timedelta(days=1), TODAY + dt.timedelta(days=2)}
    hits = []
    for e in ev["events"]:
        day = when(e["start_utc"]).astimezone(ET).date()
        if day not in days:
            continue
        if e["team"] in ("Phillies", "Union"):
            wet = max([pop(p) for p in fc if pday(p) == day] or [100])
            if wet < 30 and TODAY.month < 10:   # October on may be postseason: always look
                continue
        hits.append(f"{e['title']} {day}")
    if hits:
        return True, "; ".join(hits)
    # Big public events the schedule feed does not carry
    md = (TODAY.month, TODAY.day)
    for a, b, name in (((4, 18), (5, 9), "Penn Relays / Broad Street Run season"),
                       ((6, 26), (7, 4), "Welcome America / July 4"),
                       ((11, 14), (11, 28), "Marathon / Thanksgiving parade season")):
        if a <= md <= b:
            return True, name
    if TODAY.weekday() == 4:
        return True, "Friday look for other big weekend events"
    return False, "no qualifying outdoor event tomorrow or the day after"


def driver_flags(p, e):
    """Thresholds from the Pattern Shift Alert and daily brief prompts, grouped by driver."""
    f = {}

    def add(group, text):
        f.setdefault(group, []).append(text)

    for model, key in (("AIFS", "aifs"), ("GEFS", "gefs")):
        big = [v for v in e[key]["median_by_day"] if v is not None and abs(v) >= 10]
        if len(big) >= 2:
            add("torque", f"{model} mountain torque median beyond 10 Hadleys on {len(big)} days")
    obs = e["observed"]
    if abs(obs["latest"]["value"] - obs["mean_last7"]) >= 10:
        add("torque", f"observed mountain torque {obs['latest']['value']} vs 7-day mean {obs['mean_last7']}")
    n = p["members"]
    for name in ("EPO", "WPO", "NAO"):
        for w in ("d6_10", "d11_15"):
            for model, r, m in (("AIFS", p["indices"][name][w], n),
                                ("GEFS", p["indices"][name]["gefs"][w], p["gefs_members"])):
                mean, neg = r["mean"], r["members_negative"]
                low, share = (-0.5, 1 / 2) if name == "NAO" else (-1, 2 / 3)
                if (mean <= low and neg >= m * share) or (mean >= 1 and m - neg >= m * 2 / 3):
                    add(name, f"{model} {name} {w} mean {mean}, {neg} of {m} members negative")
    for w in ("d6_10", "d11_15"):
        j = p["jet"][w]
        for side in ("west", "east"):
            d = j[f"axis_lat_{side}_pac_fc"] - j[f"axis_lat_{side}_pac_normal"]
            if abs(d) >= 4:
                add("jet", f"{side} Pacific jet axis {d:+.1f} degrees vs normal {w}")
        d = j["speed_160E_140W_fc"] - j["speed_160E_140W_normal"]
        if abs(d) >= 10:
            add("jet", f"160E-140W jet speed {d:+.1f} m/s vs normal {w}")
    for w, t in p["t850_philadelphia_F_anom"].items():
        agree = max(t["members_colder"], n - t["members_colder"])
        if abs(t["mean"]) >= 7 and agree >= n * 0.7:
            add("t850", f"Philadelphia 850 mb {t['mean']:+.1f}F {w}, {agree} of {n} members agree")
    rain = p["tropics_rain_fc"]
    wet = [k for wk in rain.values() for k, v in wk.items()
           if v > 0.5 and ("Maritime" in k or "West Pacific" in k)]
    for k in ("kelvin", "er", "mjo"):
        t = p["tropics_observed"][k]
        if t["active"] and 80 <= t["lon"] <= 180 and wet:
            add("tropics", f"{t['name']} near {t['where']} with AIFS rain above normal there")
    return f


def vortex_flags(p):
    pol = p["epflux"]["polar_10mb"]
    winds = {k: v["zonal_wind_60N_ms"] for k, v in pol.items()}
    if min(winds.values()) < 10:
        return [f"10 mb 60N wind forecast down to {min(winds.values())} m/s (warming watch)"]
    return []


def load_digest():
    p = json.loads(fetch(CHARTS + "pattern/summary.json"))
    e = json.loads(fetch(CHARTS + "eamt/summary.json"))
    return p, e


def gate_pattern(p, e):
    need_fresh("pattern digest", p["generated_utc"], 36)
    need_fresh("torque digest", e["generated_utc"], 36)
    f = driver_flags(p, e)
    hard = vortex_flags(p)
    need_ok("nws_forecast_philadelphia.json", "nws_afd_phi_latest.txt")
    # Lagging observed indices: a stale one neither opens nor closes the gate (as in the prompt)
    rows = [x.split() for x in body("index_mjo_romi_daily.txt").splitlines()
            if re.match(r"\d{4}-\d\d-\d\d", x)]
    if age_h(rows[-1][0]) <= 264 and float(rows[-1][3]) >= 1 and \
            (rows[-1][4] != rows[-8][4] or float(rows[-8][3]) < 1):
        hard.append(f"MJO phase {rows[-8][4]} to {rows[-1][4]}, amplitude {rows[-8][3]} to {rows[-1][3]}")
    for label, name, jump in (("AAM anomaly", "aam_global_latest.txt", 0.5),
                              ("AAM tendency", "aam_global_tendency_latest.txt", 0.15)):
        with open(os.path.join("data", name), encoding="utf-8") as fh:
            aam = [x.split() for x in fh if re.match(r"\d{4}\.", x)]
        new, old = float(aam[-1][1]), float(aam[-8][1])
        if age_h(aam[-1][0].replace(".", "-")) <= 120 and \
                (abs(new - old) >= jump or (label == "AAM anomaly" and new * old < 0)):
            hard.append(f"{label} went from {old:.2f} to {new:.2f} in a week")
    nao = [x.split(",") for x in body("index_nao_daily.csv").splitlines() if x[:2] == "20"]
    new, old = float(nao[-1][3]), float(nao[-8][3])
    if age_h("-".join(v.zfill(2) for v in nao[-1][:3])) <= 192 and new * old < 0 and abs(new - old) >= 1:
        hard.append(f"observed NAO flipped from {old:.2f} to {new:.2f}")
    if any(WINTRY.search(x["detailedForecast"]) for x in periods()["periods"]):
        hard.append("wintry weather in the 7-day forecast")
    if BIG.search(discussion("nws_afd_phi_latest.txt") + discussion("nws_afd_phi_previous.txt")):
        hard.append("the Mount Holly discussion mentions a notable storm or cold outbreak")
    flat = [x for v in f.values() for x in v]
    if hard or flat:
        return True, "; ".join(hard + flat)
    return False, "no driver past its threshold"


def gate_snow():
    town = json.loads(raw("nws_town_snow.json"))
    need_fresh("town snow feed", town["fetched_utc"], 12)
    need_ok("nws_forecast_philadelphia.json", "nws_afd_phi_latest.txt", "nws_alerts_philadelphia.txt")
    if len(town["towns"]) < 24:
        return True, f"only {len(town['towns'])} of 24 towns in the snow feed"
    title = html.unescape(json.loads(fetch(STORM))["title"])
    if title.strip() != "Philadelphia Storm Updates":
        return True, f"storm page is active: {title}"
    last = str(TODAY + dt.timedelta(days=4))
    for name, t in town["towns"].items():
        snow = sum(v for d, v in t["snow_by_day"].items() if d <= last)
        # Half the snow-call thresholds, so a school-only event or a late trend is not missed
        if snow >= 0.5 or t["ice_72h"] >= 0.01:
            return True, f"{name}: {snow:.1f} in snow in 4 days, {t['ice_72h']} in ice in 72 h"
    if not body("nws_alerts_philadelphia.txt").startswith("No active alerts"):
        return True, "an NWS alert is active for Philadelphia"
    fc = periods()["periods"][:8]
    if any(WINTRY.search(x["detailedForecast"]) for x in fc):
        return True, "wintry weather in the city forecast in the next four days"
    if min(x["temperature"] for x in fc) <= 20:
        return True, "cold enough for possible school delays"
    if BIG.search(discussion("nws_afd_phi_latest.txt") + discussion("nws_afd_phi_previous.txt")):
        return True, "the Mount Holly discussion mentions a winter event"
    return False, "no snow, ice or extreme cold in NWS data and the storm page is idle"


def write_gate(name, fn):
    try:
        run, why = fn()
    except Exception as ex:  # noqa: BLE001 - fail open
        run, why = True, f"could not check ({type(ex).__name__}: {ex})"
    why = re.sub(r"\s+", " ", why)[:600]
    line = f"{'RUN' if run else 'SKIP'} {NOW:%Y-%m-%dT%H:%MZ} {why}"
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        f.write(line + "\n")
    print(name, line)


# ---------------------------------------------------------------- brief packet
def discussion(name):
    """The discussion without its aviation, marine and climate sections."""
    parts = re.split(r"^&&\s*$", body(name), flags=re.M)
    keep = [x.strip() for x in parts
            if not re.match(r"\s*\.(AVIATION|MARINE|CLIMATE|EQUIPMENT|TIDES)", x)]
    return "\n\n".join(x for x in keep if x and x != "$$")


def table(ps):
    rows = []
    for i, p in enumerate(ps):
        if not p["isDaytime"] or len(rows) == 7:
            continue
        low = ps[i + 1]["temperature"] if i + 1 < len(ps) else None
        hl = f"{p['temperature']} / {low}" if low is not None else f"{p['temperature']}"
        m = re.search(r"Chance of precipitation is (\d+)%", p["detailedForecast"])
        chance = int(m.group(1)) if m else 0
        text = p["detailedForecast"].lower()
        wet = chance or re.search(r"rain|snow|shower|sleet|drizzle|thunder", text)
        rain = f"{chance or pop(p)}%" if wet else "Dry"
        rows.append(f"<tr><td><strong>{pday(p):%a}</strong></td><td>{p['shortForecast']}</td>"
                    f"<td>{hl}</td><td>{rain}</td></tr>")
    return ('<!-- wp:table {"hasFixedLayout":false,"className":"is-style-stripes"} -->\n'
            '<figure class="wp-block-table is-style-stripes"><table><thead><tr><th>Day</th><th>Sky</th>'
            '<th>High / Low</th><th>Rain</th></tr></thead><tbody>' + "".join(rows) +
            '</tbody></table><figcaption class="wp-element-caption">Philadelphia at a glance. '
            'Temperatures in degrees Fahrenheit.</figcaption></figure>\n<!-- /wp:table -->')


def packet():
    man = json.loads(raw("manifest.json"))
    props = periods()
    upd = when(props["updateTime"]).astimezone(ET)
    afd_age = age_h(head("nws_afd_phi_latest.txt", "issued"))
    checks = [
        ("Mirror under 18 h old", age_h(man["generated_utc"]) <= 18),
        ("NWS forecast updated today", upd.date() == TODAY and
         man["sources"]["nws_forecast_philadelphia.json"]["ok"]),
        ("Mount Holly discussion under 12 h old", afd_age <= 12 and
         man["sources"]["nws_afd_phi_latest.txt"]["ok"]),
        ("Alerts file ok", man["sources"]["nws_alerts_philadelphia.txt"]["ok"]),
    ]
    out = [f"# Daily brief packet for {TODAY:%A}, {TODAY:%B} {TODAY.day}, {TODAY.year}",
           f"packet_date: {TODAY}", f"generated_utc: {NOW:%Y-%m-%dT%H:%MZ}", "", "## Freshness checks"]
    out += [f"- {'PASS' if ok else 'FAIL'}: {n}" for n, ok in checks]
    month = f"{TODAY:%B}".lower()
    out += ["", "## Ready-made fields",
            f"- date: {TODAY}T07:00:00",
            f"- slug: philadelphia-weather-forecast-{month}-{TODAY.day}-{TODAY.year}",
            f"- X link: https://phillyweatherauthority.com/{TODAY:%Y/%m/%d}/philadelphia-weather-forecast-"
            f"{month}-{TODAY.day}-{TODAY.year}/",
            f"- X scheduled_at: {dt.datetime.combine(TODAY, dt.time(7), ET).isoformat()}",
            f"- Forecast issued: {upd:%-I:%M %p} {upd:%A} (Philadelphia city point), "
            f"{head('nws_forecast_philadelphia.txt', 'source')}",
            f"- Discussion issued: {when(head('nws_afd_phi_latest.txt', 'issued')).astimezone(ET):%-I:%M %p %A}, "
            f"{head('nws_afd_phi_latest.txt', 'source')}",
            "", "## Seven-day table (numbers are final; shorten each Sky cell to two to four words)",
            table(props["periods"]), "", "## NWS forecast by period"]
    for p in props["periods"]:
        out.append(f"- {p['name']} ({pday(p):%a %b} {pday(p).day}): {p['detailedForecast']}")
    out += ["", "## Alerts", body("nws_alerts_philadelphia.txt"), "", "## Mount Holly discussion",
            discussion("nws_afd_phi_latest.txt")]
    if len(discussion("nws_afd_phi_latest.txt")) < 1500:
        out += ["", "## Previous discussion (the latest is a short update)",
                discussion("nws_afd_phi_previous.txt")]
    out += ["", "## Full part two triggers (thresholds already checked)"]
    try:
        p, e = load_digest()
        need_fresh("pattern digest", p["generated_utc"], 36)
        need_fresh("torque digest", e["generated_utc"], 36)
        flags = [x for v in driver_flags(p, e).values() for x in v] + vortex_flags(p)
        out += [f"- {x}" for x in flags] or ["- none"]
        out.append(f"- Digest generated {p['generated_utc']}: {CHARTS}pattern/summary.md")
    except Exception as ex:  # noqa: BLE001
        out.append(f"- could not check: {ex}. Read the digest directly.")
    with open(os.path.join(OUT, "brief_packet.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print("brief_packet.md", checks)


def main():
    os.makedirs(OUT, exist_ok=True)
    write_gate("gate_game_day.txt", gate_game_day)
    write_gate("gate_pattern_shift.txt", lambda: gate_pattern(*load_digest()))
    write_gate("gate_snow_day.txt", gate_snow)
    try:
        packet()
    except Exception as ex:  # noqa: BLE001 - a missing packet sends the brief to the mirror files
        path = os.path.join(OUT, "brief_packet.md")
        if os.path.exists(path):
            os.remove(path)
        print(f"FAILED brief_packet.md: {type(ex).__name__}: {ex}")


if __name__ == "__main__":
    main()
