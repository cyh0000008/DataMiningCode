import json
import unittest

from UnifiedApp.unified_app.feishu_errors import delivery_error, safe_error_text


class FeishuErrorTests(unittest.TestCase):
    def test_stderr_error_envelope_keeps_actionable_fields_only(self):
        error = json.dumps({"ok": False, "error": {
            "type": "authorization", "code": 99991679, "message": "missing permission",
            "missing_scopes": ["im:resource"], "access_token": "secret-value"}}).encode()
        result = delivery_error(b"", error, 1)
        self.assertIn("99991679", result)
        self.assertIn("im:resource", result)
        self.assertNotIn("secret-value", result)

    def test_stdout_error_works_despite_stderr_notice(self):
        result = delivery_error(b'{"error":{"message":"file too large"}}', b"update available", 1)
        self.assertIn("file too large", result)

    def test_redacts_credentials_and_bounds_plain_errors(self):
        text = safe_error_text('appSecret="private secret" access_token=t-private Authorization: Bearer abcdef')
        for secret in ("private secret", "t-private", "abcdef"):
            self.assertNotIn(secret, text)
        self.assertLessEqual(len(delivery_error(b"", b"x" * 2000, 1)), 1020)

    def test_timeout_and_malformed_response_are_explicit(self):
        self.assertIn("180 秒", delivery_error(b"", b"", -1, timed_out=True))
        self.assertIn("退出码 -1", delivery_error(b"", b"", -1))
        self.assertIn("network unreachable", delivery_error(b"[]", b"network unreachable", 1))
