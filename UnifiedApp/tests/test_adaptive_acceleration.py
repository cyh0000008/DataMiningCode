import numpy as np

from mining_common.adaptive_acceleration import cutoff_frequency, filter_longitudinal
from mining_common.comfort_jerk import comfort_violation_mask


def test_comfort_jerk_requires_a_continuous_same_direction_run():
    time = np.arange(30) * 0.01
    jerk = np.r_[np.full(6, 2.), np.full(6, -2.), 0., np.full(11, 2.), np.zeros(6)]
    qualified = comfort_violation_mask(time, jerk, lower=-1.5, upper=1.5)
    np.testing.assert_array_equal(np.flatnonzero(qualified), np.arange(13, 24))


def test_adaptive_cutoff_calibration():
    np.testing.assert_allclose(
        cutoff_frequency([0, 0.25, 0.5, 0.65, 0.8, 0.975, 1.15, 1.325, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5]),
        [7, 6.5, 6, 5.5, 5, 4.9375, 4.75, 4.4375, 4, 3.5, 3, 2.5, 2, 1.5, 1, 1],
    )


def test_vertical_excitation_strengthens_filter_without_dropping_samples():
    t = np.arange(1000) / 100
    a = np.sin(2 * np.pi * 12 * t)
    a[495:505] = np.nan
    z = np.full(t.size, 9.81)
    z[290:335] += 2
    baseline = filter_longitudinal(t, a)
    filtered = filter_longitudinal(t, a, t, z)
    np.testing.assert_array_equal(np.isnan(filtered), np.isnan(a))
    np.testing.assert_allclose(filtered[600:625], baseline[600:625])
    limited = filter_longitudinal(t, a, t, np.minimum(z, 9.81 + 1.5))
    assert np.ptp(filtered[300:325]) < np.ptp(limited[300:325]) < np.ptp(baseline[300:325])
