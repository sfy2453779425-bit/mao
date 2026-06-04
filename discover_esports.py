"""
探索电竞区 - 发现 LOL 盘口数据的 API 和页面结构
"""
import asyncio
import json
import re
from datetime import datetime
from pathlib import Path

import yaml
from playwright.async_api import async_playwright


async def discover():
    with open("config.yaml", "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    base_url = config["base_url"].rstrip("/")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=config["anti_detect"]["user_agent"],
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
        )

        # 收集所有网络请求 URL（用于发现 API 模式）
        all_urls = set()
        api_responses = {}

        def capture_all(response):
            url = response.url
            all_urls.add(url)
            try:
                ct = response.headers.get("content-type", "")
                if "json" in ct and response.ok:
                    api_responses[url] = response.json()
            except Exception:
                pass

        context.on("response", capture_all)

        page = await context.new_page()

        # Step 1: 打开首页
        print("=" * 60)
        print("Step 1: Loading homepage...")
        await page.goto(base_url, timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        await asyncio.sleep(3)

        # Step 2: 点击电竞导航
        print("Step 2: Navigating to esports...")
        try:
            esports_link = page.locator("text=电竞").first
            if await esports_link.is_visible():
                await esports_link.click()
                await asyncio.sleep(5)
                print(f"  Current URL after click: {page.url}")
        except Exception as e:
            print(f"  Click failed: {e}")

        # Step 3: 尝试常见电竞 URL
        esports_paths = [
            "/esports", "/esport", "/game/esports",
            "/game?type=esports", "/sport?type=lol",
            "/match", "/odds", "/games/esports",
            "/live/esports", "/esports/lol",
            "/game/lol", "/sport/lol",
        ]
        esports_urls = []
        for path in esports_paths:
            full_url = base_url + path
            try:
                resp = await context.request.get(full_url, timeout=8000)
                if resp.ok:
                    esports_urls.append(full_url)
                    print(f"  Found: {full_url} (status={resp.status})")
            except Exception:
                pass

        # Step 4: 尝试访问电竞里 LOL 相关的子页面
        print("\nStep 3: Searching for LOL content...")
        lol_keywords = ["lol", "league", "英雄联盟", "LOL", "League of Legends"]

        # 在页面中搜索 LOL 相关内容
        page_content = await page.content()
        page_text = await page.evaluate("() => document.body.innerText")

        lol_links = await page.evaluate("""
            () => {
                const links = [];
                document.querySelectorAll('a').forEach(a => {
                    const text = (a.textContent || '').toLowerCase();
                    const href = a.href || '';
                    if (text.includes('lol') || text.includes('英雄联盟') ||
                        text.includes('league') || href.includes('lol') ||
                        href.includes('league')) {
                        links.push({text: a.textContent.trim(), href});
                    }
                });
                return links;
            }
        """)

        print(f"  LOL-related links on page: {len(lol_links)}")
        for link in lol_links[:20]:
            print(f"    [{link['text']}] -> {link['href']}")

        # Step 5: 分析收集到的 API
        print(f"\nStep 4: API endpoints discovered ({len(all_urls)} total URLs)")

        # 筛选可能与电竞/盘口/比赛相关的 API
        interesting_patterns = [
            r".*/(match|game|sport|esport|odd|market|event|tournament|league|lol|competition).*",
            r".*/api/.*(match|game|odd|market|event|sport|esport|tournament).*",
            r".*/api/.*(list|query|search|find).*",
        ]

        interesting_apis = []
        for url in sorted(all_urls):
            for pattern in interesting_patterns:
                if re.match(pattern, url, re.IGNORECASE):
                    interesting_apis.append(url)
                    break

        print(f"  Interesting APIs (potential odds/match data): {len(interesting_apis)}")
        for api in interesting_apis:
            print(f"    {api}")

        # Step 6: 点击电竞后页面上所有可点击的元素
        print("\nStep 5: Exploring esports sub-navigation...")
        try:
            all_nav_items = await page.evaluate("""
                () => {
                    const items = [];
                    document.querySelectorAll('a, button, [role="tab"], [class*="nav"], [class*="tab"], [class*="menu"] li, [class*="item"]').forEach(el => {
                        const text = el.textContent?.trim();
                        if (text && text.length < 30) {
                            items.push({
                                tag: el.tagName,
                                text: text,
                                className: el.className?.substring(0, 80),
                                href: el.href || ''
                            });
                        }
                    });
                    return items;
                }
            """)
            seen = set()
            for item in all_nav_items:
                key = item["text"]
                if key not in seen:
                    seen.add(key)
                    if any(kw in item["text"].lower() for kw in ["lol", "英雄联盟", "联赛", "比赛", "盘口", "电竞", "游戏", "体育"] + lol_keywords):
                        print(f"  [{item['tag']}] {item['text']}")
                        if item["href"]:
                            print(f"    -> {item['href']}")
        except Exception as e:
            print(f"  Error: {e}")

        # Step 7: 保存所有发现
        output = {
            "discovery_time": datetime.now().isoformat(),
            "base_url": base_url,
            "esports_page_url": page.url,
            "lol_links": lol_links,
            "interesting_apis": interesting_apis,
            "api_sample_keys": {},
        }

        # 对每个 API 响应，只保存 key 结构
        for url, data in api_responses.items():
            if isinstance(data, dict):
                output["api_sample_keys"][url] = list(data.keys())[:10]

        Path("./data").mkdir(exist_ok=True)
        out_path = f"data/discovery_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(output, f, ensure_ascii=False, indent=2)
        print(f"\nDiscovery data saved to: {out_path}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(discover())
