from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'MMT_UnifiedMining'))
from mining_common.jerk_screening import repeated_jerk_events


class MMTJerkScreeningTests(unittest.TestCase):
    def signal(self, cycles=2, amplitude=4):
        t = np.arange(0, cycles*.8+.001, .01)
        return t, -4+amplitude*np.cos(2*np.pi*t/.8)

    def test_complete_cycles_and_strength(self):
        for cycles in (1, 1.5, 1.75):
            t, a = self.signal(cycles)
            self.assertFalse(repeated_jerk_events(t,a,np.ones(len(t),bool)), cycles)
        t, a = self.signal()
        events = repeated_jerk_events(t,a,np.ones(len(t),bool))
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['complete_cycles'],2)
        self.assertGreaterEqual(events[0]['positive_jerk_peak'],9)
        t, a = self.signal(amplitude=.5)
        self.assertFalse(repeated_jerk_events(t,a,np.ones(len(t),bool)))

    def test_scene_boundary_nan_and_gap_cannot_join_cycles(self):
        t,a = self.signal()
        valid = np.ones(len(t),bool)
        valid[80] = False
        self.assertFalse(repeated_jerk_events(t,a,valid))
        a[80] = np.nan
        self.assertFalse(repeated_jerk_events(t,a,np.ones(len(t),bool)))
        t,a = self.signal()
        t[81:] += .3
        self.assertFalse(repeated_jerk_events(t,a,np.ones(len(t),bool)))

    def test_fx_requires_torque_ax_does_not(self):
        t,a = self.signal()
        valid = np.ones(len(t),bool)
        self.assertTrue(repeated_jerk_events(t,a,valid,interface='Ax'))
        with self.assertRaises(ValueError):
            repeated_jerk_events(t,a,valid,interface='Fx')
        self.assertFalse(repeated_jerk_events(t,a,valid,interface='Fx',drive=a*0,brake=a*0))
        self.assertFalse(repeated_jerk_events(t,a,valid,interface='Fx',drive=1000*a,brake=1000*a))
        self.assertTrue(repeated_jerk_events(t,a,valid,interface='Fx',drive=1000*a,brake=-1000*a))
