"""
探索 LOL 盘口数据 - 浏览器深度遍历
"""
import asyncio
import json
import sys
import io
from datetime import datetime
from pathlib import Path

# Fix Windows GBK encoding
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import yaml
from playwright.async_api import async_playwright, TimeoutError


async def main():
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

        # Collect all API responses with full URLs
        api_responses = []

        async def on_response(response):
            try:
                url = response.url
                ct = response.headers.get("content-type", "")
                if "json" in ct and response.ok:
                    body = await response.json()
                    api_responses.append({"url": url, "data": body})
            except Exception:
                pass

        context.on("response", on_response)
        page = await context.new_page()

        # Step 1: Go to esports/gaming page
        print("=" * 60)
        print("Loading /game/gaming ...")
        await page.goto(base_url + "/game/gaming", timeout=30000)
        try:
            await page.wait_for_selector("#__next", timeout=15000)
        except TimeoutError:
            pass
        await asyncio.sleep(5)
        print(f"URL: {page.url}")

        # Step 2: Print page text (LOL relevant)
        text = await page.evaluate("() => document.body.innerText")
        lol_lines = []
        for line in text.split("\n"):
            line = line.strip()
            if line and any(kw in line.lower() for kw in
                           ["lol", "hero", "league", "dota", "cs", "valorant",
                            "overwatch", "rainbow", "star", "honor", "wild",
                            "arena", "fifa", "nba", "pes", "call of",
                            "apex", "fortnite", "rocket", "starcraft",
                            "warcraft", "hearthstone", "pubg", "mobile",
                            "free fire", "genshin", "crossfire"]):
                lol_lines.append(line)

        print(f"\nEsports-relevant text on page:")
        for l in lol_lines[:40]:
            print(f"  {l}")

        # Step 3: Find LOL-specific elements and click
        print("\n--- Looking for LOL elements ---")
        lol_click_targets = await page.evaluate("""
            () => {
                const targets = [];
                const keywords = ['lol', 'LOL', 'LoL', '英雄联盟', 'League'];
                document.querySelectorAll('a, div, span, li, button, img').forEach(el => {
                    const text = el.textContent?.trim() || '';
                    const alt = el.alt || '';
                    const src = el.src || '';
                    const cls = (el.className || '').substring(0, 60);
                    for (const kw of keywords) {
                        if (text.includes(kw) || alt.includes(kw) ||
                            src.includes('lol') || cls.includes('lol')) {
                            targets.push({
                                text: text.substring(0, 60),
                                alt,
                                tag: el.tagName,
                                cls,
                                href: el.href || el.closest('a')?.href || '',
                                src: src.substring(src.lastIndexOf('/') + 1)
                            });
                            break;
                        }
                    }
                });
                return targets;
            }
        """)

        print(f"Found {len(lol_click_targets)} LOL-related elements:")
        for t in lol_click_targets[:30]:
            print(f"  [{t['tag']}] text='{t['text']}' href='{t['href']}' cls='{t['cls']}'")

        # Step 4: Try clicking on LOL elements
        lol_clicked = False
        click_attempts = [
            "text=英雄联盟",
            "text=LOL",
            "text=LoL",
            "[alt*='LOL']",
            "[alt*='英雄联盟']",
            "img[src*='lol']",
            "[class*='lol']",
            "[class*='LOL']",
        ]

        for selector in click_attempts:
            try:
                el = page.locator(selector).first
                if await el.count() > 0:
                    await el.click(timeout=3000)
                    await asyncio.sleep(4)
                    print(f"\nClicked: {selector}")
                    print(f"New URL: {page.url}")
                    lol_clicked = True
                    break
            except Exception:
                continue

        # Step 5: After clicking, capture all API responses
        await asyncio.sleep(3)  # Let APIs finish loading

        # Step 6: Analyze captured APIs
        print(f"\n--- API Analysis ({len(api_responses)} total) ---")

        # Categorize APIs
        odds_related = []
        match_related = []
        game_related = []
        other = []

        for item in api_responses:
            url = item["url"]
            if any(kw in url.lower() for kw in ["odd", "market", "bet", "handicap", "spread"]):
                odds_related.append(item)
            elif any(kw in url.lower() for kw in ["match", "event", "tournament", "league", "competition"]):
                match_related.append(item)
            elif any(kw in url.lower() for kw in ["game", "lol", "esport", "sport"]):
                game_related.append(item)
            else:
                other.append(item)

        print(f"\nOdds/Market APIs: {len(odds_related)}")
        for item in odds_related:
            print(f"  {item['url']}")
            data = item["data"]
            if isinstance(data, dict):
                print(f"    keys: {list(data.keys())[:10]}")

        print(f"\nMatch/Event APIs: {len(match_related)}")
        for item in match_related:
            print(f"  {item['url']}")
            data = item["data"]
            if isinstance(data, dict):
                print(f"    keys: {list(data.keys())[:10]}")

        print(f"\nGame/Esport APIs: {len(game_related)}")
        for item in game_related:
            print(f"  {item['url']}")
            data = item["data"]
            if isinstance(data, dict):
                print(f"    keys: {list(data.keys())[:10]}")

        print(f"\nOther APIs: {len(other)}")

        # Step 7: Print full page text for analysis
        if lol_clicked:
            text = await page.evaluate("() => document.body.innerText")
            print(f"\n--- Full Page Text (after clicking LOL) ---")
            print(text[:3000])

        # Save all API data
        Path("./data").mkdir(exist_ok=True)
        out_path = f"data/lol_discovery_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({
                "page_url": page.url,
                "lol_clicked": lol_clicked,
                "api_responses": api_responses,
            }, f, ensure_ascii=False, indent=2)
        print(f"\nSaved: {out_path}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
