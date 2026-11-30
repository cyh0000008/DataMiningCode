from pathlib import Path
import subprocess
import sys
import unittest
import numpy as np

from mining_common.stop_jerk import (
    acceleration_oscillation_events, oscillation_windows, moving_average, fitted_jerk,
)


class SharedJerkWaveformTests(unittest.TestCase):
    def test_reference_parity_and_scene_boundaries(self):
        t = np.arange(0, 10, .02)
        acceleration = -.5 + 1.2 * np.exp(-((t - 6) / .7) ** 8) * np.sin((t - 5) * 2 * np.pi)
        smoothed = moving_average(t, acceleration, .3)
        reference = list(oscillation_windows(t, smoothed, fitted_jerk(t, smoothed)))
        events = acceleration_oscillation_events(t, acceleration, np.ones(len(t), bool))
        self.assertEqual(len(events), len(reference))
        self.assertTrue(events)
        for event, expected in zip(events, reference):
            self.assertAlmostEqual(event["amplitude"], expected[-1])
        mask = np.ones(len(t), bool)
        mask[(t > 5.8) & (t < 6.2)] = False
        for event in acceleration_oscillation_events(t, acceleration, mask):
            self.assertFalse(np.any(~mask[event["start_index"]:event["end_index"] + 1]))
        self.assertFalse(acceleration_oscillation_events(t, -.5 + t * .2, np.ones(len(t), bool)))

    def test_no_torque_required_by_either_adapter(self):
        script = r'''
from pathlib import Path
import sys
import numpy as np
root=Path.cwd()
sys.path.insert(0,str(root/'J6B_UnifiedMining'))
from signal_preprocessor import SignalFrame
from filters.acc_torque_jerkiness_count import AccTorqueJerkinessCountMetric
from filters.acc_jerkiness_after_override_release import AccJerkinessAfterOverrideReleaseMetric
from filters.acc_override_brake_request_jerkiness import AccOverrideBrakeRequestJerkinessMetric
from filters.acc_start_no_override_jerkiness import AccStartNoOverrideJerkinessMetric
t=np.arange(0,10,.02)
a=-.5+1.2*np.exp(-((t-6)/.7)**8)*np.sin((t-5)*2*np.pi)
frame=SignalFrame('test','',{},dict(time_s=t, acceleration=a, ego_speed=np.ones(len(t))*10,
 acc_active_flag=np.ones(len(t)),pedal_override_flag=np.zeros(len(t))),{})
for cls in (AccTorqueJerkinessCountMetric,AccJerkinessAfterOverrideReleaseMetric,AccOverrideBrakeRequestJerkinessMetric,AccStartNoOverrideJerkinessMetric):
 assert not any('torque' in key for key in cls.required_fields)
assert AccTorqueJerkinessCountMetric().evaluate(frame).bad_cases>0
sys.path.insert(0,str(root/'MMT_UnifiedMining'))
from metrics.can.code import acc_jerkiness as m
assert not any('Trq' in key for key in m.REQUIRED_SIGNALS)
result=m.evaluate_acc_jerkiness_from_axis(None,t.tolist(),a.tolist(),[True]*len(t),0,10,'test','test')
assert result['event_count']>0
truncated=m.evaluate_acc_jerkiness_from_axis(None,t.tolist(),a[:-5].tolist(),[True]*len(t),0,10,'test','test')
assert truncated['total_sample_count']==len(a)-5
masked=m.evaluate_acc_jerkiness_from_axis(None,t.tolist(),a.tolist(),[True]*len(t),0,10,'test','test',excluded_scene_mask=[False]*20)
assert masked['total_sample_count']==20
for name in ('acc_jerkiness_after_override_release','acc_override_brake_request_jerkiness','acc_start_no_override_jerkiness'):
 import importlib
 module=importlib.import_module('metrics.can.code.'+name)
 assert not any('Trq' in key for key in module.REQUIRED_SIGNALS)
for name in ('acc_jerkiness','acc_heavy_braking_count'):
 assert not (root/'MMT_UnifiedMining/metrics/topic/code'/f'{name}.py').exists()
'''
        result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[2], capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
