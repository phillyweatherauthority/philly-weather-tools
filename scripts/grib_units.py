"""Rain and snow water in mm, going by the units written in the file itself.

ECMWF writes some of its models in metres and others in kg/m2 (the same as mm). Guessing from how big the
numbers are goes wrong when a forecast has almost no rain or snow: on Dec 31, 2026 the Weenie Model
turned 0.5 inches of snow into 549.
"""


def water_mm(h, v):
    """The message's values, changed to mm when it holds rain or snowfall water in metres."""
    import eccodes
    if eccodes.codes_get(h, "shortName") not in ("tp", "sf"):
        return v
    u = str(eccodes.codes_get(h, "units")).strip()
    if u in ("kg m**-2", "mm"):
        return v
    if u in ("m", "m of water equivalent"):
        return v * 1000.0
    raise ValueError(f"unexpected units for rain or snow: {u!r}")
