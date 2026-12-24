#!/usr/bin/env python3
"""Mirror NWS and CPC data for the Philly Weather Authority daily brief.

Writes fresh copies to data/mirror/ so the brief task can read them from
raw.githubusercontent.com instead of stale cached web copies.
Every source is independent: one failure never stops the others.
Each output file starts with a header saying where it came from and when.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.request
from html.parser import HTMLParser

OUT = os.path.join("data", "mirror")
UA = "PhillyWeatherAuthority data mirror (phillyweatherauthority.com, github.com/phillyweatherauthority)"
LAT, LON = 39.9526, -75.1652          # Philadelphia city point
ZONE = "PAZ071"                        # Philadelphia County
NOW = dt.datetime.now(dt.timezone.utc)
manifest = {"generated_utc": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), "sources": {}}


def get(url, accept=None, tries=3):
    headers = {"User-Agent": UA, "Cache-Control": "no-cache", "Pragma": "no-cache"}
    if accept:
        headers["Accept"] = accept
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def write(name, body, source_url, issued=None, note=None):
    hdr = [f"# source: {source_url}",
           f"# fetched_utc: {manifest['generated_utc']}"]
    if issued:
        hdr.append(f"# issued: {issued}")
    if note:
        hdr.append(f"# note: {note}")
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        f.write("\n".join(hdr) + "\n" + body.rstrip() + "\n")
    manifest["sources"][name] = {"ok": True, "source": source_url, "issued": issued}


def fail(name, url, err):
    print(f"FAILED {name}: {err}", file=sys.stderr)
    manifest["sources"][name] = {"ok": False, "source": url, "error": str(err)[:300]}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag in ("p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4", "pre"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip:
            self.parts.append(d)


def html_text(html):
    p = _Text()
    p.feed(html)
    txt = "".join(p.parts)
    txt = re.sub(r"[ \t]+", " ", txt)
    return re.sub(r"\n\s*\n+", "\n\n", txt).strip()


def tail_csv(text, n=60):
    rows = [r for r in text.splitlines() if re.match(r"^\d{4},\d{1,2},\d{1,2},", r)]
    return "year,month,day,value\n" + "\n".join(rows[-n:])


def job(name, url, fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        fail(name, url, e)


# ---------------- NWS (api.weather.gov) ----------------
def nws_forecast():
    pts = json.loads(get(f"https://api.weather.gov/points/{LAT},{LON}", "application/geo+json"))
    p = pts["properties"]
    furl = p["forecast"]
    fc = json.loads(get(furl, "application/geo+json"))
    props = fc["properties"]
    loc = p.get("relativeLocation", {}).get("properties", {})
    lines = [f"Point: {LAT},{LON} ({loc.get('city')}, {loc.get('state')}); grid {p.get('gridId')} {p.get('gridX')},{p.get('gridY')}",
             f"updateTime: {props.get('updateTime')}",
             f"generatedAt: {props.get('generatedAt')}", ""]
    for per in props["periods"]:
        pop = (per.get("probabilityOfPrecipitation") or {}).get("value")
        lines.append(f"{per['name']} | {per['temperature']}{per['temperatureUnit']} | "
                     f"wind {per.get('windSpeed')} {per.get('windDirection')} | PoP {pop if pop is not None else 0}%")
        lines.append(f"  {per['detailedForecast']}")
    write("nws_forecast_philadelphia.txt", "\n".join(lines), furl, props.get("updateTime"))
    write("nws_forecast_philadelphia.json", json.dumps(fc, indent=1), furl, props.get("updateTime"))


def nws_afd():
    lst = json.loads(get("https://api.weather.gov/products/types/AFD/locations/PHI", "application/ld+json"))
    items = lst.get("@graph", [])
    if not items:
        raise RuntimeError("no AFD products listed")
    latest = items[0]
    prod = json.loads(get(latest["@id"], "application/ld+json"))
    write("nws_afd_phi_latest.txt", prod["productText"], latest["@id"], prod.get("issuanceTime"))
    # keep the previous issuance too, handy when the newest is only an aviation update
    if len(items) > 1:
        prev = json.loads(get(items[1]["@id"], "application/ld+json"))
        write("nws_afd_phi_previous.txt", prev["productText"], items[1]["@id"], prev.get("issuanceTime"))


def nws_alerts():
    url = f"https://api.weather.gov/alerts/active?zone={ZONE}"
    data = json.loads(get(url, "application/geo+json"))
    feats = data.get("features", [])
    if not feats:
        body = f"No active alerts for zone {ZONE} (Philadelphia County) as of fetch time."
    else:
        out = []
        for f_ in feats:
            p = f_["properties"]
            out.append(f"{p.get('event')} | severity {p.get('severity')} | onset {p.get('onset')} | ends {p.get('ends') or p.get('expires')}")
            out.append(f"  headline: {p.get('headline')}")
            out.append(f"  {(p.get('description') or '').strip()}")
            out.append("")
        body = "\n".join(out)
    write("nws_alerts_philadelphia.txt", body, url, data.get("updated"))


# ---------------- Observations (storm totals, gusts, river levels) ----------------
def _eastern(stamp):
    from zoneinfo import ZoneInfo
    return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))


def obs_phl():
    """Rain comes from the METAR hourly P group (Prrrr, hundredths of an inch) in the
    routine :54 reports only, because in-between special reports repeat the running hour."""
    start = (NOW - dt.timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"https://api.weather.gov/stations/KPHL/observations?start={start}&limit=500"
    feats = json.loads(get(url, "application/geo+json")).get("features", [])
    rows, seen = [], set()
    for f_ in feats:
        p = f_["properties"]
        raw = p.get("rawMessage") or ""
        t = _eastern(p["timestamp"])
        if not raw or t in seen:
            continue
        seen.add(t)
        wind = re.search(r"\b(?:\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?KT\b", raw)
        peak = re.search(r"\bPK WND \d{3}(\d{2,3})/\d{2,4}\b", raw)
        gusts = [int(g) for g in (wind and wind.group(2), peak and peak.group(1)) if g]
        rain = re.search(r"\bRMK\b.*\bP(\d{4})\b", raw)
        rows.append({"t": t, "routine": t.minute == 54, "raw": raw,
                     "rain": int(rain.group(1)) / 100 if rain else 0.0,
                     "gust": round(max(gusts) * 1.15078) if gusts else None,
                     "temp": (p.get("temperature") or {}).get("value")})
    rows.sort(key=lambda r: r["t"])
    hourly = [r for r in rows if r["routine"]]
    if not hourly:
        raise RuntimeError("no routine KPHL reports found")
    last = hourly[-1]["t"]
    today = [r for r in hourly if r["t"].date() == last.date()]

    def peak_gust(rs):
        g = [r for r in rs if r["gust"]]
        if not g:
            return "none reported"
        m = max(g, key=lambda r: r["gust"])
        return f"{m['gust']} mph (in the {m['t']:%a %b %d %I:%M %p} report)"

    out = ["Station: KPHL, Philadelphia International Airport. Preliminary automated reports, Eastern time.",
           f"Latest routine report: {last:%a %b %d %Y %I:%M %p}",
           f"Rain since midnight {last:%b %d}: {sum(r['rain'] for r in today):.2f} in "
           f"({len(today)} of {last.hour + 1} hourly reports present; a gap means the total is a minimum)",
           f"Rain, last 24 hourly reports: {sum(r['rain'] for r in hourly[-24:]):.2f} in",
           f"Rain, all {len(hourly)} hourly reports since {hourly[0]['t']:%a %b %d %I:%M %p}: "
           f"{sum(r['rain'] for r in hourly):.2f} in",
           f"Peak gust since midnight: {peak_gust([r for r in rows if r['t'].date() == last.date()])}",
           "", "time | temp F | gust mph | rain in past hour (in)"]
    for r in hourly:
        temp = "?" if r["temp"] is None else f"{r['temp'] * 9 / 5 + 32:.0f}"
        out.append(f"{r['t']:%a %b %d %I:%M %p} | {temp} | {r['gust'] or '-'} | {r['rain']:.2f}")
    out += ["", "Latest raw report: " + rows[-1]["raw"]]
    write("obs_phl.txt", "\n".join(out), url, last.isoformat(),
          "Rain summed from hourly METAR P groups; trace amounts count as zero")


def river_levels():
    """NOAA National Water Prediction Service gauges on the Schuylkill and Delaware near Philadelphia."""
    base = "https://api.water.noaa.gov/nwps/v1/gauges"
    url = (f"{base}?bbox.xmin=-75.75&bbox.ymin=39.75&bbox.xmax=-74.65&bbox.ymax=40.40&srid=EPSG_4326")
    gauges = json.loads(get(url, "application/json")).get("gauges", [])
    keep = [g for g in gauges if re.search(r"schuylkill|delaware r", g.get("name", ""), re.I)]
    if not keep:
        raise RuntimeError(f"no Schuylkill or Delaware gauges among {len(gauges)} returned")

    def reading(s):
        if not s or s.get("primary") in (None, -999) or str(s.get("validTime", "")).startswith("0001"):
            return "none"
        return (f"{s['primary']} {s.get('primaryUnit', '')} at {_eastern(s['validTime']):%a %b %d %I:%M %p} ET, "
                f"category {s.get('floodCategory')}")

    out, newest = [f"Gauges listed: {len(keep)}. Forecast = the crest or value NWPS shows as forecast status.", ""], ""
    for g in sorted(keep, key=lambda g: g["name"]):
        st = g.get("status") or {}
        out.append(f"{g['name']} ({g['lid']}) https://water.noaa.gov/gauges/{g['lid'].lower()}")
        out.append(f"  observed: {reading(st.get('observed'))}")
        out.append(f"  forecast: {reading(st.get('forecast'))}")
        try:
            cats = (json.loads(get(f"{base}/{g['lid']}", "application/json", tries=2)).get("flood") or {}).get("categories") or {}
            lv = [f"{k} {v['stage']} ft" for k, v in cats.items() if v and v.get("stage") not in (None, -9999, -999)]
            out.append("  flood stages: " + (", ".join(lv) or "none defined"))
        except Exception as e:  # noqa: BLE001
            out.append(f"  flood stages: unavailable ({str(e)[:80]})")
        newest = max(newest, str((st.get("observed") or {}).get("validTime", "")))
    write("river_levels.txt", "\n".join(out), url, newest or None)


# ---------------- CPC outlooks ----------------
def cpc_pmd():
    url = "https://tgftp.nws.noaa.gov/data/raw/fx/fxus06.kwbc.pmd.mrd.txt"
    t = get(url)
    m = re.search(r"\d{3,4} [AP]M E[SD]T \w{3} \w+ \d{1,2} \d{4}", t)
    write("cpc_6-10_8-14_discussion.txt", t, url, m.group(0) if m else None)


def cpc_wk34():
    url = "https://www.cpc.ncep.noaa.gov/products/predictions/WK34/"
    t = html_text(get(url))
    m = re.search(r"Updated:\s*([^\n]+)", t)
    write("cpc_week3-4_discussion.txt", t, url, m.group(1).strip() if m else None)


def cpc_enso():
    url = "https://www.cpc.ncep.noaa.gov/products/analysis_monitoring/enso_advisory/ensodisc.shtml"
    t = html_text(get(url))
    m = re.search(r"issued by\s*[^\n]*\n?\s*([^\n]*\d{4})", t, re.I)
    write("cpc_enso_discussion.txt", t, url, m.group(1).strip() if m else None)


# ---------------- Indices ----------------
DAILY = {
    "nao": "https://ftp.cpc.ncep.noaa.gov/cwlinks/norm.daily.nao.cdas.z500.19500101_current.csv",
    "ao": "https://ftp.cpc.ncep.noaa.gov/cwlinks/norm.daily.ao.cdas.z1000.19500101_current.csv",
    "pna": "https://ftp.cpc.ncep.noaa.gov/cwlinks/norm.daily.pna.cdas.z500.19500101_current.csv",
    "aao": "https://ftp.cpc.ncep.noaa.gov/cwlinks/norm.daily.aao.cdas.z700.19790101_current.csv",
}


def daily_index(key, url):
    def _f():
        body = tail_csv(get(url))
        last = body.splitlines()[-1]
        write(f"index_{key}_daily.csv", body, url, f"last row {last}",
              "CPC observed daily values (CDAS), last 60 days")
    return _f


def mjo_romi():
    """NOAA PSL real-time OMI (ROMI). The BoM RMM file returns HTTP 403 to
    GitHub runner IPs, so this replaced it as the mirror's MJO source. Columns in the PSL file:
    year month day hour PC1 PC2 amplitude. Per Kiladis et al. (2014), plotting
    x = PC2 and y = -PC1 puts OMI in the same phase space as RMM, so the RMM-style
    phase (1-8) is computed from that pair. ROMI lags real time by roughly
    1-2 weeks; check the last row's date before calling it 'current'."""
    import math
    url = "https://psl.noaa.gov/mjo/mjoindex/romi.cpcolr.1x.txt"
    rows = []
    for line in get(url).splitlines():
        p = line.split()
        if len(p) == 7 and re.match(r"^\d{4}$", p[0]):
            y, m, d = int(p[0]), int(p[1]), int(p[2])
            pc1, pc2, amp = float(p[4]), float(p[5]), float(p[6])
            ang = math.degrees(math.atan2(-pc1, pc2))
            phase = min(8, int((ang + 180) // 45) + 1)
            rows.append(f"{y:04d}-{m:02d}-{d:02d} {pc1:8.4f} {pc2:8.4f} {amp:6.3f} {phase}")
    if not rows:
        raise RuntimeError("no data rows parsed")
    last = rows[-1].split()[0]
    lag = (NOW.date() - dt.date.fromisoformat(last)).days
    body = "date PC1 PC2 amplitude rmm_style_phase\n" + "\n".join(rows[-45:])
    write("index_mjo_romi_daily.txt", body, url, f"last row {last} ({lag} days before fetch)",
          "NOAA PSL real-time OMI (ROMI), last 45 days; amplitude >= 1 = active MJO; "
          "phase computed RMM-style from (PC2, -PC1)")


def text_tail(name, url, n, note):
    def _f():
        lines = get(url).splitlines()
        write(name, "\n".join(lines[:3] + ["..."] + lines[-n:]), url, None, note)
    return _f


JOBS = [
    ("nws_forecast_philadelphia.txt", "https://api.weather.gov/points", nws_forecast),
    ("nws_afd_phi_latest.txt", "https://api.weather.gov/products/types/AFD/locations/PHI", nws_afd),
    ("nws_alerts_philadelphia.txt", "https://api.weather.gov/alerts/active", nws_alerts),
    ("obs_phl.txt", "https://api.weather.gov/stations/KPHL/observations", obs_phl),
    ("river_levels.txt", "https://api.water.noaa.gov/nwps/v1/gauges", river_levels),
    ("cpc_6-10_8-14_discussion.txt", "tgftp FXUS06 KWBC", cpc_pmd),
    ("cpc_week3-4_discussion.txt", "CPC WK34", cpc_wk34),
    ("cpc_enso_discussion.txt", "CPC ENSO discussion", cpc_enso),
    ("index_mjo_romi_daily.txt", "https://psl.noaa.gov/mjo/mjoindex/romi.cpcolr.1x.txt", mjo_romi),
    ("index_oni.txt", "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt",
     text_tail("index_oni.txt", "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt", 24,
               "CPC Oceanic Nino Index (3-month running), last 24 rows")),
    ("index_nino_weekly.txt", "https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for",
     text_tail("index_nino_weekly.txt", "https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for", 12,
               "CPC weekly Nino region SST and anomalies (1991-2020 base), last 12 weeks")),
    ("index_pdo_monthly.txt", "https://www.ncei.noaa.gov/pub/data/cmb/ersst/v5/index/ersst.v5.pdo.dat",
     text_tail("index_pdo_monthly.txt", "https://www.ncei.noaa.gov/pub/data/cmb/ersst/v5/index/ersst.v5.pdo.dat", 4,
               "NOAA NCEI ERSSTv5 PDO, one row per year (Jan-Dec), last 4 years")),
    ("index_qbo_u30.txt", "https://www.cpc.ncep.noaa.gov/data/indices/qbo.u30.index",
     text_tail("index_qbo_u30.txt", "https://www.cpc.ncep.noaa.gov/data/indices/qbo.u30.index", 6,
               "CPC QBO 30 hPa zonal wind index (m/s), recent years")),
    ("index_qbo_u50.txt", "https://www.cpc.ncep.noaa.gov/data/indices/qbo.u50.index",
     text_tail("index_qbo_u50.txt", "https://www.cpc.ncep.noaa.gov/data/indices/qbo.u50.index", 6,
               "CPC QBO 50 hPa zonal wind index (m/s), recent years")),
] + [(f"index_{k}_daily.csv", u, daily_index(k, u)) for k, u in DAILY.items()]


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, url, fn in JOBS:
        job(name, url, fn)
    ok = sum(1 for v in manifest["sources"].values() if v["ok"])
    manifest["summary"] = f"{ok} of {len(manifest['sources'])} sources ok"
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)
    print(manifest["summary"])


if __name__ == "__main__":
    main()
