"""How much of a GFS/GEFS precipitation step fell as snow. Shared by the charts and the blend log.

These models give a snow flag (CSNOW) for the END of each 6-hour step, while the precipitation
covers all of it. Taking the flag at face value turns rain that fell ahead of a cold front into
inches of snow. (Model Lab maps use their own stricter version, which also checks the air aloft.)
"""
import numpy as np

COLD_ENOUGH = 275.15          # 2 C at 2 m, in kelvin


def snow_part(precip, flag, t2, prev_flag=None, prev_t2=None):
    """Snow liquid in a step, for single values or grids (temperatures in kelvin).

    Flag the same at both ends: all snow or none. Flag changed within the step: only the share
    of the step with a 2 m temperature of 2 C or colder, interpolated between the ends."""
    now = np.asarray(flag) >= 0.5
    whole = np.where(now, precip, 0.0)
    if prev_flag is None or prev_t2 is None or t2 is None:
        return whole
    mid = (np.arange(6) + 0.5) / 6
    share = np.mean([(1 - f) * np.asarray(prev_t2) + f * np.asarray(t2) <= COLD_ENOUGH for f in mid], axis=0)
    return np.where(now != (np.asarray(prev_flag) >= 0.5), precip * share, whole)
