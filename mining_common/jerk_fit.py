"""Centered robust local quadratic derivative on original sample timestamps."""

import numpy as np


def _fit_windows(t, a, centers, starts, sample_count, half):
    samples = starts[centers, None] + np.arange(sample_count)
    x = (t[samples] - t[centers, None]) / half
    y = a[samples] - a[centers, None]
    design = np.stack((np.ones_like(x), x, x**2), axis=-1)
    center_weights = np.exp(-0.5 * (x / 0.65) ** 2)
    weights = center_weights
    # Solve each weighted fit with QR to preserve accuracy for irregular sample times.
    for iteration in range(4):
        scale = np.sqrt(weights)
        weighted_y = (y * scale)[..., None]
        q, r = np.linalg.qr(design * scale[..., None])
        diagonal = np.abs(np.diagonal(r, axis1=-2, axis2=-1))
        regular = diagonal.min(axis=1) > 1e-8 * diagonal.max(axis=1)
        coefficients = np.zeros((centers.size, 3, 1))
        ranks = np.full(centers.size, 3)
        coefficients[regular] = np.linalg.solve(
            r[regular], q[regular].swapaxes(-1, -2) @ weighted_y[regular],
        )
        for index in np.flatnonzero(~regular):
            fit, _, ranks[index], _ = np.linalg.lstsq(
                design[index] * scale[index, :, None], weighted_y[index], rcond=None,
            )
            coefficients[index] = fit
        if iteration < 3:
            residual = y - (design @ coefficients)[..., 0]
            median = np.median(residual, axis=1, keepdims=True)
            sigma = np.maximum(0.01, 1.4826 * np.median(
                abs(residual - median), axis=1, keepdims=True,
            ))
            weights = center_weights * np.minimum(
                1.0, 1.345 * sigma / np.maximum(abs(residual), 1e-12),
            )
    return np.where(ranks == 3, coefficients[:, 1, 0] / half, np.nan)


def robust_quadratic_jerk(times, acceleration, window_s=0.40):
    times = np.asarray(times, dtype=float)
    acceleration = np.asarray(acceleration, dtype=float)
    jerk = np.full(times.shape, np.nan)
    if times.size < 4 or window_s <= 0:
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
        counts = right - left
        eligible = (counts >= 4) & (t[right - 1] - t[left] >= half - 1e-9)
        for sample_count in np.unique(counts[eligible]):
            centers = np.flatnonzero(eligible & (counts == sample_count))
            batch_size = max(1, min(512, 32768 // sample_count))
            for start in range(0, centers.size, batch_size):
                batch = centers[start:start + batch_size]
                jerk[span[batch]] = _fit_windows(t, a, batch, left, sample_count, half)
    return jerk
