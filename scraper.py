"""
SPA 爬虫模块 - 支持浏览器渲染 + API 直连两种模式
"""
import asyncio
import json
import logging
import random
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import yaml
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

logger = logging.getLogger(__name__)


class SpaScraper:
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = yaml.safe_load(f)

        self.base_url = self.config["base_url"].rstrip("/")
        self.output_dir = Path(self.config["output"]["data_dir"])
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.results = []
        self.network_data = []

    def _build_url(self, path: str) -> str:
        return urljoin(self.base_url, path)

    async def _random_delay(self):
        cfg = self.config["anti_detect"]["random_delay"]
        delay = random.uniform(cfg["min_seconds"], cfg["max_seconds"])
        await asyncio.sleep(delay)

    async def _setup_browser(self):
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(
            headless=self.config["request"]["headless"]
        )
        self.context = await self.browser.new_context(
            user_agent=self.config["anti_detect"]["user_agent"],
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
        )
        self.network_data = []
        self.context.on("response", self._capture_response)

    async def _capture_response(self, response):
        """捕获所有 JSON API 响应"""
        try:
            url = response.url
            content_type = response.headers.get("content-type", "")
            if "json" in content_type and response.ok:
                body = await response.json()
                self.network_data.append({
                    "url": url,
                    "status": response.status,
                    "data": body,
                })
        except Exception:
            pass

    async def _extract_next_data(self, page):
        try:
            return await page.evaluate("() => window.__NEXT_DATA__")
        except Exception:
            return None

    async def scrape_page(self, path: str) -> dict:
        """浏览器渲染模式 - 爬取完整页面"""
        url = self._build_url(path)
        retry_cfg = self.config.get("retry", {"max_retries": 2, "retry_delay": 5})
        page = None
        self.network_data = []

        for attempt in range(retry_cfg.get("max_retries", 2) + 1):
            try:
                page = await self.context.new_page()
                logger.info(f"Loading: {url} (attempt {attempt+1})")

                await page.goto(url, timeout=self.config["request"]["timeout_seconds"] * 1000)

                try:
                    await page.wait_for_selector(self.config["request"]["wait_selector"], timeout=15000)
                except PlaywrightTimeout:
                    logger.warning("Wait selector timeout, extracting available content")

                await asyncio.sleep(self.config["request"]["wait_extra_seconds"])
                await self._random_delay()

                # 截图
                screenshot_path = None
                if self.config["output"]["save_screenshot"]:
                    safe_path = path.replace("/", "_").strip("_")
                    screenshot_path = str(self.output_dir / f"screenshot_{safe_path}.png")
                    await page.screenshot(path=screenshot_path, full_page=True)

                next_data = await self._extract_next_data(page)

                # 提取签到相关的 DOM 数据
                sign_data = await self._extract_sign_data(page)

                # 按路径分类 API 响应
                apis = {}
                for item in self.network_data:
                    api_path = item["url"].replace(self.base_url, "")
                    apis[api_path] = item["data"]

                record = {
                    "url": url,
                    "path": path,
                    "scraped_at": datetime.now().isoformat(),
                    "next_data_props": next_data.get("props", {}) if next_data else {},
                    "sign_data": sign_data,
                    "api_responses": apis,
                    "screenshot": screenshot_path,
                }

                logger.info(f"Scraped: {url} ({len(apis)} APIs captured)")
                return record

            except Exception as e:
                logger.error(f"Failed ({url}): {e}")
                if attempt < retry_cfg.get("max_retries", 2):
                    await asyncio.sleep(retry_cfg.get("retry_delay", 5))
                else:
                    return {"url": url, "path": path, "error": str(e), "scraped_at": datetime.now().isoformat()}
            finally:
                if page:
                    await page.close()

    async def _extract_sign_data(self, page) -> dict:
        """提取签到活动的结构化数据"""
        try:
            text = await page.evaluate("() => document.body.innerText")
            lines = [l.strip() for l in text.split("\n") if l.strip()]

            # 提取金额数据
            amounts = []
            for line in lines:
                line = line.strip()
                if line.startswith(("¥", "$")) or line.startswith("￥"):
                    amounts.append(line)
                elif line in ("大奖", "待领取", "领取", "已领取"):
                    amounts.append(line)

            return {
                "full_text": text,
                "line_count": len(lines),
                "amounts": amounts,
            }
        except Exception as e:
            return {"error": str(e)}

    async def scrape_all(self) -> list[dict]:
        await self._setup_browser()
        try:
            for path in self.config["target_paths"]:
                record = await self.scrape_page(path)
                self.results.append(record)
        finally:
            await self.browser.close()
            await self.playwright.stop()
        return self.results

    async def api_only_scrape(self) -> list[dict]:
        """
        API 直连模式 - 先浏览器加载一次获取 token 和 API 列表，
        然后直接用 HTTP 请求调用 API（更快更稳定）
        """
        import httpx

        await self._setup_browser()
        try:
            for path in self.config["target_paths"]:
                # 第一次用浏览器获取 wm token 和 API 端点
                record = await self.scrape_page(path)
                self.results.append(record)

                if "error" in record:
                    continue

                # 用获取到的 API 路径直接请求
                api_results = {}
                api_paths = list(record.get("api_responses", {}).keys())

                async with httpx.AsyncClient(timeout=15.0) as client:
                    for api_path in api_paths:
                        try:
                            resp = await client.get(
                                urljoin(self.base_url, api_path),
                                headers={
                                    "User-Agent": self.config["anti_detect"]["user_agent"],
                                    "Accept": "application/json",
                                },
                            )
                            if resp.status_code == 200:
                                api_results[api_path] = resp.json()
                        except Exception as e:
                            logger.error(f"API call failed {api_path}: {e}")

                record["api_direct"] = api_results
                logger.info(f"API mode: {len(api_results)} endpoints called directly")

        finally:
            await self.browser.close()
            await self.playwright.stop()
        return self.results

    def run(self) -> list[dict]:
        return asyncio.run(self.scrape_all())

    def run_api_mode(self) -> list[dict]:
        return asyncio.run(self.api_only_scrape())
