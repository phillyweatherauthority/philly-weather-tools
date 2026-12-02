#!/usr/bin/env python3
"""One-off: find where operational RRFS GRIB2 lives on AWS and what fields it has."""
import re, requests, datetime as dt
B = "https://noaa-rrfs-ops-pds.s3.amazonaws.com"
def ls(prefix, delim="/", start=None):
    p = {"list-type": "2", "prefix": prefix, "delimiter": delim, "max-keys": "1000"}
    if start: p["start-after"] = start
    r = requests.get(B, params=p, timeout=60)
    return re.findall(r"<Prefix>([^<]+)</Prefix>", r.text), [(m.group(1), "", m.group(2)) for m in re.finditer(r"<Key>([^<]+)</Key>.*?<Size>(\d+)</Size>", r.text, re.S)]
# distinct families of top-level prefixes
fams = {}
start = None
for _ in range(10):
    pre, _k = ls("", start=start)
    if not pre: break
    for p in pre:
        fams.setdefault(p.split(".")[0], []).append(p)
    start = pre[-1]
for f, v in fams.items():
    print("FAMILY", f, len(v), v[:2], v[-3:])
rr = [p for p in fams.get("rrfs", [])]
if rr:
    day = rr[-2]
    hrs, _ = ls(day)
    print("DAY", day, hrs)
    for h in hrs[-2:]:
        sub, keys = ls(h)
        print(" HR", h, "subdirs", sub[:20], "keys", len(keys))
        for s in sub[:20]:
            s2, k2 = ls(s)
            print("   ", s, "subdirs", s2[:10], "nkeys", len(k2), [k[0] for k in k2[:6]])
    # walk every key of the newest complete hour and print distinct name patterns
    hrs = [x for x in hrs if x != day]
    h = [x for x in hrs if x.endswith("/12/")][0] if any(x.endswith("/12/") for x in hrs) else hrs[-1]
    print("USING", h)
    print("RAW", requests.get(B, params={"list-type": "2", "prefix": h, "max-keys": "5"}, timeout=60).text[:1500])
    allk, st = [], None
    for _ in range(30):
        _p, k = ls(h, delim="", start=st)
        if not k: break
        allk += k; st = k[-1][0]
    print("TOTAL KEYS", len(allk))
    pats = {}
    for k, _, sz in allk:
        pat = re.sub(r"f\d{3}", "fXXX", k.split("/")[-1])
        pats.setdefault(pat, [0, 0, k]); pats[pat][0] += 1; pats[pat][1] = max(pats[pat][1], int(sz))
    for pat, (n, mx, ex) in sorted(pats.items()):
        print("  PAT", pat, n, f"{mx/1e6:.1f}MB", ex)
    cand = [k for k, _, _ in allk if k.endswith(".grib2") and "f006" in k]
    for c in cand:
        idx = requests.get(f"{B}/{c}.idx", timeout=60)
        if not idx.ok: continue
        lines = idx.text.splitlines()
        hits = [l for l in lines if re.search(r":(REFC|CRAIN|CSNOW|CFRZR|CICEP|APCP|ASNOW|WEASD|SNOD|GUST|PRATE|TMP:2 m above|UGRD:10 m|VGRD:10 m|DPT:2 m|TMP:850 mb|CPOFP|FROZR|TCDC:entire)", l)]
        print("IDX", c, len(lines), "records")
        for l in hits: print("    ", l)
