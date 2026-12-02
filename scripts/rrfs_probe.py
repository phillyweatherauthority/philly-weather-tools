#!/usr/bin/env python3
"""One-off: find where operational RRFS GRIB2 lives on AWS and what fields it has."""
import re, sys, requests, datetime as dt
B = "https://noaa-rrfs-ops-pds.s3.amazonaws.com"
def ls(prefix, delim="/"):
    r = requests.get(B, params={"list-type": "2", "prefix": prefix, "delimiter": delim, "max-keys": "1000"}, timeout=30)
    return re.findall(r"<Prefix>([^<]+)</Prefix>", r.text), re.findall(r"<Key>([^<]+)</Key><LastModified>([^<]+)</LastModified><ETag>[^<]*</ETag><Size>(\d+)</Size>", r.text)
top, _ = ls("")
print("TOP:", top)
for t in top:
    sub, keys = ls(t)
    print(t, "->", sub[-6:], keys[:3])
    for s2 in sub[-2:]:
        a, b = ls(s2)
        print("   ", s2, "->", a[-8:], [k[0] for k in b[:5]])
        for s3 in a[-1:]:
            c, d = ls(s3)
            print("      ", s3, "->", c[-8:], [k[0] for k in d[:8]], len(d))
today = dt.datetime.utcnow().strftime("%Y%m%d")
cands = []
for t in top:
    sub, _ = ls(t)
    for s in sub:
        if today in s or (dt.datetime.utcnow()-dt.timedelta(days=1)).strftime("%Y%m%d") in s:
            cands.append(s)
print("RECENT DATE DIRS:", cands)
for c in cands[:3]:
    hrs, keys = ls(c)
    print(c, hrs)
    if hrs:
        sub2, k2 = ls(hrs[0])
        print(" subdirs", sub2[:10])
        _, k3 = ls(hrs[0], delim="")
        names = [k for k, _, _ in k3]
        print(" n files", len(names))
        for n in names[:400]:
            if "f006" in n or "f006" in n.replace("_", ""):
                print("  ", n)
        g = [n for n in names if n.endswith(".grib2") and ("f006" in n) and "conus" in n.lower()]
        for n in g[:4]:
            idx = requests.get(f"{B}/{n}.idx", timeout=30)
            print("IDX", n, idx.status_code)
            if idx.ok:
                lines = idx.text.splitlines()
                print("  records", len(lines))
                for l in lines:
                    if re.search(r":(REFC|CRAIN|CSNOW|CFRZR|CICEP|APCP|ASNOW|WEASD|SNOD|GUST|PRATE|TMP:2 m|UGRD:10 m|VGRD:10 m|DPT:2 m|TMP:850|PTYPE|FROZR|CPOFP|TCDC:entire):", l + ":"):
                        print("   ", l)
