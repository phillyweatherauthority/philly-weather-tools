"""Who counts for how much in the PWA Blend. Shared by the Philadelphia blend (blend.py) and the
Model Lab's map blend (viewer_build.py), so both follow the same rules:

1. Skill      weight = 1 / recent error at Philadelphia, looked up for the forecast day being
              blended and for the kind of field (temperature, precipitation, snow, everything else).
2. Snow       equal weights until enough real snow days have been verified. A run of dry days says
              nothing about who forecasts snow best.
3. Hand-offs  WOOF-NAM counts fully for 48 hours and is gone by 84. The single GFS and ECMWF runs
              count fully through day 3, then give way to their own ensembles by day 7 (only where
              that ensemble is present to take over).
4. New models build up to full weight over their first two weeks of verified days.
5. Families   no center's models together carry more than FAMILY_CAP of the total, so related
              models cannot outvote independent ones.
"""
FAMILY = {"gfs": "noaa", "gefs": "noaa", "aigfs": "noaa",
          "ifs": "ecmwf", "ecens": "ecmwf", "aifs": "ecmwf", "aifsens": "ecmwf",
          "geps": "canada", "woofnam": "regional", "wn3": "google"}
FAMILY_CAP = 0.45
# single run: (its ensemble, hours at full weight, hours when fully handed off)
HANDOFF = {"gfs": ("gefs", 72, 168), "ifs": ("ecens", 72, 168)}
SHORT_RANGE = {"woofnam": (48, 84)}
RAMP = {"ecens", "geps"}          # joined Dec 2026
RAMP_DAYS = 14
RAMP_FLOOR = 0.35
MIN_SNOW_DAYS = 5                 # verified days with measurable snow before snow skill counts


def _fade(h, full, gone):
    return min(1.0, max(0.0, (gone - h) / (gone - full)))


def horizon(model, hours, present):
    """0..1 multiplier for how far out the forecast is."""
    if model in SHORT_RANGE:
        return _fade(hours, *SHORT_RANGE[model])
    if model in HANDOFF and HANDOFF[model][0] in present:
        return _fade(hours, *HANDOFF[model][1:])
    return 1.0


def ramp(model, days):
    if model not in RAMP:
        return 1.0
    return min(1.0, max(RAMP_FLOOR, days / RAMP_DAYS))


def cap_families(w):
    """Normalize {model: weight} to 1 with no family above the cap (or above an equal split when
    too few families are present for the cap to be possible)."""
    w = {m: x for m, x in w.items() if x > 0}
    if not w:
        return {}
    fams = {}
    for m, x in w.items():
        f = FAMILY.get(m, m)
        fams[f] = fams.get(f, 0.0) + x
    cap = max(FAMILY_CAP, 1.0 / len(fams))
    share, pinned = {}, set()
    while True:
        free = {f: x for f, x in fams.items() if f not in pinned}
        room = 1.0 - cap * len(pinned)
        tot = sum(free.values())
        share = {f: (cap if f in pinned else x / tot * room) for f, x in fams.items()}
        over = {f for f in free if share[f] > cap + 1e-9}
        if not over:
            break
        pinned |= over
        if len(pinned) == len(fams):
            share = {f: 1.0 / len(fams) for f in fams}
            break
    return {m: x / fams[FAMILY.get(m, m)] * share[FAMILY.get(m, m)] for m, x in w.items()}


def combine(skill, hours, days):
    """skill: {model: inverse error}; days: {model: verified days on record}. -> final weights."""
    return cap_families({m: s * horizon(m, hours, skill) * ramp(m, days.get(m, 0)) for m, s in skill.items()})
