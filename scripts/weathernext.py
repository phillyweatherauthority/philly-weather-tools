#!/usr/bin/env python3
"""Google WeatherNext 3 at Philadelphia, as one private input to the PWA Blend.

Reads the 0.1 degree statistics table in BigQuery (hourly out to 15 days, mean and
percentiles of the 64-member ensemble) at the grid cell nearest Philadelphia and returns
day rows in the same shape blend_log.py writes.

THIS REPOSITORY, ITS BRANCHES AND ITS ACTIONS LOGS ARE PUBLIC, and WeatherNext's
real-time terms allow only a product its data cannot be recovered from. So nothing here
may be written to disk, committed or printed: rows live in memory for one run. Past runs
are read back from Google's archive each time for scoring, instead of being logged.
Terms: https://storage.googleapis.com/weathernext-public/terms-of-use.pdf

Setup (repository settings, Secrets and variables, Actions):
  secret GCP_SA_KEY      login file for a Google account approved for WeatherNext: a saved
                         user login (gcloud auth application-default login) or a service
                         account key
  variable GCP_PROJECT   the Google Cloud project id, only needed if the login file has none
The project must be subscribed to the WeatherNext 3 listing in BigQuery; the table is
found by name. With no secret, rows() returns nothing and the blend runs without it.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
MODEL = "wn3"
TABLE = "weathernext_3_0_0_0p1deg"
API = "https://bigquery.googleapis.com/bigquery/v2/projects/"
MAXLEAD = 7
HOURS = 198                       # through the end of the last blended day
READY = timedelta(hours=8, minutes=15)   # BigQuery has a 00Z/12Z run about 8 h 10 min after init
HISTORY_RUNS = 12                 # 00Z runs every other day: about 3.5 weeks of scoring
GB_PER_RUN = 14.0                 # two builds a day stays inside the free 1 TB a month
SNOW_MAX_F = 33.0                 # hourly precipitation counts as snow at or below this

CREDIT = ("Includes Google WeatherNext 3 (via BigQuery): © 2024-6 Google LLC, whose machine learning models were used to "
          "create the experimental data made available under\nthe following licence terms "
          "https://storage.googleapis.com/weathernext-public/terms-of-use.pdf. This data is intended for experimental "
          "modelling only and is not intended,\nvalidated, or approved for real world use.")


class Client:
    """Minimal BigQuery REST client."""

    def __init__(self, key, project=None):
        import google.auth
        from google.auth.transport.requests import AuthorizedSession
        info = json.loads(key)
        creds, found = google.auth.load_credentials_from_dict(
            info, scopes=["https://www.googleapis.com/auth/cloud-platform"])
        self.project = project or found or info.get("quota_project_id")
        if not self.project:
            raise RuntimeError("no project id in the login file; set the GCP_PROJECT variable")
        self.http = AuthorizedSession(creds)
        self.table, self.location = self._find_table()

    def _get(self, path, **params):
        r = self.http.get(API + self.project + path, params=params, timeout=60)
        r.raise_for_status()
        return r.json()

    def _find_table(self):
        for d in self._get("/datasets", maxResults=1000).get("datasets", []):
            ds = d["datasetReference"]["datasetId"]
            for t in self._get(f"/datasets/{ds}/tables", maxResults=1000).get("tables", []):
                if t["tableReference"]["tableId"] == TABLE:
                    return f"`{self.project}.{ds}.{TABLE}`", d.get("location", "US")
        raise RuntimeError("the project is not subscribed to the WeatherNext 3 table")

    def query(self, sql):
        """(rows as lists of strings, gigabytes billed)"""
        r = self.http.post(API + self.project + "/queries", timeout=240, json={
            "query": sql, "useLegacySql": False, "location": self.location, "timeoutMs": 180000})
        r.raise_for_status()
        j = r.json()
        job = j["jobReference"]["jobId"]
        rows, tries = [], 0
        while True:
            if j.get("jobComplete"):
                rows += [[c["v"] for c in x["f"]] for x in j.get("rows", [])]
                if not j.get("pageToken"):
                    break
            else:
                tries += 1
                if tries > 3:
                    raise RuntimeError("query did not finish")
            params = {"location": self.location, "timeoutMs": 180000}
            if j.get("pageToken"):
                params["pageToken"] = j["pageToken"]
            r = self.http.get(API + f"{self.project}/queries/{job}", params=params, timeout=240)
            r.raise_for_status()
            j = r.json()
        stats = self._get(f"/jobs/{job}", location=self.location).get("statistics", {})
        return rows, float(stats.get("query", {}).get("totalBytesBilled", 0)) / 1e9


def build_sql(table, inits, lat, lon):
    # literal timestamps and point, so BigQuery reads only those runs and nearby cells
    ts = ", ".join(f"TIMESTAMP '{t:%Y-%m-%d %H:%M:%S}+00'" for t in inits)
    pt = f"ST_GEOGPOINT({lon}, {lat})"
    return (f"SELECT UNIX_SECONDS(t.init_time), ST_DISTANCE(t.geography, {pt}), f.hours, "
            f"f.temperature_2m_p50, f.total_precipitation_1hr_mean "
            f"FROM {table} AS t, UNNEST(t.forecast) AS f "
            f"WHERE t.init_time IN ({ts}) AND ST_DWITHIN(t.geography, {pt}, 12000) AND f.hours <= {HOURS}")


def day_rows(raw):
    """Raw hourly rows -> day rows. Same day definitions as blend_log.py: highs and lows on
    New York calendar days, precipitation and snow (10:1) from 06Z to 06Z."""
    runs = {}
    for init, dist, hour, t, p in raw:
        if t is None or p is None:
            continue
        runs.setdefault(int(init), {}).setdefault(float(dist), {})[int(hour)] = (
            (float(t) - 273.15) * 9 / 5 + 32, max(0.0, float(p)) * 1000 / 25.4)
    out = []
    for ts, cells in runs.items():
        init = datetime.fromtimestamp(ts, timezone.utc)
        hrs = cells[min(cells)]
        temps, wet = {}, {}
        for h, (f, inch) in hrs.items():
            vt = init + timedelta(hours=h)
            temps.setdefault(vt.astimezone(ET).date(), []).append(f)
            # the hour ending at vt belongs to the 06Z-06Z day it falls in
            wet.setdefault((vt - timedelta(hours=7)).date(), []).append((inch, f))
        run_d = init.astimezone(ET).date()
        for d in sorted(temps):
            lead = (d - run_d).days
            if len(temps[d]) < 20 or not 0 <= lead <= MAXLEAD:
                continue
            w = wet.get(d, [])
            full = len(w) == 24
            out.append({"model": MODEL, "run": f"{init:%Y-%m-%dT%HZ}", "valid": d.isoformat(), "lead": lead,
                        "members": 64, "high": round(max(temps[d]), 1), "low": round(min(temps[d]), 1),
                        "precip": round(sum(i for i, _ in w), 2) if full else None,
                        "snow": round(10 * sum(i for i, f in w if f <= SNOW_MAX_F), 1) if full else None,
                        "logged": f"{init:%Y-%m-%dT%H:%MZ}"})
    return out


def latest_inits(now):
    """The two newest 00Z/12Z runs BigQuery should have."""
    t = (now - READY).replace(minute=0, second=0, microsecond=0)
    t = t.replace(hour=12 if t.hour >= 12 else 0)
    return [t, t - timedelta(hours=12)]


def rows(lat, lon, now=None, client=None):
    """(live rows from the newest run, past rows for scoring); both empty if unavailable.
    Raises nothing and prints no forecast values: the Actions log is public."""
    key = os.environ.get("GCP_SA_KEY", "").strip()
    if not key and client is None:
        print("WeatherNext: no login configured, blending without it", flush=True)
        return [], []
    now = now or datetime.now(timezone.utc)
    stage = "sign-in"
    try:
        bq = client or Client(key, os.environ.get("GCP_PROJECT", "").strip() or None)
        stage = "latest run"
        live, spent = [], 0.0
        for init in latest_inits(now):
            raw, gb = bq.query(build_sql(bq.table, [init], lat, lon))
            spent += gb
            live = day_rows(raw)
            if live:
                break
        if not live:
            print("WeatherNext: no recent run found", flush=True)
            return [], []
        stage = "past runs"
        n = HISTORY_RUNS if gb <= 0 else min(HISTORY_RUNS, int((GB_PER_RUN - spent) / gb))
        past = []
        if n >= 1:
            t0 = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
            raw, gb = bq.query(build_sql(bq.table, [t0 - timedelta(days=2 * k) for k in range(n)], lat, lon))
            spent += gb
            today = now.astimezone(ET).date().isoformat()
            past = [r for r in day_rows(raw) if r["valid"] < today]
        print(f"WeatherNext: run {live[0]['run']}, {len(live)} days; {len({r['run'] for r in past})} past runs "
              f"for scoring; {spent:.1f} GB read", flush=True)
        return live, past
    except Exception as e:  # noqa: BLE001
        code = getattr(getattr(e, "response", None), "status_code", "")
        why = str(e) if type(e) is RuntimeError else f"{type(e).__name__} {code}".strip()
        print(f"WeatherNext: {stage} failed ({why}), blending without it", flush=True)
        return [], []
