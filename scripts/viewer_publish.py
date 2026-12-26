#!/usr/bin/env python3
"""Publishing helpers for the Model Lab data branch (viewer-data).

  viewer_publish.py geo <dir>     write basemap GeoJSON (Natural Earth via cartopy) to <dir>/geo
                                  if it is not there yet
  viewer_publish.py merge <dir>   copy out/viewer/<model>/<run> into <dir>, keep the two newest
                                  runs per model, rebuild <dir>/index.json
"""
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

BBOX = (-150.0, 10.0, -45.0, 65.0)
LABELS = {"gfs": "GFS", "gefs": "GEFS mean", "ifs": "ECMWF", "aifs": "ECMWF AIFS", "aifsens": "AIFS mean", "ecens": "ECMWF mean", "geps": "Canadian mean", "aigfs": "AIGFS", "woofnam": "WOOF-NAM", "rrfs": "RRFS", "blend": "PWA Blend"}
ORDER = ["blend", "ifs", "ecens", "gfs", "gefs", "aifs", "aifsens", "aigfs", "geps", "rrfs", "woofnam"]
KEEP = 2


def geo(d):
    out = Path(d) / "geo"
    if (out / "states.json").exists():
        print("geo present")
        return
    out.mkdir(parents=True, exist_ok=True)
    import cartopy.io.shapereader as shp
    from shapely.geometry import box, mapping
    clip = box(*BBOX)

    def dump(name, res, cat, fn, tol, lines=True):
        feats = []
        for rec in shp.Reader(shp.natural_earth(resolution=res, category=cat, name=name)).records():
            g = rec.geometry
            if g is None or not g.intersects(clip):
                continue
            g = g.intersection(clip).simplify(tol, preserve_topology=False)
            if g.is_empty:
                continue
            gj = mapping(g)

            def rnd(c):
                if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
                    return [round(c[0], 3), round(c[1], 3)]
                return [rnd(x) for x in c]
            gj = {"type": gj["type"], "coordinates": rnd(gj["coordinates"])}
            feats.append({"type": "Feature", "properties": {}, "geometry": gj})
        (out / fn).write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")))
        print(fn, len(feats), (out / fn).stat().st_size // 1024, "KB")

    dump("land", "50m", "physical", "land.json", 0.02, lines=False)
    dump("lakes", "50m", "physical", "lakes.json", 0.02, lines=False)
    dump("coastline", "50m", "physical", "coast.json", 0.01)
    dump("admin_0_boundary_lines_land", "50m", "cultural", "countries.json", 0.01)
    dump("admin_1_states_provinces_lines", "50m", "cultural", "states.json", 0.01)


def merge(d):
    d = Path(d)
    src = Path("out/viewer")
    for mdir in src.iterdir() if src.exists() else []:
        for rdir in mdir.iterdir():
            dst = d / mdir.name / rdir.name
            if dst.exists():
                shutil.rmtree(dst)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(rdir, dst)
            print("added", dst)
    models = {}
    for m in ORDER:
        mdir = d / m
        if not mdir.exists():
            continue
        runs = sorted([r.name for r in mdir.iterdir() if (r / "meta.json").exists()], reverse=True)
        for old in runs[KEEP:]:
            shutil.rmtree(mdir / old)
            print("pruned", mdir / old)
        runs = runs[:KEEP]
        if runs:
            meta = json.loads((mdir / runs[0] / "meta.json").read_text())
            models[m] = {"label": LABELS.get(m, m), "runs": runs, "hours": meta["hours"],
                         "grid": meta["grid"], "credit": meta.get("credit", "")}
    (d / "index.json").write_text(json.dumps({
        "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "models": models}, indent=1))
    print("index:", {m: v["runs"] for m, v in models.items()})


if __name__ == "__main__":
    {"geo": geo, "merge": merge}[sys.argv[1]](sys.argv[2])
