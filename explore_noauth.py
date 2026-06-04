"""
无需登录 - 探索电竞区 LOL LPL/LCK 盘口 API
"""
import asyncio
import json
import sys
import io
from datetime import datetime
from pathlib import Path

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

        page = await context.new_page()

        # 收集所有 API 响应（async-safe）
        api_data = {}

        async def capture(response):
            try:
                ct = response.headers.get("content-type", "")
                if "json" in ct and response.ok:
                    api_data[response.url] = await response.json()
            except Exception:
                pass

        context.on("response", capture)

        # Step 1: 直接进入 /game/gaming 电竞页
        print("Loading /game/gaming ...")
        api_data.clear()
        await page.goto(base_url + "/game/gaming", timeout=30000)
        try:
            await page.wait_for_selector("#__next", timeout=15000)
        except TimeoutError:
            pass
        await asyncio.sleep(6)

        print(f"URL: {page.url}")
        await page.screenshot(path="data/gaming_full.png", full_page=True)

        # Step 2: 点击第一个 "进入游戏" 按钮
        print("\n--- Clicking '进入游戏' buttons ---")
        enter_btns = page.locator('text=进入游戏')
        count = await enter_btns.count()
        print(f"Found {count} buttons")

        all_venue_data = []

        for i in range(count):
            api_data.clear()

            btn = enter_btns.nth(i)
            # 获取场馆名称
            venue_name = await btn.evaluate("""
                el => {
                    let node = el.parentElement;
                    for (let n=0; n<5; n++) {
                        if (!node) break;
                        let t = node.textContent?.trim();
                        if (t && t.length > 2 && t.length < 50) return t.substring(0, 40);
                        node = node.parentElement;
                    }
                    return 'unknown';
                }
            """)
            print(f"\n  [{i}] {venue_name}")

            try:
                # 点击，可能开新 tab
                async with context.expect_page(timeout=15000) as new_page_info:
                    await btn.click()
                new_page = await new_page_info.value

                await new_page.wait_for_load_state("networkidle", timeout=30000)
                await asyncio.sleep(4)
                print(f"    New tab: {new_page.url}")

                # 在新 tab 中找 LOL
                text = await new_page.evaluate("() => document.body.innerText")

                # 点 LOL tab（如果有）
                for lol_sel in ["text=英雄联盟", "text=LOL", "text=LoL"]:
                    try:
                        el = new_page.locator(lol_sel).first
                        if await el.count() > 0:
                            print(f"    Clicking: {lol_sel}")
                            await el.click()
                            await asyncio.sleep(4)
                            text = await new_page.evaluate("() => document.body.innerText")
                            break
                    except Exception:
                        continue

                # 截图
                safe = venue_name.strip()[:20].replace("/", "_").replace(" ", "_")
                await new_page.screenshot(path=f"data/venue_{i}_{safe}.png")

                venue_data = {
                    "venue_index": i,
                    "venue_name": venue_name,
                    "url": new_page.url,
                    "page_text": text[:5000],
                    "apis": {url: data for url, data in api_data.items()},
                }
                all_venue_data.append(venue_data)

                print(f"    Text length: {len(text)}, APIs: {len(api_data)}")
                print(f"    Text preview: {text[:500]}")

                await new_page.close()
            except TimeoutError:
                print(f"    No new tab (might be iframe or same-page)")
                await asyncio.sleep(4)
                text = await page.evaluate("() => document.body.innerText")
                venue_data = {
                    "venue_index": i,
                    "venue_name": venue_name,
                    "url": page.url,
                    "page_text": text[:5000],
                    "apis": {url: data for url, data in api_data.items()},
                }
                all_venue_data.append(venue_data)

        # Step 3: 总结分析
        print(f"\n{'='*60}")
        print("ANALYSIS")

        # 在所有数据中搜索 LPL/LCK
        lpl_matches = []
        lck_matches = []

        lpl_teams = ["blg","jdg","tes","wbg","lng","edg","rng","ig","fpx","we","omg","tt","nip","al","ra","up","lgd"]
        lck_teams = ["t1","gen","dk","drx","hle","kt","kdf","bro","ns","fox","dplus","hanwha","fearx"]

        for vd in all_venue_data:
            text_lower = vd["page_text"].lower()
            for team in lpl_teams:
                if team in text_lower:
                    lpl_matches.append({"venue": vd["venue_name"], "team": team, "source": "page_text"})
            for team in lck_teams:
                if team in text_lower:
                    lck_matches.append({"venue": vd["venue_name"], "team": team, "source": "page_text"})

            # 也在 API 数据中搜索
            for url, data in vd.get("apis", {}).items():
                data_str = json.dumps(data).lower()
                for team in lpl_teams:
                    if team in data_str:
                        lpl_matches.append({"venue": vd["venue_name"], "team": team, "api": url})
                for team in lck_teams:
                    if team in data_str:
                        lck_matches.append({"venue": vd["venue_name"], "team": team, "api": url})

        print(f"\nLPL teams found: {len(set(m['team'] for m in lpl_matches))}")
        for m in lpl_matches[:20]:
            print(f"  [{m.get('venue','?')}] {m['team']} via {m.get('source', m.get('api','?'))}")

        print(f"\nLCK teams found: {len(set(m['team'] for m in lck_matches))}")
        for m in lck_matches[:20]:
            print(f"  [{m.get('venue','?')}] {m['team']} via {m.get('source', m.get('api','?'))}")

        # 保存
        Path("./data").mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = f"data/explore_noauth_{ts}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({
                "venues": all_venue_data,
                "lpl_matches": lpl_matches,
                "lck_matches": lck_matches,
            }, f, ensure_ascii=False, indent=2)
        print(f"\nSaved: {out_path}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
