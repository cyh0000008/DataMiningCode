import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from openpyxl import load_workbook
from mining_common.brake_interface import AX_METRICS, SHARED_METRICS, REMOVED_METRICS, metric_matches_interface
from UnifiedApp.unified_app.job_spec import J6BJobSpec, MMTJobSpec, CompareJobSpec
from CompareKPI_United.mpi_cpi_compare import build_report, find_comparison_date_groups, resolve_signal_mapping
from UnifiedApp.tests.test_release_reporting import ReleaseReportingTests, ROOT


class BrakeInterfaceTests(unittest.TestCase):
    def test_presets_and_interface_gate(self):
        for cls in (J6BJobSpec, MMTJobSpec, CompareJobSpec):
            self.assertEqual(cls.from_dict({}).brake_interface, "Fx")
            self.assertEqual(cls.from_dict({"brake_interface": "ax"}).brake_interface, "Ax")
            self.assertEqual(cls.from_dict(cls(brake_interface="Ax").to_dict()).brake_interface, "Ax")
        for name in AX_METRICS:
            self.assertTrue(metric_matches_interface(name, "Ax"))
            self.assertFalse(metric_matches_interface(name, "Fx"))
        self.assertTrue(metric_matches_interface("stop2go_max_acc", "Ax"))
        for name in REMOVED_METRICS:
            self.assertFalse(metric_matches_interface(name, "Fx"))
            self.assertFalse(metric_matches_interface(name, "Ax"))
        self.assertTrue(metric_matches_interface("stop2go_max_acc", "Fx"))

    def test_actual_loaders(self):
        scripts = {
            "J6B_UnifiedMining": '''from pathlib import Path
from DataMining import load_config, load_metrics
c=load_config(Path('config.json'))
for interface in ('Fx','Ax'):
 c['brake_interface']=interface
 names={m.name for m in load_metrics(Path('filters'),['all'],c)}
 assert names and not names&REMOVED_METRICS
 assert (names <= AX_METRICS|SHARED_METRICS and AX_METRICS<=names) if interface=='Ax' else not names&AX_METRICS
''',
            "MMT_UnifiedMining": '''from DataMining import load_config,load_metric_modules
c=load_config('config.json')
for interface in ('Fx','Ax'):
 names=set()
 for p in c.pipelines:
  p.brake_interface=interface
  names.update(m.name for m in load_metric_modules(p))
 assert names and not names&REMOVED_METRICS
 assert (names <= AX_METRICS|SHARED_METRICS and AX_METRICS<=names) if interface=='Ax' else not names&AX_METRICS
''',
        }
        for folder, script in scripts.items():
            script = "from pathlib import Path\nimport sys\nsys.path.insert(0,str(Path.cwd().parent))\nfrom mining_common.brake_interface import AX_METRICS, SHARED_METRICS, REMOVED_METRICS\n" + script
            result = subprocess.run([sys.executable, "-c", script], cwd=ROOT.parent / folder, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_old_baseline_and_headers(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            base, target = folder / "base.xlsx", folder / "target.xlsx"
            ReleaseReportingTests._write_input(base, True)
            ReleaseReportingTests._write_input(target, False)
            for interface in ("Fx", "Ax"):
                out = folder / (interface + ".xlsx")
                build_report(ROOT, ROOT / "template.xlsx", out, base, target, False, "MMT", brake_interface=interface,
                             base_vehicle="CAR", target_vehicle="CAR", base_date="20261020", target_date="20261026",
                             base_version="V1", target_version="V2")
                book = load_workbook(out)
                sheet = book.active
                self.assertEqual(sheet["A2"].value, "动力形式")
                self.assertEqual(sheet["A3"].value, "制动接口")
                self.assertEqual(sheet["E3"].value, interface)
                self.assertEqual(len(find_comparison_date_groups(sheet)), 2)
                visible = set()
                for row in range(1, sheet.max_row + 1):
                    mapping = resolve_signal_mapping(str(sheet.cell(row, 2).value), "MMT")
                    if mapping and not sheet.row_dimensions[row].hidden:
                        visible.add(mapping[1])
                if interface == "Ax":
                    self.assertTrue(AX_METRICS <= visible)
                    self.assertTrue(visible <= AX_METRICS | SHARED_METRICS)
                else:
                    self.assertFalse(visible & AX_METRICS)
                book.close()
