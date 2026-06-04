"""
Direct scrape — 用已保存的 Chrome profile，直接爬 LPL/LCK
"""
import asyncio, json, re, sys, io
from datetime import datetime
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
from playwright.async_api import async_playwright

LPL = re.compile(r'\b(LPL|lpl|BLG|JDG|TES|WBG|LNG|EDG|RNG|IG\b|FPX|WE\b|OMG|TT\b|NIP|AL\b|RA\b|UP\b|LGD|Bilibili|Top\s*Esports|JD\s*Gaming|Weibo|Invictus|FunPlus)\b')
LCK = re.compile(r'\b(LCK|lck|T1\b|GEN|DK\b|DRX|HLE|KT\b|KDF|BRO|NS\b|FOX|Dplus|Hanwha|FearX|Nongshim|Kwangdong|OK\s*Brion)\b')

def log(msg): print(msg, flush=True)

async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir="data/chrome_profile",
            headless=True,
            channel="chrome",
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            args=["--disable-blink-features=AutomationControlled","--no-sandbox"],
        )

        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        apis = []
        ctx.on("response", lambda r: asyncio.ensure_future(_cap(r, apis)))

        base = "https://www.st0ad9.vip:8663"

        # Go straight to esports
        log("-> /game/gaming")
        await page.goto(f"{base}/game/gaming", timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        await asyncio.sleep(5)

        # Check login
        t = await page.evaluate("() => document.body.innerText")
        log(f"Logged in: {any(kw in t for kw in ['退出','充值','提现','余额','会员'])}")
        await page.screenshot(path="data/qs_gaming.png")
        log(f"Screenshot saved. Page: {len(t)} chars")

        btns = page.locator('text=进入游戏')
        n = await btns.count()
        log(f"Venue buttons: {n}")

        if n == 0:
            log(f"Page text (first 1500):")
            log(t[:1500])

        all_lpl, all_lck = [], []

        for i in range(n):
            apis.clear()
            name = await btns.nth(i).evaluate("el=>{let n=el.parentElement;for(let j=0;j<6;j++){if(!n)break;let t=n.textContent?.trim();if(t&&t.length>3&&t.length<80)return t.substring(0,60);n=n.parentElement;}return'v'+i}")
            log(f"\n[{i}] {name}")

            try:
                async with ctx.expect_page(timeout=15000) as info:
                    await btns.nth(i).click()
                vp = await info.value
                try: await vp.wait_for_load_state("networkidle", timeout=30000)
                except: pass
                await asyncio.sleep(6)
            except Exception as e:
                log(f"  New tab error: {e}")
                vp = page; await asyncio.sleep(4)

            log(f"  URL: {vp.url}")

            # Click LOL
            for sel in ["text=英雄联盟","text=LOL","text=LoL","text=League of Legends",
                        "img[alt*=LOL]","img[alt*=英雄联盟]","[title*=LOL]","[title*=英雄联盟]"]:
                try:
                    el = vp.locator(sel).first
                    if await el.count()>0:
                        await el.click(timeout=5000)
                        await asyncio.sleep(4)
                        log(f"  Clicked: {sel}")
                        break
                except: continue

            vt = await vp.evaluate("() => document.body.innerText")
            safe = re.sub(r'[^\w]','_',name)[:20]
            await vp.screenshot(path=f"data/qs_v{i}_{safe}.png")
            log(f"  Page text: {len(vt)} chars")

            # Search for LPL/LCK in page text AND API data
            for line in vt.split("\n"):
                line = line.strip()
                if len(line)<4: continue
                if LPL.search(line): all_lpl.append({"venue":name,"text":line})
                if LCK.search(line): all_lck.append({"venue":name,"text":line})

            for api in apis:
                s = json.dumps(api["data"], ensure_ascii=False)
                if LPL.search(s): all_lpl.append({"venue":name,"api":api["url"],"data":api["data"]})
                if LCK.search(s): all_lck.append({"venue":name,"api":api["url"],"data":api["data"]})

            log(f"  LPL found: {sum(1 for x in all_lpl if x['venue']==name)}")
            log(f"  LCK found: {sum(1 for x in all_lck if x['venue']==name)}")
            log(f"  APIs captured: {len(apis)}")
            for a in apis:
                log(f"    {a['url']}")

            if vp != page: await vp.close()

        # Summary & Save
        log(f"\n=== RESULTS ===")
        log(f"LPL: {len(all_lpl)} items")
        for m in all_lpl[:30]:
            txt = m.get("text") or m.get("api","?")
            log(f"  [{m['venue']}] {txt[:200]}")
        log(f"LCK: {len(all_lck)} items")
        for m in all_lck[:30]:
            txt = m.get("text") or m.get("api","?")
            log(f"  [{m['venue']}] {txt[:200]}")

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = {"lpl":all_lpl,"lck":all_lck}
        Path("data").mkdir(exist_ok=True)
        with open(f"data/lpl_lck_{ts}.json","w",encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        log(f"\nSaved: data/lpl_lck_{ts}.json")
        await ctx.close()

async def _cap(resp, lst):
    try:
        if "json" in (resp.headers.get("content-type","")) and resp.ok:
            lst.append({"url":resp.url,"data":await resp.json()})
    except: pass

if __name__ == "__main__":
    asyncio.run(main())
