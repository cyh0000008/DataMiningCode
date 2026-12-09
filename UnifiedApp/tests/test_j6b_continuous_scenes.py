import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]


class J6BContinuousSceneTests(unittest.TestCase):
    def test_curve_and_slope_never_bridge_invalid_samples(self):
        result = subprocess.run(
            [sys.executable, "-c", r'''
from copy import deepcopy
import importlib
import numpy as np
from metric_utils import curvature_segments, slope_no_front_segments, find_scene_segments
from signal_preprocessor import SignalFrame

t = np.round(np.arange(0, 14.01, 0.1), 6)
fields = {
    "time_s": t, "acc_active_flag": np.ones(t.size, dtype=bool),
    "moving_flag": np.ones(t.size, dtype=bool),
    "ego_speed_mps": np.full(t.size, 10.),
    "curv_enable_flag": np.ones(t.size, dtype=bool),
    "front_ttc": np.full(t.size, np.inf), "curvature": np.full(t.size, 0.005),
    "cutin_ttc_calc": np.full(t.size, np.inf),
    "cutin_valid": np.zeros(t.size, dtype=bool),
    "front_range": np.full(t.size, 40.),
    "slope_acc": np.full(t.size, 0.2), "front_valid": np.zeros(t.size, dtype=bool),
    "curv_speed_limit": np.full(t.size, 20.), "set_speed": np.full(t.size, 36.),
}
frame = SignalFrame("synthetic", "", {}, fields, {})
for function, changes in (
    (curvature_segments, (
        ("acc_active_flag", False), ("curv_enable_flag", False),
        ("moving_flag", False), ("ego_speed_mps", 1), ("front_ttc", 4.49),
    )),
    (slope_no_front_segments, (
        ("acc_active_flag", False), ("moving_flag", False), ("slope_acc", 0),
        ("front_valid", True), ("curv_speed_limit", 9), ("ego_speed_mps", 14),
    )),
):
    entry_offset = 10 if function is slope_no_front_segments else 0
    assert [(s.start, s.end) for s in function(frame)] == [(entry_offset, 140)]
    for field, value in changes:
        for count in (1, 2, 4):
            changed = deepcopy(frame)
            changed.fields[field][70:70 + count] = value
            if field == "front_ttc":
                changed.fields["front_valid"][70:70 + count] = True
            if function is slope_no_front_segments and field == "front_valid":
                changed.fields["front_range"][70:70 + count] = 30.
            segments = function(changed)
            if function is slope_no_front_segments and field == "ego_speed_mps":
                # A brief speed departure is retained by the two-second
                # steady-cruise excursion rule, unlike an invalid control frame.
                assert [(s.start, s.end) for s in segments] == [(entry_offset, 140)]
                continue
            assert [(s.start, s.end) for s in segments] == [
                (entry_offset, 69), (70 + count + entry_offset, 140)
            ], (field, count, segments)
            assert all(not (s.start <= 70 <= s.end) for s in segments)
    # Individually too-short halves must not qualify through a one-frame gap.
    short = deepcopy(frame)
    length, gap = (61, 30) if function is curvature_segments else (81, 40)
    short.fields = {key: values[:length].copy() for key, values in fields.items()}
    short.fields["acc_active_flag"][gap] = False
    assert function(short) == []

sustained = deepcopy(frame)
sustained.fields["ego_speed_mps"][70:95] = 14
assert [(s.start, s.end) for s in slope_no_front_segments(sustained)] == [(10, 69)]

# A leading 5 and a later 2 -> 5 are not confirmed Override transitions.
lateral = deepcopy(frame)
lateral.fields["lateral_lcc_state"] = np.full(t.size, 4.)
lateral.fields["lateral_lcc_state"][:10] = 5
lateral.fields["lateral_lcc_state"][50:70] = 5
lateral.fields["lateral_lcc_state"][89] = 2
lateral.fields["lateral_lcc_state"][90:97] = 5
assert [(s.start, s.end) for s in curvature_segments(lateral)] == [(0, 49), (70, 140)]

# Curvature uses a three-second timestamp span; shape still needs five high-curvature samples.
for value in (20.01, 30., np.inf):
    changed = deepcopy(frame)
    changed.fields["front_valid"][:] = True
    changed.fields["front_ttc"][:] = value
    assert [(s.start, s.end) for s in curvature_segments(changed)] == [(0, 140)]
for value in (3.5, 20., np.nan):
    changed = deepcopy(frame)
    changed.fields["front_valid"][:] = True
    changed.fields["front_ttc"][:] = value
    assert not curvature_segments(changed)
for count, expected in ((30, False), (31, True)):
    changed = deepcopy(frame)
    changed.fields = {key: values[:count].copy() for key, values in fields.items()}
    assert bool(curvature_segments(changed)) == expected
for count, expected in ((60, False), (61, True)):
    changed = deepcopy(frame)
    changed.fields = {key: values[:count].copy() for key, values in fields.items()}
    assert bool(slope_no_front_segments(changed)) == expected
for qualified, expected in ((4, False), (5, True)):
    changed = deepcopy(frame)
    changed.fields["curvature"][:] = 0.004
    changed.fields["curvature"][:qualified] = 0.005
    assert bool(curvature_segments(changed)) == expected

# All six CPI metrics use the same strict scene selection through the dispatcher.
changed = deepcopy(frame)
changed.fields["acc_active_flag"][70] = False
for name in (
    "curvature_min_acc", "curvature_min_jerk", "curvature_min_speed",
    "slope_no_frnt_acc", "slope_no_frnt_jerk", "slope_no_frnt_vel_fluct",
):
    metric = importlib.import_module("filters." + name).create_metric()
    segments = find_scene_segments(changed, metric.scene)
    offset = 10 if name.startswith("slope_") else 0
    assert [(s.start, s.end) for s in segments] == [(offset, 69), (71 + offset, 140)], name
'''],
            cwd=ROOT / "J6B_UnifiedMining",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
