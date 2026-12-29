"""Shared pieces of the Philly Run, the site's own 3 km WRF model."""
import re
import time

import numpy as np
import requests

HOURS = 48
# (name, latitude, longitude, IEM climate-report station)
AIRPORTS = [("Philadelphia", 39.87, -75.24, "KPHL"), ("Trenton", 40.28, -74.81, "KTTN"), ("Wilmington", 39.68, -75.60, "KILG"),
            ("Allentown", 40.65, -75.44, "KABE"), ("Reading", 40.37, -75.96, "KRDG"), ("Atlantic City", 39.46, -74.58, "KACY"),
            ("Harrisburg", 40.19, -76.76, "KMDT"), ("Baltimore", 39.17, -76.68, "KBWI"), ("Newark", 40.68, -74.17, "KEWR"),
            ("New York City", 40.78, -73.97, "KNYC"), ("Scranton", 41.34, -75.73, "KAVP")]
NEAR = ("Philadelphia", "Trenton", "Wilmington", "Allentown", "Reading", "Atlantic City")   # snow here starts a run
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{0:%Y%m%d}/{0:%H}/atmos/gfs.t{0:%H}z.pgrb2.0p25.f{1:03d}"
HRRR = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.{0:%Y%m%d}/conus/hrrr.t{0:%H}z.wrfsfcf{1:02d}.grib2"


def get(url, headers=None, tries=5):
    for k in range(tries):
        try:
            r = requests.get(url, headers=headers, timeout=90)
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            err = e
            if k < tries - 1:
                time.sleep(3 * (k + 1))
    raise err


def field(url, pattern):
    """(lat, lon, values) of the first grib message whose index line matches."""
    import eccodes as ec
    idx = get(url + ".idx").text.splitlines()
    i = next(i for i, ln in enumerate(idx) if re.search(pattern, ln))
    a = int(idx[i].split(":")[1])
    b = int(idx[i + 1].split(":")[1]) - 1 if i + 1 < len(idx) else ""
    h = ec.codes_new_from_message(get(url, {"Range": f"bytes={a}-{b}"}).content)
    try:
        lat, lon, v = ec.codes_get_array(h, "latitudes"), ec.codes_get_array(h, "longitudes"), ec.codes_get_values(h)
    finally:
        ec.codes_release(h)
    return lat, (lon + 180) % 360 - 180, v


def spot(lat, lon):
    """{airport: index of the closest grid point}"""
    return {n: int(np.argmin((lat - a) ** 2 + ((lon - b) * .77) ** 2)) for n, a, b, _ in AIRPORTS}


def gfs_snow(init, hours=HOURS):
    """GFS snow in inches at 10:1 at each airport: every rise in the water held in the snowpack, 3 hours at a time."""
    at, prev, tot = None, None, None
    for f in range(0, hours + 1, 3):
        lat, lon, v = field(GFS.format(init, f), r":WEASD:surface:")
        at = at or spot(lat, lon)
        now = np.array([v[k] for k in at.values()])
        tot = np.zeros(len(now)) if prev is None else tot + np.clip(now - prev, 0, None)
        prev = now
    return dict(zip(at, (float(x) for x in tot / 2.54)))


def hrrr_snow(init, hours=HOURS):
    lat, lon, v = field(HRRR.format(init, hours), rf":WEASD:surface:0-{hours} hour acc|:WEASD:surface:0-{hours // 24} day acc")
    return {n: float(v[k]) / 2.54 for n, k in spot(lat, lon).items()}
