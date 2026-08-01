import unittest
from unittest.mock import AsyncMock, patch

import fetch_full_odds


class FakeDirectBrowser:
    def __init__(self):
        self.context = object()
        self.new_context_kwargs = None
        self.closed = False

    async def new_context(self, **kwargs):
        self.new_context_kwargs = kwargs
        return self.context

    async def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, browser):
        self.browser = browser
        self.launch_kwargs = None

    async def launch(self, **kwargs):
        self.launch_kwargs = kwargs
        return self.browser


class FakePlaywright:
    def __init__(self):
        self.direct_browser = FakeDirectBrowser()
        self.chromium = FakeChromium(self.direct_browser)


class ImdjRouteFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_proxy_failure_retries_imdj_without_proxy(self):
        playwright = FakePlaywright()
        proxy_context = object()
        platform = {"code": "IMDJ", "name": "电竞牛", "engine": "imdj"}
        direct_result = {"code": "IMDJ", "matches": {"1": {}}}

        scrape = AsyncMock(side_effect=[RuntimeError("HTTP 403"), direct_result])
        with patch("fetch_full_odds.scrape_imdj_platform", new=scrape):
            result = await fetch_full_odds.scrape_imdj_with_route_fallback(
                playwright,
                proxy_context,
                platform,
                [{"url": "launch"}],
                keep_all_markets=False,
                proxy_config={"server": "http://127.0.0.1:7897"},
            )

        self.assertEqual("direct", result["route"])
        self.assertEqual(["HTTP 403"], result["fallback_errors"])
        self.assertEqual(2, scrape.await_count)
        self.assertIs(proxy_context, scrape.await_args_list[0].args[0])
        self.assertIs(playwright.direct_browser.context, scrape.await_args_list[1].args[0])
        self.assertEqual(
            {"channel": "chrome", "headless": True},
            playwright.chromium.launch_kwargs,
        )
        self.assertEqual("zh-CN", playwright.direct_browser.new_context_kwargs["locale"])
        self.assertTrue(playwright.direct_browser.closed)

    async def test_without_proxy_preserves_imdj_failure(self):
        playwright = FakePlaywright()
        scrape = AsyncMock(side_effect=RuntimeError("index request missing"))

        with patch("fetch_full_odds.scrape_imdj_platform", new=scrape):
            with self.assertRaisesRegex(RuntimeError, "index request missing"):
                await fetch_full_odds.scrape_imdj_with_route_fallback(
                    playwright,
                    object(),
                    {"code": "IMDJ"},
                    [],
                    keep_all_markets=False,
                    proxy_config=None,
                )

        self.assertIsNone(playwright.chromium.launch_kwargs)
        self.assertFalse(playwright.direct_browser.closed)


class LeagueFilterTests(unittest.TestCase):
    def test_lck_challengers_is_not_classified_as_lck(self):
        self.assertIsNone(fetch_full_odds.classify_text("LCK CL 2026"))
        self.assertIsNone(fetch_full_odds.classify_text("LCKCL 2026"))
        self.assertIsNone(fetch_full_odds.classify_text("LCK Challengers League"))

    def test_main_lck_is_still_classified(self):
        self.assertEqual("LCK", fetch_full_odds.classify_text("LCK 2026 Rounds 3-4"))


if __name__ == "__main__":
    unittest.main()
