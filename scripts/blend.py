#!/usr/bin/env python3
"""The PWA Blend: one Philadelphia forecast from every model we track.

Reads the forecast/observation log written by blend_log.py, learns each model's recent
local bias and skill against the NWS daily climate report (exponentially decayed,
half-life 14 days), and blends the latest runs:
  value  = sum of w_m * (forecast_m - bias_m) / sum of w_m
  w_m    = 1 / shrunk MSE  (shrunk toward a prior until the sample grows, so with no
           track record every model gets equal weight and no correction), then the horizon,
           new-model and family rules in blend_weights.py
Temperature ranges come from model spread plus each model's recent error. The blend's
own forecast is appended to the log under model "blend", so it is verified against the
same observations as the models it is built from.

Google WeatherNext 3 (weathernext.py) joins in memory only. Its values, weight and share
must never reach an output, a log line or the data branch; it is left out of the
per-model dashes, and only blended where at least MIN_OTHERS other models are present.
For the same reason no model weights are published.

Outputs out/blend/blend.png, scorecard.png, summary.json.
Usage: blend.py <data-dir>
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from philly_plume import PHL, NORM_HI, NORM_LO, normal  # noqa: E402
from wind200_map import log  # noqa: E402
import blend_weights as BW  # noqa: E402
import weathernext as WN  # noqa: E402

ET = ZoneInfo("America/New_York")
DATA = Path(sys.argv[1] if len(sys.argv) > 1 else "bdata")
OUT = Path("out/blend")
MODELS = ("ecens", "ifs", "aifs", "gefs", "gfs", "aigfs", "geps", "rrfs", "woofnam")
LABEL = {"ecens": "ECMWF ens.", "geps": "Canadian ens.", "ifs": "ECMWF", "aifs": "AIFS", "gefs": "GEFS", "gfs": "GFS", "aigfs": "AIGFS", "woofnam": "WOOF-NAM", "rrfs": "RRFS", "wn3": "Google AI",
         "blend": "PWA Blend"}
MCOL = {"ecens": "#854d0e", "geps": "#db2777", "ifs": "#0891b2", "aifs": "#2563eb", "gefs": "#dc2626", "gfs": "#16a34a", "aigfs": "#ea580c", "woofnam": "#9333ea", "rrfs": "#475569", "wn3": "#f59e0b",
        "blend": "#111827"}
VARS = ("high", "low", "precip", "snow")
PRIOR_MSE = {"high": 9.0, "low": 9.0, "precip": 0.03, "snow": 0.5}
HALFLIFE = 14.0
SHRINK = 6.0
CREDIT = ("Philadelphia Weather Authority  |  Blend of ECMWF IFS, IFS ensemble and AIFS ensemble (CC BY 4.0), "
          "NOAA GFS, GEFS, AIGFS and RRFS,\nWOOF-NAM by Recast (CC BY 4.0), and the Canadian GEPS (data source: Environment and Climate Change "
          "Canada).\nVerified against NWS daily climate reports (via IEM). "
          "Not an official NOAA/NWS forecast.")


def main_run(run):
    """True for 00Z and 12Z runs. Every model is scored on those only: some have 06Z and 18Z runs
    too, and counting them would give those models more, and fresher, tries than the others."""
    return not run.endswith(("T06Z", "T18Z"))


def bucket(lead):
    return 1 if lead <= 1 else (2 if lead <= 3 else 3)


def load():
    fc, obs = [], {}
    p = DATA / "forecasts.jsonl"
    if p.exists():
        # a later row for the same model, run and day is a correction and replaces the earlier one
        rows = [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()]
        fc = list({(r["model"], r["run"], r["valid"]): r for r in rows}.values())
    p = DATA / "obs.jsonl"
    if p.exists():
        for ln in p.read_text().splitlines():
            if ln.strip():
                r = json.loads(ln)
                obs[r["date"]] = r
    return fc, obs


def skill_tables(fc, obs, today):
    """{(model, var, bucket): {bias, mse_shrunk, n_eff}} from matched history."""
    res, days, wet = {}, {}, {}
    for r in fc:
        o = obs.get(r["valid"])
        if not o or r["model"] == "blend_old" or not main_run(r["run"]):
            continue
        age = (today - datetime.strptime(r["valid"], "%Y-%m-%d").date()).days
        if age <= 0 or age > 60:
            continue
        wd = 0.5 ** (age / HALFLIFE)
        for v in VARS:
            if r.get(v) is None or o.get(v) is None:
                continue
            res.setdefault((r["model"], v, bucket(r["lead"])), []).append((wd, r[v] - o[v]))
            days.setdefault(r["model"], set()).add(r["valid"])
            if v == "snow" and o[v] >= 0.1:
                wet.setdefault((r["model"], bucket(r["lead"])), set()).add(r["valid"])
    tab = {}
    for key, pairs in res.items():
        w = np.array([p[0] for p in pairs])
        e = np.array([p[1] for p in pairs])
        n_eff = float(w.sum())
        var = key[1]
        if var == "snow" and len(wet.get((key[0], key[2]), ())) < BW.MIN_SNOW_DAYS:
            bias, mse = 0.0, PRIOR_MSE[var]          # too few snow days to judge or correct anyone
            n_eff = 0.0
        elif n_eff >= 4:
            bias = float((w * e).sum() / n_eff)
            mse = float((w * (e - bias) ** 2).sum() / n_eff)
        else:
            bias, mse = 0.0, PRIOR_MSE[var]
        tab[key] = {"bias": round(bias, 2), "n_eff": round(n_eff, 1),
                    "mse_shrunk": (n_eff * mse + SHRINK * PRIOR_MSE[var]) / (n_eff + SHRINK), "days": len(days[key[0]])}
    return tab


# Relative skill before a model has its own Philadelphia record, from published global
# verification (ECMWF IFS and AIFS ahead of GFS; ensemble means ahead of single runs;
# the 12 km regional model a little behind at these leads). 1.0 = GFS.
PRIOR_FACTOR = {"ecens": 0.75, "geps": 0.95, "ifs": 0.8, "aifs": 0.82, "gefs": 0.9, "gfs": 1.0, "aigfs": 1.0, "woofnam": 1.1, "rrfs": 1.0}
MIN_NEFF = 4.0
MIN_OTHERS = 3        # WeatherNext is blended only alongside at least this many other models
WN_MAX_SHARE = 0.30   # and never carries more than this share of the total weight


def get_skill(tab, model, var, lead):
    b = bucket(lead)
    t = tab.get((model, var, b))
    if t and t["n_eff"] >= MIN_NEFF:
        return t
    # no record yet: the verified models' average error, scaled by the model's prior skill
    # (snow: no scaling, so everyone counts the same until enough snow days are verified)
    pf = {} if var == "snow" else PRIOR_FACTOR
    ref = [(v["mse_shrunk"], pf.get(m, 1.0)) for (m, vv, bb), v in tab.items()
           if vv == var and bb == b and v["n_eff"] >= MIN_NEFF]
    base = float(np.mean([mse / f for mse, f in ref])) if ref else PRIOR_MSE[var]
    return {"bias": 0.0, "mse_shrunk": base * pf.get(model, 1.0), "n_eff": t["n_eff"] if t else 0.0}


def latest_runs(fc):
    """{model: {valid_date: row}} from each model's newest run (and newest log of it)."""
    out = {}
    for m in MODELS:
        rows = [r for r in fc if r["model"] == m]
        if not rows:
            continue
        run = max(r["run"] for r in rows)
        # 06Z and 18Z runs miss part of today or stop early: fill those days from the run before
        prev = (datetime.strptime(run, "%Y-%m-%dT%HZ") - timedelta(hours=6)).strftime("%Y-%m-%dT%HZ")
        out[m] = {r["valid"]: r for r in rows if r["run"] == prev and not main_run(run)}
        out[m].update({r["valid"]: r for r in rows if r["run"] == run})
    return out


def record_days(tab):
    """{model: verified days on record}"""
    out = {}
    for (m, _, _), t in tab.items():
        out[m] = max(out.get(m, 0), t.get("days", 0))
    return out


KINDS = {"temp": ("high", "low"), "precip": ("precip",), "snow": ("snow",), "other": ("high", "low", "precip")}


def map_weights(tab, models, hours, kind):
    """Normalized weights for one map field at one forecast hour (the Model Lab's gridded blend).
    For in-process use; not published."""
    lead = int(hours // 24)
    skill = {m: 0.0 for m in models}
    for v in KINDS[kind]:                             # average of each variable's relative skill
        inv = {m: 1.0 / get_skill(tab, m, v, lead)["mse_shrunk"] for m in models}
        tot = sum(inv.values())
        for m in models:
            skill[m] += inv[m] / tot
    return BW.combine(skill, hours, record_days(tab), kind)


def usable_weathernext(live, past, runs, tab):
    """WeatherNext's rows by date if it has a verified record here and agrees with the other
    models well enough to rule out a unit or decoding problem; otherwise {}."""
    rows = {r["valid"]: r for r in live}
    if not rows or not past:
        return {}
    if tab.get((WN.MODEL, "high", 1), {}).get("n_eff", 0) < MIN_NEFF:
        log("WeatherNext: not enough verified days yet, scoring only")
        return {}
    gaps = []
    for d, r in rows.items():
        if r["lead"] > 3:
            continue
        o = [x[d][v] for x in runs.values() if d in x for v in ("high",) if x[d].get(v) is not None]
        if o:
            gaps.append(abs(r["high"] - float(np.median(o))))
    if not gaps or float(np.median(gaps)) > 15:
        log("WeatherNext: failed the sanity check against the other models, left out")
        return {}
    return rows


def build_days(runs, tab, today):
    days = []
    rec = record_days(tab)
    for k in range(0, 7):
        d = today + timedelta(days=k)
        iso = d.isoformat()
        day = {"date": iso, "label": d.strftime("%a %b %-d")}
        for v in VARS:
            parts = []
            for m, rows in runs.items():
                r = rows.get(iso)
                if not r or r.get(v) is None:
                    continue
                sk = get_skill(tab, m, v, r["lead"])
                cv = r[v] - sk["bias"]
                if v in ("precip", "snow"):
                    cv = max(0.0, cv)
                parts.append({"m": m, "w": 1.0 / sk["mse_shrunk"], "v": cv, "mse": sk["mse_shrunk"], "row": r})
            # lead-day midpoint in hours; the rules for range, new models and families
            fin = BW.combine({p["m"]: p["w"] for p in parts}, 24 * k + 12, rec,
                             "temp" if v in ("high", "low") else v)
            for p in parts:
                p["w"] = fin.get(p["m"], 0.0)
            parts = [p for p in parts if p["w"] > 0]
            wn = [p for p in parts if p["m"] == WN.MODEL]
            if wn:
                others = [p for p in parts if p["m"] != WN.MODEL]
                if len(others) < MIN_OTHERS:
                    parts = others
                else:
                    cap = WN_MAX_SHARE / (1 - WN_MAX_SHARE) * sum(p["w"] for p in others)
                    wn[0]["w"] = min(wn[0]["w"], cap)
                    day["_wn"] = True
            if not parts:
                day[v] = None
                continue
            ws = np.array([p["w"] for p in parts])
            vs = np.array([p["v"] for p in parts])
            val = float((ws * vs).sum() / ws.sum())
            day[v] = round(val, 2 if v == "precip" else 1)
            day.setdefault("models", {}).setdefault(v, {p["m"]: round(p["v"], 1) for p in parts
                                                          if p["m"] != WN.MODEL})
            if v in ("high", "low"):
                spread = float(np.sqrt((ws * (vs - val) ** 2).sum() / ws.sum())) if len(parts) > 1 else 2.0
                err = float(np.sqrt((ws * np.array([p["mse"] for p in parts])).sum() / ws.sum()))
                sig = min(12.0, max(2.0, float(np.hypot(spread, err))))
                day[v + "_p10"] = round(val - 1.28 * sig, 0)
                day[v + "_p90"] = round(val + 1.28 * sig, 0)
            if v == "precip":
                ens = [(p, p["row"]) for p in parts if p["row"].get("pop001") is not None]
                if ens:
                    ww = np.array([p["w"] for p, _ in ens])
                    day["pop"] = int(round(100 * float((ww * np.array([r["pop001"] for _, r in ens])).sum() / ww.sum())))
            if v == "snow":
                ens = [(p, p["row"]) for p in parts if p["row"].get("snow_p90") is not None]
                if ens:
                    ww = np.array([p["w"] for p, _ in ens])
                    for q in ("snow_p10", "snow_p90"):
                        day[q] = round(max(0.0, float((ww * np.array([r[q] for _, r in ens])).sum() / ww.sum())), 1)
        day["norm_high"] = round(normal(d, NORM_HI), 0)
        day["norm_low"] = round(normal(d, NORM_LO), 0)
        days.append(day)
    # a day only one or two lagging runs still cover (usually the rest of today) is not a blend
    return [d for d in days if d.get("high") is not None and len(d["models"]["high"]) >= min(3, len(runs))]


def _mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def plot_blend(days, runs, track_days, path, corrected=(), credit=CREDIT):
    plt = _mpl()
    x = np.arange(len(days))
    labs = [d["label"].replace(" ", "\n", 1) for d in days]
    fig = plt.figure(figsize=(12, 11.2), dpi=100)
    a1 = fig.add_axes([0.07, 0.56, 0.86, 0.325])
    a2 = fig.add_axes([0.07, 0.315, 0.86, 0.185])
    a3 = fig.add_axes([0.07, 0.115, 0.86, 0.145])

    for key, col, lab in (("high", "#dc2626", "High"), ("low", "#2563eb", "Low")):
        v = [d[key] for d in days]
        a1.fill_between(x, [d[f"{key}_p10"] for d in days], [d[f"{key}_p90"] for d in days], color=col, alpha=0.14, lw=0)
        a1.plot(x, v, color=col, lw=2.6, marker="o", ms=5, label=f"{lab} (blend)")
        for n, d in enumerate(days):
            for m, mv in d.get("models", {}).get(key, {}).items():
                a1.plot(n, mv, marker="_", ms=11, mew=1.6, color=MCOL[m], alpha=0.75)
        a1.plot(x, [d[f"norm_{key}"] for d in days], color=col, lw=1, ls=":", alpha=0.8)
    for m in MODELS:
        if m in runs and (m, "temp") not in BW.LEAVE_OUT:
            a1.plot([], [], marker="_", ms=11, mew=1.6, ls="none", color=MCOL[m], label=LABEL[m])
    lo, hi = a1.get_ylim()
    a1.set_ylim(lo, hi + 0.24 * (hi - lo))              # room for the legend above the lines
    a1.legend(loc="upper left", fontsize=8.5, ncol=5, framealpha=0.85)
    a1.set_ylabel("F")
    a1.grid(alpha=0.3)
    a1.set_title("Highs and lows: blend, 10-90% range (shading), each model after bias correction (dashes), "
                 "normals (dotted)", fontsize=10.5, loc="left")

    pr = [d.get("precip") or 0 for d in days]
    a2.bar(x, pr, width=0.55, color="#16a34a", alpha=0.85)
    a2.set_ylabel("Liquid (in)")
    a2.set_ylim(0, max(0.4, max(pr) * 1.3))
    a2.grid(alpha=0.3, axis="y")
    a2r = a2.twinx()
    pop = [d.get("pop") for d in days]
    if any(p is not None for p in pop):
        a2r.plot(x, [p if p is not None else np.nan for p in pop], color="#111827", lw=1.8, marker="o", ms=4)
        a2r.set_ylim(0, 100)
        a2r.set_ylabel("Chance of 0.01 in+ (%)")
    a2.set_title("Precipitation: blended amount (bars) and chance of measurable precipitation (line)",
                 fontsize=10.5, loc="left")

    sn = [d.get("snow") or 0 for d in days]
    p90 = [d.get("snow_p90", 0) or 0 for d in days]
    if max(sn) >= 0.1 or max(p90) >= 0.5:
        a3.bar(x, sn, width=0.55, color="#2563eb", alpha=0.9)
        err_lo = [max(0, s - (d.get("snow_p10", s) or 0)) for s, d in zip(sn, days)]
        err_hi = [max(0, (d.get("snow_p90", s) or s) - s) for s, d in zip(sn, days)]
        a3.errorbar(x, sn, yerr=[err_lo, err_hi], fmt="none", ecolor="#111827", elinewidth=1.4, capsize=4)
        a3.set_ylim(0, max(1.0, max(p90) * 1.3))
        a3.set_title("Snow: blended amount (bars) with the 10-90% member range", fontsize=10.5, loc="left")
    else:
        a3.text(0.5, 0.5, f"No snow signal in any model over the next {len(days)} days", ha="center", va="center",
                fontsize=12, color="#555", transform=a3.transAxes)
        a3.set_yticks([])
        a3.set_title("Snow", fontsize=10.5, loc="left")
    a3.set_ylabel("Snow (in)")
    a3.grid(alpha=0.3, axis="y")
    for a in (a1, a2, a3):
        a.set_xticks(x)
        a.set_xticklabels(labs, fontsize=9)
        a.set_xlim(-0.5, len(days) - 0.5)

    cor = [LABEL[m] for m in MODELS if m in corrected]
    if len(cor) > 3 and all(m in corrected for m in MODELS if m in runs):
        cor = ["all models"]
    new_ = [LABEL[m] for m in MODELS if m in runs and m not in corrected]
    corr = (" and ".join(cor) + " bias-corrected from their verified record" if cor else "bias corrections warming up")
    if WN.MODEL in runs:
        corr += ". Google's WeatherNext 3 is in the mix but not drawn on its own"
        new_ = []
    if cor and new_:
        corr += "; " + " and ".join(new_) + " still building theirs"
    fig.text(0.5, 0.972, f"The PWA Blend: Philadelphia, next {len(days)} days", ha="center", fontsize=16, weight="bold")
    fig.text(0.5, 0.955, f"Every model we track, weighted by how it has verified at Philadelphia lately ({track_days} days on file).\n"
             f"{corr[0].upper() + corr[1:]}.", ha="center", va="top", fontsize=9.5, color="#333", linespacing=1.35)
    fig.text(0.07, 0.008, credit, fontsize=8 if credit == CREDIT else 7.2, color="#555", linespacing=1.4)
    fig.savefig(path)
    plt.close(fig)


def plot_scorecard(fc, obs, today, path, credit=CREDIT):
    plt = _mpl()
    matched = {}
    dates = set()
    for r in fc:
        o = obs.get(r["valid"])
        if not o or o.get("high") is None or r.get("high") is None or not main_run(r["run"]):
            continue
        age = (today - datetime.strptime(r["valid"], "%Y-%m-%d").date()).days
        if age <= 0 or age > 45:
            continue
        dates.add(r["valid"])
        for v in ("high", "low"):
            if r.get(v) is not None and o.get(v) is not None:
                matched.setdefault((r["model"], v, bucket(r["lead"])), []).append(abs(r[v] - o[v]))
    n = len(dates)
    fig = plt.figure(figsize=(10, 6.2), dpi=100)
    if n < 8:
        ax = fig.add_axes([0.05, 0.12, 0.9, 0.7])
        ax.axis("off")
        ax.text(0.5, 0.62, "The scorecard is collecting its track record", ha="center", fontsize=15, weight="bold")
        st = min((r.get("logged", "") for r in fc if r.get("model") != "blend"), default="")
        start = (datetime.strptime(st[:10], "%Y-%m-%d").strftime("%b %-d, %Y") if st else "today")
        ax.text(0.5, 0.42, f"Verification began {start}. {n} of the ~8 days needed are on file.\n"
                "Every forecast logged - each model's and the blend's own - is checked against the\n"
                "official NWS daily climate report for Philadelphia, and the results will appear here.",
                ha="center", fontsize=11, color="#333")
    else:
        blabs = {1: "Days 0-1", 2: "Days 2-3", 3: "Days 4-7"}
        models = [m for m in ("blend",) + MODELS + (WN.MODEL,) if any(k[0] == m for k in matched)]
        for p, v in enumerate(("high", "low")):
            ax = fig.add_axes([0.07 + p * 0.48, 0.17, 0.41, 0.63])
            for i, m in enumerate(models):
                xs, ys = [], []
                for b in (1, 2, 3):
                    e = matched.get((m, v, b))
                    if e:
                        bw = 0.8 / len(models)
                        xs.append(b + (i - (len(models) - 1) / 2) * bw)
                        ys.append(float(np.mean(e)))
                ax.bar(xs, ys, width=0.8 / len(models) * 0.92, color=MCOL.get(m, "#888"), label=LABEL.get(m, m))
            ax.set_xticks([1, 2, 3])
            ax.set_xticklabels([blabs[b] for b in (1, 2, 3)], fontsize=9)
            ax.set_title(f"{v.capitalize()} temperature", fontsize=11)
            ax.set_ylabel("Average miss (F)" if p == 0 else "")
            ax.grid(alpha=0.3, axis="y")
            if p == 0:
                ax.set_ylim(0, ax.get_ylim()[1] * 1.3)
                ax.legend(fontsize=7.8, ncol=3, loc="upper left")
        fig.text(0.5, 0.9, f"Verified against NWS daily climate reports, last {n} days", ha="center",
                 fontsize=10, color="#333")
    fig.text(0.5, 0.955, "PWA Blend scorecard: who has been right lately?", ha="center", fontsize=14, weight="bold")
    fig.text(0.05, 0.015, credit, fontsize=7.6 if credit == CREDIT else 6.0, color="#555", linespacing=1.4)
    fig.savefig(path)
    plt.close(fig)
    return n


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    fc, obs = load()
    today = datetime.now(ET).date()
    runs = latest_runs(fc)
    if not runs:
        raise SystemExit("no forecasts logged yet")
    live, past = WN.rows(*PHL)
    scored = fc + past                      # in memory only: never written back to the log
    tab = skill_tables(scored, obs, today)
    wn = usable_weathernext(live, past, runs, tab)
    if wn:
        runs[WN.MODEL] = wn
    days = build_days(runs, tab, today)
    if not days:
        raise SystemExit("no blendable days")
    in_blend = any([d.pop("_wn", False) for d in days])
    if not in_blend:
        runs.pop(WN.MODEL, None)
    track = plot_scorecard(scored, obs, today, OUT / "scorecard.png",
                           CREDIT + "\n" + WN.CREDIT if past else CREDIT)
    corrected = {m for m in runs if tab.get((m, "high", 1), {}).get("n_eff", 0) >= 4}
    credit = CREDIT + "\n" + WN.CREDIT if in_blend else CREDIT
    plot_blend(days, runs, track, OUT / "blend.png", corrected, credit)

    s = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "runs_used": {m: max(r["run"] for r in rows.values()) for m, rows in runs.items()},
        "track_record_days": track,
        "bias_correction": ("active for " + ", ".join(sorted(corrected)) + "; others uncorrected until they have ~4+ verified days")
                           if corrected else "warming up (equal weights until models have a verified record)",
        "weathernext": in_blend,
        "credit": " ".join(credit.split()),
        "days": [{k: v for k, v in d.items() if k != "models"} for d in days],
        "how": "Each model bias-corrected and weighted by recent verified skill at PHL for that forecast "
               "day (14-day half-life). Snow weights stay equal until enough snow days are verified. The Canadian ensemble is not used for "
               "temperature, where it runs far too cold here. WOOF-NAM and the RRFS fade out after "
               "day 2, single GFS and ECMWF runs give way to their ensembles after day 3, and no one center can dominate; "
               "ranges are 10-90%. The blend itself is logged and verified like any model.",
    }
    (OUT / "summary.json").write_text(json.dumps(s, indent=1))

    # log the blend's own forecast so it verifies against the same observations (main runs only,
    # like every model it is compared with)
    if "gfs" in runs and not main_run(max(r["run"] for r in runs["gfs"].values())):
        log(f"blend: {len(days)} days, 06Z/18Z update, not logged")
        return
    now = datetime.now(timezone.utc)
    runid = now.strftime("%Y-%m-%dT%H%MZ")
    seen = set()
    fpath = DATA / "forecasts.jsonl"
    for r in fc:
        seen.add((r["model"], r["run"], r["valid"]))
    with fpath.open("a") as f:
        for d in days:
            key = ("blend", runid, d["date"])
            if key in seen:
                continue
            f.write(json.dumps({"model": "blend", "run": runid, "valid": d["date"],
                                "lead": (datetime.strptime(d["date"], "%Y-%m-%d").date() - today).days,
                                "members": len(runs), "high": d["high"], "low": d["low"],
                                "precip": d.get("precip"), "snow": d.get("snow"),
                                "logged": now.strftime("%Y-%m-%dT%H:%MZ")}) + "\n")
    log(f"blend: {len(days)} days, track record {track}")


if __name__ == "__main__":
    main()
