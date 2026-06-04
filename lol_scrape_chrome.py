"""
直接复用 Chrome 用户数据 — 你本来就登录着，不用重新登录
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


def log(msg):
    print(msg, flush=True)


LPL_TEAMS = [
    "blg","jdg","tes","wbg","lng","edg","rng","ig","fpx","we","omg","tt","nip","al","ra","up","lgd",
    "bilibili","top esports","jd gaming","weibo","lng esports","edward gaming",
    "royal club","invictus","funplus","anyone","rare atom","ultra prime","thunder",
]
LCK_TEAMS = [
    "t1","gen","dk","drx","hle","kt","kdf","bro","ns","fox","dplus","hanwha","fearx",
    "nongshim","kwangdong","kt rolster","ok brion","ok savings","fredit",
]


def classify_match(text: str) -> str | None:
    t = text.lower()
    lpl = sum(1 for s in LPL_TEAMS if s in t)
    lck = sum(1 for s in LCK_TEAMS if s in t)
    if "lpl" in t: lpl += 10
    if "lck" in t: lck += 10
    if lpl > lck and lpl > 0: return "LPL"
    if lck > lpl and lck > 0: return "LCK"
    return None


async def main():
    # 使用你真实的 Chrome 用户数据目录
    chrome_data = Path("C:/Users/lain/AppData/Local/Google/Chrome/User Data")

    log("Launching Chrome with your profile...")
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(chrome_data),
            headless=False,
            channel="chrome",
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
            args=["--disable-blink-features=AutomationControlled"],
        )

        # 反检测
        await context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
        """)

        page = context.pages[0] if context.pages else await context.new_page()

        # 直接去电竞区
        log("Going to /game/gaming ...")
        await page.goto("https://www.st0ad9.vip:8663/game/gaming", timeout=30000)
        try:
            await page.wait_for_selector("#__next", timeout=15000)
        except TimeoutError:
            pass
        await asyncio.sleep(5)

        # 检查登录状态
        text = await page.evaluate("() => document.body.innerText")
        if "退出" in text or "充值" in text:
            log("Logged in! (using your Chrome session)")
        else:
            log("WARNING: Might not be logged in. Continuing anyway...")

        await page.screenshot(path="data/gaming_home.png")
        log("Screenshot: data/gaming_home.png")

        # 找场馆
        enter_btns = page.locator('text=进入游戏')
        count = await enter_btns.count()
        log(f"Venue buttons found: {count}")

        if count == 0:
            log("Page text preview:")
            log(text[:2000])

        all_apis = []
        context.on("response", lambda r: asyncio.ensure_future(_save_api(r, all_apis)))

        # 爬每个场馆
        all_results = []

        for i in range(count):
            btn = enter_btns.nth(i)
            vname = await btn.evaluate("""
                el => {
                    let n = el.parentElement;
                    for (let j=0; j<6; j++) {
                        if (!n) break;
                        let t = n.textContent?.trim();
                        if (t && t.length > 3 && t.length < 60) return t.substring(0, 60);
                        n = n.parentElement;
                    }
                    return 'venue_' + arguments[0];
                }
            """, i)

            log(f"\n[{i}] {vname}")
            all_apis.clear()

            result = {"venue": vname, "lpl": [], "lck": [], "url": "", "apis": []}

            try:
                async with context.expect_page(timeout=15000) as info:
                    await btn.click()
                vp = await info.value
                try:
                    await vp.wait_for_load_state("networkidle", timeout=25000)
                except Exception:
                    pass
                await asyncio.sleep(6)
            except TimeoutError:
                vp = page
                await asyncio.sleep(6)

            result["url"] = vp.url
            log(f"  URL: {vp.url}")

            # 截图
            safe = re.sub(r'[^\w]', '_', vname)[:30]
            await vp.screenshot(path=f"data/v{i}_{safe}.png")

            # 找 LOL
            for lol_sel in [
                "text=英雄联盟", "text=LOL", "text=LoL",
                "img[alt*=LOL]", "img[alt*=英雄联盟]",
            ]:
                try:
                    el = vp.locator(lol_sel).first
                    if await el.count() > 0 and await el.is_visible(timeout=2000):
                        log(f"  Clicking: {lol_sel}")
                        await el.click(timeout=5000)
                        await asyncio.sleep(4)
                        break
                except Exception:
                    continue

            # 提取数据
            vt = await vp.evaluate("() => document.body.innerText")
            log(f"  Text length: {len(vt)}")

            # 搜索 LPL/LCK
            for line in vt.split("\n"):
                line = line.strip()
                if len(line) < 4: continue
                league = classify_match(line)
                if league == "LPL":
                    result["lpl"].append({"text": line})
                elif league == "LCK":
                    result["lck"].append({"text": line})

            # 搜 API
            for api in all_apis:
                api_text = json.dumps(api["data"], ensure_ascii=False)
                league = classify_match(api_text)
                entry = {"api": api["url"], "data_preview": api_text[:3000]}
                if league == "LPL":
                    result["lpl"].append(entry)
                elif league == "LCK":
                    result["lck"].append(entry)

            result["apis"] = [a["url"] for a in all_apis]
            all_results.append(result)

            log(f"  LPL: {len(result['lpl'])}, LCK: {len(result['lck'])}")

            if vp != page:
                await vp.close()

        # ====== 汇总 ======
        log(f"\n{'='*60}")
        log("FINAL RESULTS")

        lpl_all = []
        lck_all = []
        for r in all_results:
            for item in r["lpl"]:
                lpl_all.append({**item, "venue": r["venue"]})
            for item in r["lck"]:
                lck_all.append({**item, "venue": r["venue"]})

        log(f"LPL: {len(lpl_all)} items")
        for m in lpl_all[:15]:
            txt = m.get("text") or m.get("api", "?")
            log(f"  [{m['venue']}] {txt[:150]}")

        log(f"\nLCK: {len(lck_all)} items")
        for m in lck_all[:15]:
            txt = m.get("text") or m.get("api", "?")
            log(f"  [{m['venue']}] {txt[:150]}")

        # 保存
        Path("./data").mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = {"venues": all_results, "lpl": lpl_all, "lck": lck_all}
        out_path = f"data/lpl_lck_{ts}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        log(f"\nSaved: {out_path}")

        log("Close the browser when done.")
        await asyncio.sleep(60)
        await context.close()


async def _save_api(response, api_list):
    try:
        ct = response.headers.get("content-type", "")
        if "json" in ct and response.ok:
            api_list.append({"url": response.url, "data": await response.json()})
    except Exception:
        pass


if __name__ == "__main__":
    asyncio.run(main())
