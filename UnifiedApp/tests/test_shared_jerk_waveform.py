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
a=-4+4*np.cos(2*np.pi*t/.7)
frame=SignalFrame('test','',{},dict(time_s=t, acceleration=a, ego_speed=np.ones(len(t))*10,
 acc_active_flag=np.ones(len(t)),pedal_override_flag=np.zeros(len(t))),{})
for cls in (AccTorqueJerkinessCountMetric,AccJerkinessAfterOverrideReleaseMetric,AccOverrideBrakeRequestJerkinessMetric,AccStartNoOverrideJerkinessMetric):
 assert not any('torque' in key for key in cls.required_fields)
metric=AccTorqueJerkinessCountMetric()
metric.brake_interface='Ax'
assert metric.evaluate(frame).bad_cases>0
# J6B Fx screens the same acceleration waveform without torque.
metric.brake_interface='Fx'
assert metric.evaluate(frame).bad_cases>0
frame.fields.update(actual_drive_torque=1000*a, actual_brake_torque=-1000*a,
 actual_drive_torque_valid=np.zeros(len(t)), actual_brake_torque_valid=np.zeros(len(t)))
assert metric.evaluate(frame).bad_cases>0
frame.fields['actual_drive_torque_valid'][:]=1
assert metric.evaluate(frame).bad_cases>0
metric.brake_interface='Ax'
assert metric.evaluate(frame).bad_cases>0
sys.path.insert(0,str(root/'MMT_UnifiedMining'))
from metrics.can.code import acc_jerkiness as m
assert not any('Trq' in key for key in m.REQUIRED_SIGNALS)
a=-4+4*np.cos(2*np.pi*t/.8)
result=m.evaluate_acc_jerkiness_from_axis(None,t.tolist(),a.tolist(),[True]*len(t),0,10,'test','test',brake_interface='Ax')
assert result['event_count']>0
class TorqueSession:
 brake_interface='Fx'
 invalid=0
 def has_signal(self,key): return True
 def sample_signal_to_axis(self,key,axis,**kwargs):
  if key in (m.ACTUAL_DRIVE_TORQUE_VALID_SIGNAL,m.ACTUAL_BRAKE_TORQUE_VALID_SIGNAL):
   return [self.invalid]*len(axis)
  return (1000*a if key==m.ACTUAL_DRIVE_TORQUE_SIGNAL else -1000*a).tolist()
torque_session=TorqueSession()
fx=m.evaluate_acc_jerkiness_from_axis(torque_session,t.tolist(),a.tolist(),[True]*len(t),0,10,'test','test')
assert fx['event_count']>0
torque_session.invalid=1
fx=m.evaluate_acc_jerkiness_from_axis(torque_session,t.tolist(),a.tolist(),[True]*len(t),0,10,'test','test')
assert fx['event_count']==0
assert m.ACTUAL_DRIVE_TORQUE_SIGNAL not in m.required_signals_for_interface('Fx')
assert m.ACTUAL_DRIVE_TORQUE_SIGNAL not in m.required_signals_for_interface('Ax')
truncated=m.evaluate_acc_jerkiness_from_axis(None,t.tolist(),a[:-5].tolist(),[True]*len(t),0,10,'test','test',brake_interface='Ax')
assert truncated['total_sample_count']==len(a)-5
masked=m.evaluate_acc_jerkiness_from_axis(None,t.tolist(),a.tolist(),[True]*len(t),0,10,'test','test',excluded_scene_mask=[False]*20,brake_interface='Ax')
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
