"""
第二步：LOL LPL/LCK 盘口爬虫
加载已保存的 Cookie（无需重新登录），爬取 3 个电竞场馆的 LOL 盘口

用法:
    python lol_odds_scraper.py
    (需要先运行 login_save.py 保存 Cookie)
"""
import asyncio
import json
import re
import sys
import io
from datetime import datetime
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from playwright.async_api import async_playwright, TimeoutError

# LPL / LCK 识别关键词
LPL_SIGNALS = [
    "lpl", "英雄联盟职业联赛", "lpl spring", "lpl summer",
    "blg", "jdg", "tes", "wbg", "lng", "edg", "rng", "ig ",
    "fpx", "team we", "omg", "thunder talk", "nip", "anyone",
    "rare atom", "ultra prime", "funplus", "invictus", "top esports",
    "bilibili gaming", "jd gaming", "weibo gaming", "edward gaming",
    "royal club", "lgd gaming",
]
LCK_SIGNALS = [
    "lck", "lck spring", "lck summer", "韩国冠军联赛",
    "t1", "gen.g", "dplus", "drx", "hanwha", "hle",
    "kt rolster", "kwangdong", "kdf", "fearx", "bro ",
    "nongshim", "ok brion", "ok savings", "fredit",
]

LOL_LEAGUES = {
    "LPL": LPL_SIGNALS,
    "LCK": LCK_SIGNALS,
}


def classify_match(text: str) -> str | None:
    """返回 LPL / LCK / None"""
    t = text.lower()
    scores = {}
    for league, signals in LOL_LEAGUES.items():
        scores[league] = sum(1 for s in signals if s in t)
    if scores["LPL"] == 0 and scores["LCK"] == 0:
        return None
    return "LPL" if scores["LPL"] >= scores["LCK"] else "LCK"


def extract_matches_from_text(text: str) -> list[dict]:
    """从文本中提取比赛对阵"""
    matches = []
    # 模式: TeamA vs TeamB 或 TeamA VS TeamB
    vs_pattern = re.findall(
        r'([A-Za-z0-9\s&\'\.\-]+?)\s+(?:vs\.?|VS\.?|Vs\.?)\s+([A-Za-z0-9\s&\'\.\-]+?)(?:\s|$|\n)',
        text, re.IGNORECASE
    )
    for a, b in vs_pattern:
        a, b = a.strip(), b.strip()
        if len(a) > 2 and len(b) > 2 and len(a) < 40 and len(b) < 40:
            combined = f"{a} vs {b}"
            league = classify_match(combined)
            if league:
                matches.append({"team1": a, "team2": b, "league": league, "match_str": combined})
    return matches


def extract_odds_from_text(text: str) -> list[dict]:
    """从文本中提取赔率/盘口数据"""
    odds = []
    # 找类似 "1.85" 或 "0.95" 的赔率数字
    prices = re.findall(r'\b(\d+\.\d{2})\b', text)
    if prices:
        odds.append({"prices": prices, "count": len(prices)})
    # 找盘口 " +1.5 " "-0.5 " " 2.5 " 等
    handicaps = re.findall(r'([+-]?\d+\.?\d*)\s*', text)
    odds.append({"handicaps": handicaps[:20]})
    return odds


async def scrape_venue(context, page, btn_index: int) -> dict:
    """点击一个场馆的进入游戏，抓取 LOL LPL/LCK 数据"""
    result = {"venue_index": btn_index, "lpl": [], "lck": [], "url": "", "apis": []}

    enter_btns = page.locator('text=进入游戏')
    if btn_index >= await enter_btns.count():
        result["error"] = "button not found"
        return result

    btn = enter_btns.nth(btn_index)
    venue_name = await btn.evaluate("""
        el => {
            let node = el.parentElement;
            for (let i=0; i<5; i++) {
                if (!node) break;
                let t = node.textContent?.trim();
                if (t && t.length > 3 && t.length < 50) return t.substring(0, 50);
                node = node.parentElement;
            }
            return 'unknown';
        }
    """)
    result["venue_name"] = venue_name
    print(f"\n  [{btn_index}] {venue_name}")

    # 收集 API
    apis = []
    def on_resp(response):
        try:
            ct = response.headers.get("content-type", "")
            if "json" in ct and response.ok:
                apis.append({"url": response.url, "data": response.json()})
        except Exception:
            pass

    context.on("response", on_resp)

    try:
        async with context.expect_page(timeout=15000) as info:
            await btn.click()
        vp = await info.value
        try:
            await vp.wait_for_load_state("networkidle", timeout=25000)
        except Exception:
            pass
        await asyncio.sleep(5)
    except TimeoutError:
        vp = page
        await asyncio.sleep(5)

    result["url"] = vp.url
    print(f"    URL: {vp.url}")

    # 找 LOL
    for lol_sel in [
        "text=英雄联盟", "text=LOL", "text=LoL", "text=League of Legends",
        "[title*=英雄联盟]", "[title*=LOL]", "img[alt*=LOL]", "img[alt*=英雄联盟]",
    ]:
        try:
            el = vp.locator(lol_sel).first
            if await el.count() > 0 and await el.is_visible(timeout=2000):
                await el.click(timeout=5000)
                await asyncio.sleep(4)
                print(f"    Clicked: {lol_sel}")
                break
        except Exception:
            continue

    # 提取数据
    text = await vp.evaluate("() => document.body.innerText")

    # 截图
    safe = venue_name[:20].strip().replace("/", "_").replace(" ", "_").replace("\n", "")
    await vp.screenshot(path=f"data/v_{btn_index}_{safe}.png")

    # 搜索 LPL/LCK 比赛
    matches = extract_matches_from_text(text)
    odds = extract_odds_from_text(text)

    # 也按行搜索
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    for line in lines:
        league = classify_match(line)
        if league == "LPL":
            result["lpl"].append({"text": line, "odds_nearby": []})
        elif league == "LCK":
            result["lck"].append({"text": line, "odds_nearby": []})

    # 在 API 响应中搜索
    for api_item in apis:
        api_text = json.dumps(api_item["data"], ensure_ascii=False)
        league = classify_match(api_text)
        entry = {"api_url": api_item["url"], "data": api_item["data"]}
        if league == "LPL":
            result["lpl"].append(entry)
        elif league == "LCK":
            result["lck"].append(entry)

    result["apis"] = [a["url"] for a in apis]
    result["matches_found"] = matches
    result["odds_found"] = odds
    result["page_text_preview"] = text[:3000]

    if vp != page:
        await vp.close()

    context.remove_listener(on_resp)
    return result


async def main():
    # 加载 cookie
    cookie_path = Path("data/cookies.json")
    if not cookie_path.exists():
        print("ERROR: No saved cookies. Run login_save.py first!")
        print("  $env:SCRAPER_USER='xxx'; $env:SCRAPER_PASS='xxx'")
        print("  python login_save.py")
        return

    with open(cookie_path, "r", encoding="utf-8") as f:
        saved_cookies = json.load(f)
    print(f"Loaded {len(saved_cookies)} cookies")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
        )
        await context.add_cookies(saved_cookies)

        # 反检测
        await context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => false });
            window.chrome = { runtime: {} };
        """)

        page = await context.new_page()

        # 验证登录状态
        print("Checking login status...")
        await page.goto("https://www.st0ad9.vip:8663", timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        await asyncio.sleep(3)
        text = await page.evaluate("() => document.body.innerText")
        logged_in = "退出" in text or "充值" in text or "提现" in text
        print(f"  Logged in: {logged_in}")
        if not logged_in:
            print("  Cookie expired, re-run login_save.py")

        # 进入电竞区
        print("\nNavigating to /game/gaming ...")
        await page.goto("https://www.st0ad9.vip:8663/game/gaming", timeout=30000)
        await asyncio.sleep(5)
        await page.screenshot(path="data/gaming_landing.png")

        # 找场馆
        enter_btns = page.locator('text=进入游戏')
        venue_count = await enter_btns.count()
        print(f"Venue buttons: {venue_count}")

        # 爬取
        all_results = []
        for i in range(venue_count):
            result = await scrape_venue(context, page, i)
            all_results.append(result)
            print(f"    LPL items: {len(result['lpl'])}, LCK items: {len(result['lck'])}")

        # 汇总
        lpl_total = sum(len(r["lpl"]) for r in all_results)
        lck_total = sum(len(r["lck"]) for r in all_results)
        print(f"\n{'='*60}")
        print(f"SUMMARY: LPL={lpl_total} items, LCK={lck_total} items")

        for r in all_results:
            print(f"\n  Venue: {r.get('venue_name', '?')}")
            print(f"  URL: {r['url']}")
            for m in r.get("matches_found", []):
                print(f"    [{m['league']}] {m['match_str']}")
            for item in r["lpl"]:
                txt = item.get("text") or item.get("api_url", "")
                print(f"    [LPL] {txt[:150]}")
            for item in r["lck"]:
                txt = item.get("text") or item.get("api_url", "")
                print(f"    [LCK] {txt[:150]}")

        Path("./data").mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = f"data/lpl_lck_{ts}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(all_results, f, ensure_ascii=False, indent=2)
        print(f"\nSaved: {out_path}")

        await asyncio.sleep(30)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
