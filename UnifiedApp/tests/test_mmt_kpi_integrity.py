from pathlib import Path
import subprocess
import sys
import unittest


class MMTKpiIntegrityTests(unittest.TestCase):
    def test_failure_rows_exposure_alignment_and_shared_code_hash(self):
        code = r'''
from pathlib import Path
import tempfile
import csv
from unittest.mock import patch
from openpyxl import load_workbook
from DataMining import metric_row_unavailable, calculate_case_sums, generate_unified_report, calculate_metric_code_hash
from longitudinal_preprocessor import _find_closest_paragraph, _get_unp_msd_control_meta_time, _parse_unp_planning
assert _find_closest_paragraph(1000,[{'timestamp_ms':1300}]) is not None
assert _find_closest_paragraph(1000,[{'timestamp_ms':1300.001}]) is None
assert _get_unp_msd_control_meta_time({'InputMessageInfo':{'messageInfos':{'/msd/endpoint/control_command':{'metaTimeMs':100},'/msd/prediction/prediction_result_auto':{'metaTimeMs':90}}}})==100
assert _get_unp_msd_control_meta_time({'InputMessageInfo':{'messageInfos':{'/vehicle/chassis_report':{'metaTimeMs':80}}}})==80
assert _parse_unp_planning('1000000000000000000 seq: 1\nframe_id: "{}"\n')==[]
old_hash=calculate_metric_code_hash({})
read=Path.read_bytes
def changed(path):
 value=read(path)
 return value+b'\n# calibration' if path.parent.name=='mining_common' and path.name=='stop_jerk.py' else value
with patch.object(Path,'read_bytes',changed):assert calculate_metric_code_hash({})!=old_hash
valid={'检查结果':'否','符合要求的内容':'valid','总Case':'0','Bad Case':'0','段里程(km)':'0'}
failed={**valid,'符合要求的内容':'执行失败: broken','段里程(km)':'100','总Case':'20','Bad Case':'1'}
assert metric_row_unavailable(failed)
assert calculate_case_sums([failed,valid])['total_mileage_km']==0
with tempfile.TemporaryDirectory() as temp:
 folder=Path(temp)
 stamp='2026-12-01_10-00-00'
 fields=list(valid)
 for name,rows in [('acc_lost_arbitration',[valid,failed]),('acc_set_speed_reach',[{**valid,'段里程(km)':'2'},failed])]:
  with (folder/f'can__{name}_{stamp}.csv').open('w',encoding='utf-8-sig',newline='') as f:
   writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(rows)
 report=generate_unified_report(folder,'report',stamp,{'can__acc_lost_arbitration':'MPI','can__acc_set_speed_reach':'MPI'})
 book=load_workbook(report);sheet=book.active
 columns={cell.value:cell.column for cell in sheet[1]}
 rows={sheet.cell(r,columns['指标名称']).value:r for r in range(2,sheet.max_row+1)}
 assert sheet.cell(rows['acc_lost_arbitration'],columns['MPI']).value=='未统计'
 assert sheet.cell(rows['acc_set_speed_reach'],columns['MPI']).value=='>2(2/0)'
 assert '部分未统计' in sheet.cell(rows['acc_set_speed_reach'],columns['统计状态']).value
 book.close()
'''
        result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[2] / "MMT_UnifiedMining", capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
