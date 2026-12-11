"""Locate samples in sustained, same-direction comfort threshold violations."""

import numpy as np


def comfort_violation_mask(times, jerk, lower=None, upper=None):
    times = np.asarray(times, dtype=float)
    jerk = np.asarray(jerk, dtype=float)
    accepted = np.zeros(len(times), dtype=bool)
    steps = np.diff(times)
    positive = steps[steps > 0]
    if not positive.size:
        return accepted
    max_gap = min(0.15, 3 * np.median(positive))
    for limit, direction in ((lower, -1), (upper, 1)):
        if limit is None:
            continue
        indices = np.flatnonzero(np.isfinite(jerk) & (direction * jerk > direction * limit))
        gaps = np.diff(times[indices])
        cuts = np.flatnonzero((np.diff(indices) != 1) | (gaps > max_gap + 1e-9)) + 1
        for run in np.split(indices, cuts):
            if run.size and times[run[-1]] - times[run[0]] >= 0.10 - 1e-9:
                accepted[run] = True
    return accepted
