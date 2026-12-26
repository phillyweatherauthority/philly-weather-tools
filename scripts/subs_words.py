"""Plain wording for one week of the outlook, from the forecast percentiles."""
import numpy as np


def above(w):
    """Share of forecasts above normal, read off the percentiles."""
    q = [w["p10"], w["p25"], w["p50"], w["p75"], w["p90"]]
    return 1 - float(np.interp(0, np.maximum.accumulate(q), [0.1, 0.25, 0.5, 0.75, 0.9], left=0.05, right=0.95))


def words(t, p):
    m, w = t["p50"], above(t)
    share = max(w, 1 - w)
    n = max(1, int(round(abs(m))))
    say = f"around {n} F {'above' if m > 0 else 'below'} normal"
    warm = "warmer" if m > 0 else "colder"
    if share >= 0.8:
        a = f"{warm} than normal is likely, {say}"
    elif share >= 0.6 and abs(m) >= 1:
        a = f"leans {warm}, {say} (about {round(share * 10)} in 10 forecasts)"
    else:
        a = "near normal, with no real lean either way"
    r = above(p)
    b = "Leans wetter than normal" if r >= 0.6 and p["p50"] >= 0.2 else "Leans drier than normal" if r <= 0.3 and p["p50"] <= -0.2 else "No clear signal for rain or snow"
    return a[0].upper() + a[1:] + ". " + b + "."
