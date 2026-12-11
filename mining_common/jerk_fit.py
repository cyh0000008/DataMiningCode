"""Centered robust local quadratic derivative on original sample timestamps."""

import numpy as np


def robust_quadratic_jerk(times, acceleration, window_s=0.40):
    times = np.asarray(times, dtype=float)
    acceleration = np.asarray(acceleration, dtype=float)
    jerk = np.full(times.shape, np.nan)
    if times.size < 4:
        return jerk
    half = window_s / 2
    steps = np.diff(times)
    positive = steps[np.isfinite(steps) & (steps > 0)]
    if not positive.size:
        return jerk
    valid = np.isfinite(times) & np.isfinite(acceleration)
    cuts = np.flatnonzero(~(valid[:-1] & valid[1:]) | (steps <= 0)
                         | (steps > min(half, 3 * np.median(positive)) + 1e-9)) + 1
    for span in np.split(np.arange(len(times)), cuts):
        if span.size < 4 or not valid[span].all():
            continue
        t = times[span] - times[span[0]]
        a = acceleration[span]
        left = np.searchsorted(t, t - half - 1e-9)
        right = np.searchsorted(t, t + half + 1e-9, side="right")
        for index, (lo, hi) in enumerate(zip(left, right)):
            if hi - lo < 4 or t[hi - 1] - t[lo] < half - 1e-9:
                continue
            x = (t[lo:hi] - t[index]) / half
            design = np.column_stack((np.ones_like(x), x, x**2))
            y = a[lo:hi] - a[index]
            center_weights = np.exp(-0.5 * (x / 0.65) ** 2)
            weights = center_weights
            for _ in range(4):
                scale = np.sqrt(weights)
                coefficients, _, rank, _ = np.linalg.lstsq(
                    design * scale[:, None], y * scale, rcond=None,
                )
                residual = y - design @ coefficients
                sigma = max(0.01, 1.4826 * np.median(abs(residual - np.median(residual))))
                weights = center_weights * np.minimum(
                    1.0, 1.345 * sigma / np.maximum(abs(residual), 1e-12),
                )
            if rank == 3:
                jerk[span[index]] = coefficients[1] / half
    return jerk
