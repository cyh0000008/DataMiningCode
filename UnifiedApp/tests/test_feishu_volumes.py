from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from UnifiedApp.unified_app.feishu_volumes import prepare_volumes, volume_instructions


class FeishuVolumeTests(unittest.TestCase):
    def test_small_bundle_uses_original_including_limit(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
                "UnifiedApp.unified_app.feishu_volumes.DIRECT_LIMIT", 10):
            bundle = Path(tmp) / "report.zip"
            bundle.write_bytes(b"0123456789")
            self.assertEqual(prepare_volumes(bundle, "key"), [bundle.resolve()])
            self.assertFalse((bundle.parent / ".feishu_parts").exists())

    def test_oversized_bundle_is_lossless_and_original_untouched(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
                "UnifiedApp.unified_app.feishu_volumes.DIRECT_LIMIT", 10), patch(
                "UnifiedApp.unified_app.feishu_volumes.PART_SIZE", 8):
            bundle = Path(tmp) / "report ' model.zip"
            data = bytes(range(23))
            bundle.write_bytes(data)
            before = bundle.stat().st_mtime_ns
            parts = prepare_volumes(bundle, "key")
            self.assertEqual([p.stat().st_size for p in parts], [8, 8, 7])
            self.assertEqual(b"".join(p.read_bytes() for p in parts), data)
            self.assertEqual(bundle.read_bytes(), data)
            self.assertEqual(bundle.stat().st_mtime_ns, before)
            parts[0].write_bytes(b"broken")
            self.assertEqual(prepare_volumes(bundle, "key"), parts)
            self.assertEqual(b"".join(p.read_bytes() for p in parts), data)
            self.assertEqual(list(parts[0].parent.glob("*.tmp")), [])
            instructions = volume_instructions(parts, bundle.name)
            self.assertIn("cat --", instructions)
            self.assertIn("report '' model.zip", instructions)
