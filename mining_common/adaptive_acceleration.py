"""Offline zero-phase longitudinal filtering with vertical-excitation weighting."""
import numpy as np

BASE_HZ = 7.0
MID_HZ = 6.0
STRONG_FILTER_START_HZ = 5.0
MIN_HZ = 4.0
MID_EXCITATION_MPS2 = 0.5
STRONG_FILTER_START_MPS2 = 0.8
SATURATION_MPS2 = 1.5
EXCITATION_HALF_WINDOW_S = 0.25
VERTICAL_REFERENCE_MPS2 = 9.81


def cutoff_frequency(deviation):
    deviation = np.clip(deviation, 0, SATURATION_MPS2)
    linear = np.interp(
        deviation,
        (0.0, MID_EXCITATION_MPS2, STRONG_FILTER_START_MPS2),
        (BASE_HZ, MID_HZ, STRONG_FILTER_START_HZ),
    )
    strong_excitation = np.maximum(deviation - STRONG_FILTER_START_MPS2, 0.0)
    fraction = strong_excitation / (SATURATION_MPS2 - STRONG_FILTER_START_MPS2)
    return linear - (STRONG_FILTER_START_HZ - MIN_HZ) * fraction**2


def _forward_backward(values, dt, frequency):
    factor = np.tan(np.pi * min(frequency * dt, 0.45))
    scale = 1 / (1 + np.sqrt(2) * factor + factor**2)
    b = factor**2 * scale
    a1 = 2 * (factor**2 - 1) * scale
    a2 = (1 - np.sqrt(2) * factor + factor**2) * scale

    def forward(source):
        result = np.empty_like(source)
        x1 = x2 = y1 = y2 = source[0]
        for index, x in enumerate(source):
            y = b * (x + 2 * x1 + x2) - a1 * y1 - a2 * y2
            result[index] = y
            x2, x1 = x1, x
            y2, y1 = y1, y
        return result

    pad = min(round(2 / dt), len(values) - 1)
    padded = np.pad(values, pad, mode="reflect")
    return forward(forward(padded)[::-1])[::-1][pad:pad + len(values)]


def filter_longitudinal(times_s, acceleration, vertical_times_s=(), vertical_mps2=()):
    """Keep source timestamps and NaNs. Process contiguous finite spans independently."""
    times = np.asarray(times_s, dtype=float)
    values = np.asarray(acceleration, dtype=float)
    result = values.copy()
    if times.size < 3:
        return result

    z_time = np.asarray(vertical_times_s, dtype=float)
    z = np.asarray(vertical_mps2, dtype=float)
    usable_z = np.isfinite(z_time) & np.isfinite(z)
    z_time, z = z_time[usable_z], z[usable_z]
    order = np.argsort(z_time)
    z_time, z = z_time[order], z[order]
    excitation = np.zeros(times.size)
    lo = np.searchsorted(times, z_time - EXCITATION_HALF_WINDOW_S)
    hi = np.searchsorted(times, z_time + EXCITATION_HALF_WINDOW_S, side="right")
    amplitudes = np.minimum(abs(z - VERTICAL_REFERENCE_MPS2), SATURATION_MPS2)
    for z_t, amp, left, right in zip(z_time, amplitudes, lo, hi):
        if left < right:
            distance = abs(times[left:right] - z_t) / EXCITATION_HALF_WINDOW_S
            envelope = amp * (1 + np.cos(np.pi * np.minimum(distance, 1))) / 2
            excitation[left:right] = np.maximum(excitation[left:right], envelope)

    differences = np.diff(times)
    steps = differences[np.isfinite(differences) & (differences > 0)]
    if not steps.size:
        return result
    nominal_dt = np.median(steps)
    valid = np.isfinite(times) & np.isfinite(values)
    cuts = np.flatnonzero(~(valid[1:] & valid[:-1]) | (differences <= 0)
                         | (differences > max(0.10, 3 * nominal_dt))) + 1
    for span in np.split(np.arange(times.size), cuts):
        if span.size < 3 or not valid[span].all():
            continue
        x = times[span] - times[span[0]]
        dt = np.median(np.diff(x))
        grid = np.arange(0, x[-1] + dt, dt)
        interpolated = np.interp(grid, x, values[span])
        frequencies = cutoff_frequency(excitation[span])
        if np.all(frequencies == BASE_HZ):
            result[span] = np.interp(x, grid, _forward_backward(interpolated, dt, BASE_HZ))
            continue
        bank = np.array([np.interp(x, grid, _forward_backward(interpolated, dt, f))
                         for f in range(int(MIN_HZ), int(BASE_HZ) + 1)])
        lower = np.minimum(np.floor(frequencies).astype(int), int(BASE_HZ) - 1)
        fraction = frequencies - lower
        index = np.arange(span.size)
        result[span] = bank[lower - int(MIN_HZ), index] * (1 - fraction) + bank[lower - int(MIN_HZ) + 1, index] * fraction
    for span in np.split(np.arange(times.size), cuts):
        if span.size < 3 or not valid[span].all():
            continue
        t = times[span]
        a = result[span]
        left = np.searchsorted(t, t - 0.10)
        right = np.searchsorted(t, t + 0.10, side="right")
        sums = np.r_[0.0, np.cumsum(a)]
        average = (sums[right] - sums[left]) / (right - left)
        # As vertical excitation increases, rely more on the adaptive low-pass output.
        sliding_mean_weight = 0.95 - 0.60 * excitation[span] / SATURATION_MPS2
        result[span] = a + (average - a) * sliding_mean_weight
    return result
