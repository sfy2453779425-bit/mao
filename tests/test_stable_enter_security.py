import json
import unittest

from stable_enter import looks_geo_blocked_text, redact_debug_value, redact_sensitive_url


class StableEntrySecurityTests(unittest.TestCase):
    def test_access_restricted_page_is_geo_blocked(self):
        text = "访问限制 ACCESS RESTRICTED 您所在的地区已被禁止访问我们的网站"
        self.assertTrue(looks_geo_blocked_text(text))

    def test_geo_block_detection_is_case_insensitive(self):
        self.assertTrue(looks_geo_blocked_text("access denied by apeiro8"))

    def test_debug_redaction_removes_nested_credentials(self):
        payload = {
            "url": "https://example.test/launch?Token=secret-token&lang=zh",
            "headers": {"Authorization": "Bearer secret", "Accept": "application/json"},
            "data": {"api_uuid": "secret-uuid"},
        }
        encoded = json.dumps(redact_debug_value(payload))
        self.assertNotIn("secret-token", encoded)
        self.assertNotIn("Bearer secret", encoded)
        self.assertNotIn("secret-uuid", encoded)
        self.assertIn("application/json", encoded)

    def test_non_sensitive_query_values_are_preserved(self):
        redacted = redact_sensitive_url("https://example.test/path?lang=zh&token=secret")
        self.assertIn("lang=zh", redacted)
        self.assertNotIn("secret", redacted)


if __name__ == "__main__":
    unittest.main()
