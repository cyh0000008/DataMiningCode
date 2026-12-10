from pathlib import Path
import subprocess
import sys
import unittest

import numpy as np
from openpyxl import load_workbook

from mining_common.stop_jerk import ControlSample, ChassisSample, UnpSample, detect_stop_times, analyze_event
from CompareKPI_United.mpi_cpi_compare import (
    ensure_stop_jerk_row, POWERTRAIN_RELEASE_THRESHOLDS, MetricValue, compare_metric,
    resolve_signal_mapping, assess_release,
)


class StopJerkTests(unittest.TestCase):
    def test_both_pipeline_adapters(self):
        root = Path(__file__).resolve().parents[2]
        code = r'''
import importlib.util
from pathlib import Path
import sys
import numpy as np
root = Path.cwd()
sys.path.insert(0, str(root / "J6B_UnifiedMining"))
from signal_preprocessor import SignalFrame
from filters.stop_jerk import StopJerkMetric
t = np.arange(0, 10, .02)
speed = np.maximum(0, 5 * (1 - t / 9))
a = -.5 + 1.2 * np.exp(-((t - 6) / .7) ** 8) * np.sin((t - 5) * 2 * np.pi)
fields = dict(time_s=t, acceleration=a, ego_speed_mps=speed,
    stationary_flag=speed<=.15, acc_active_flag=np.ones(len(t)), pedal_override_flag=np.zeros(len(t)))
frame = SignalFrame("test", "", {}, fields, {})
result = StopJerkMetric().evaluate(frame)
assert (result.total_cases, result.bad_cases) == (1, 0), result
frame.fields['acceleration'] = -4+4*np.cos(2*np.pi*t/.8)
result = StopJerkMetric().evaluate(frame)
assert (result.total_cases, result.bad_cases) == (1, 1), result
frame.fields['acceleration'] = -4+4*np.cos(2*np.pi*t/.7)
result = StopJerkMetric().evaluate(frame)
assert (result.total_cases, result.bad_cases) == (1, 1), result
sys.path.insert(0, str(root / "MMT_UnifiedMining"))
path = root / "MMT_UnifiedMining/metrics/topic/code/stop_jerk.py"
spec = importlib.util.spec_from_file_location("mmt_stop_adapter", path)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
frames = [{"unp_timestamp_ms": x*1000} for x in t]
frames[0]["_stop_jerk_sources"] = {
 "control": [{"timestamp_ms": x*1000, "acc_ego_real": v, "acc_ref": None} for x,v in zip(t,a)],
 "chassis": [{"timestamp_ms": x*1000, "vehicle_speed_average": v, "stationary": bool(v<=.15), "throttle_override": False} for x,v in zip(t,speed)],
 "unp": [{"timestamp_ms": x*1000, "frame_data": {"NP_State": {"function": "UNP"}}} for x in t],
}
bad, details, stats = m.__run_haoran_data_run__(frames)
assert not bad and stats["All Case Count"] == 1 and stats["Bad Case"] == 0, (details,stats)
# A strong repeated oscillation passes the new MMT CPI screen; denominator stays one stop.
for row in frames[0]["_stop_jerk_sources"]["control"]:
 row['acc_ego_real'] = -4+4*np.cos(2*np.pi*(row['timestamp_ms']/1000)/.8)
bad, details, stats = m.__run_haoran_data_run__(frames)
assert bad and stats["All Case Count"] == stats["Bad Case"] == 1, (details,stats)
'''
        result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_reference_rules(self):
        t = np.arange(0, 10, .02)
        speed = np.maximum(0, 5 * (1 - t / 9))
        chassis = [ChassisSample(x * 1000, float(v), v <= .15, False) for x, v in zip(t, speed)]
        active = [UnpSample(x * 1000, True) for x in t]
        self.assertEqual(len(detect_stop_times(chassis)), 1)
        for bad in (False, True):
            a = np.full(len(t), -.5)
            if bad:
                a += 1.2 * np.exp(-((t - 6) / .7) ** 8) * np.sin((t - 5) * 2 * np.pi)
            control = [ControlSample(x * 1000, None, float(v)) for x, v in zip(t, a)]
            event, reason = analyze_event("test", Path("."), 9000., control, chassis, active)
            self.assertIsNotNone(event, reason)
            self.assertEqual(event.bad, bad)
        chassis[200].override = True
        event, reason = analyze_event("test", Path("."), 9000., control, chassis, active)
        self.assertIsNone(event)
        self.assertIn("override", reason)

    def test_missing_baseline_and_all_release_thresholds(self):
        for powertrain, profiles in POWERTRAIN_RELEASE_THRESHOLDS.items():
            for profile, thresholds in profiles.items():
                self.assertEqual(thresholds["刹停顿挫"], 30)
                self.assertEqual(resolve_signal_mapping("刹停顿挫", profile)[1:], ("stop_jerk", "CPI"))
        self.assertEqual(compare_metric(MetricValue(), MetricValue(raw="40", number=40))[0], "缺失")
        self.assertEqual(assess_release(MetricValue(raw="40", number=40), 30, "CPI"), "可准出")
        for template in ("template.xlsx", "templates/template_J6B.xlsx", "templates/template_MMT.xlsx"):
            book = load_workbook(Path(__file__).resolve().parents[2] / "CompareKPI_United" / template)
            sheet = book.active
            ensure_stop_jerk_row(sheet)
            ensure_stop_jerk_row(sheet)
            rows = [r for r in range(1, sheet.max_row + 1) if sheet.cell(r, 2).value == "刹停顿挫"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(sheet.cell(rows[0], 3).value, "行车")
            book.close()
