from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from UnifiedApp.unified_app import feishu_base as base


class BaseDeliveryTests(unittest.TestCase):
    def test_cli_uses_existing_bot_profile_instead_of_base_user_profile(self):
        from UnifiedApp.unified_app import feishu_bot

        target = {"base_token": "base", "table_id": "tbl_test", "profile": "old-user"}
        with patch.object(feishu_bot, "cli_command", return_value=["lark-cli"]), \
             patch.object(feishu_bot, "config_path", return_value=Path("bot.json")), \
             patch.object(feishu_bot, "load_bot_config", return_value={"profile": "existing-bot"}), \
             patch.object(base.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = b'{"ok":true,"data":{}}'
            base._call(target, "+field-list", [], Path.cwd())
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--profile") + 1], "existing-bot")
        self.assertEqual(argv[argv.index("--as") + 1], "bot")

    def test_record_matches_existing_table_convention(self):
        fields = base.record_fields("C1UL-2-TU27PV007", "Ver16.4.3", "20261123-20261126",
                                    "PHEV", "Fx", "j6b", {})
        self.assertEqual(fields["车型"], ["C1UL-2"])
        self.assertEqual(fields["软件版本"], "16.4.3")
        self.assertEqual(fields["智驾等级"], ["L2"])
        self.assertEqual(fields["统计结束日期"], "2026-11-26T00:00:00+08:00")
        self.assertEqual(fields["是否进行KPI报告AI分析"], ["是"])
        self.assertNotIn("KPI报告AI分析图示", fields)
        self.assertNotIn("KPI报告AI分析结果", fields)

    def test_recognizes_vh_vehicle_suffix_without_stripping_model_variant(self):
        for vehicle, expected in (("NCLB-VH27PV016", "NCLB"), ("358-2", "358-2")):
            fields = base.record_fields(vehicle, "Ver17", "20261208", "PHEV", "Fx", "j6b", {})
            self.assertEqual(fields["车型"], [expected])

    def test_partial_failure_resumes_same_record_without_reuploading_first(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            reports = [root / name for name in ("compare.xlsx", "bad.xlsx")]
            for path in reports:
                path.write_bytes(b"fixture")
            item = {"target": {}, "fields": {}, "files": list(map(str, reports))}
            state = root / "job.json"
            schema = {"fields": [{"name": name, "type": "attachment"} for name in base.ATTACHMENTS]}
            record = {"record_id_list": ["rec1"], "fields": base.ATTACHMENTS, "data": [[None, None]]}
            with patch.object(base, "_call", side_effect=[schema, {}, {"record_id_list": ["rec1"]},
                                                               record, {}, RuntimeError("upload failed")]):
                with self.assertRaises(RuntimeError):
                    base.deliver(state, item)
            self.assertEqual(item["record_id"], "rec1")
            self.assertEqual(item["uploaded"], ["版本KPI报告"])
            with patch.object(base, "_call", side_effect=[record, {}]) as cli:
                base.deliver(state, item)
                self.assertEqual([call.args[1] for call in cli.call_args_list],
                                 ["+record-get", "+record-upload-attachment"])
                self.assertIn("Bad Case列表", cli.call_args.args[2])
            self.assertTrue(item["sent"])
