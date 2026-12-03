"""Time-based acceleration smoothing shared by Topic metrics and their plots."""
from contextvars import ContextVar
import math

import numpy as np

from jerk_utils import JERK_SMOOTHING_WINDOW_S, time_window_moving_average


plot_curves = ContextVar("acceleration_plot_curves", default=None)


def smooth_samples(samples):
    """Return smoothed values indexed by unique source timestamp in ms."""
    unique = {t: a for t, a in samples if isinstance(t, (int, float))
              and isinstance(a, (int, float)) and math.isfinite(t) and math.isfinite(a)}
    if not unique:
        return {}
    timestamps = sorted(unique)
    relative_s = (np.asarray(timestamps) - timestamps[0]) / 1000.0
    values = time_window_moving_average(relative_s, np.asarray([unique[t] for t in timestamps]),
                                        JERK_SMOOTHING_WINDOW_S)
    curve = dict(zip(timestamps, map(float, values)))
    curves = plot_curves.get()
    if curves is not None:
        curves.append(curve)
    return curve
