import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from refresh_login import chrome_time_to_unix, host_matches, profile_export_url, same_site_from_chrome


class RefreshLoginProfileExportTests(unittest.TestCase):
    def test_chrome_zero_time_is_session_cookie(self):
        self.assertEqual(chrome_time_to_unix(0), -1)

    def test_chrome_epoch_converts_to_unix_seconds(self):
        self.assertEqual(chrome_time_to_unix(11644473600000000), 0)

    def test_same_site_values_match_playwright_names(self):
        self.assertEqual(same_site_from_chrome(1), "Lax")
        self.assertEqual(same_site_from_chrome(2), "Strict")
        self.assertEqual(same_site_from_chrome(3), "None")
        self.assertEqual(same_site_from_chrome(-1), "")

    def test_host_filter_matches_parent_domains(self):
        self.assertTrue(host_matches(".1sgi2o.vip", {"1sgi2o.vip"}))
        self.assertTrue(host_matches("www.1sgi2o.vip", {"1sgi2o.vip"}))
        self.assertFalse(host_matches(".example.com", {"1sgi2o.vip"}))

    def test_profile_export_prefers_cached_business_domain(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "resolved_entry.json"
            path.write_text('{"base_url":"https://business.example"}', encoding="utf-8")
            self.assertEqual(
                "https://business.example",
                profile_export_url("https://www.ky-sport.com/", "https://www.ky-sport.com/", path),
            )


if __name__ == "__main__":
    unittest.main()
