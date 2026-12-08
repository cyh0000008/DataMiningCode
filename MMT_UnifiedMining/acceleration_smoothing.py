"""Time-based acceleration smoothing shared by Topic metrics and their plots."""
from contextvars import ContextVar
import math


plot_curves = ContextVar("acceleration_plot_curves", default=None)


def smooth_samples(samples):
    """Collect prefiltered values indexed by unique source timestamp in ms."""
    unique = {t: a for t, a in samples if isinstance(t, (int, float))
              and isinstance(a, (int, float)) and math.isfinite(t) and math.isfinite(a)}
    if not unique:
        return {}
    curve = dict(sorted(unique.items()))
    curves = plot_curves.get()
    if curves is not None:
        curves.append(curve)
    return curve
