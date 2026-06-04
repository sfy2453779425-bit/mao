"""
Fetch LOL LPL/LCK odds — no credentials, uses browser session only
"""
import asyncio, json, re, sys, io
from datetime import datetime
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
from playwright.async_api import async_playwright

LPL_R = re.compile(r'\b(LPL|lpl|BLG|JDG|TES|WBG|LNG|EDG|RNG|IG\b|FPX|WE\b|OMG|TT\b|NIP|AL\b|RA\b|UP\b|LGD)\b')
LCK_R = re.compile(r'\b(LCK|lck|T1\b|GEN|DK\b|DRX|HLE|KT\b|KDF|BRO|NS\b|FOX|Dplus|Hanwha|FearX)\b')

def log(msg): print(msg, flush=True)

async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir="data/chrome_profile",
            headless=False, channel="chrome",
            viewport={"width":1600,"height":900}, locale="zh-CN",
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        apis = []
        ctx.on("response", lambda r: asyncio.ensure_future(_cap(r, apis)))

        URL = "https://www.st0ad9.vip:8663"
        await page.goto(URL, timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        await asyncio.sleep(3)

        t = await page.evaluate("() => document.body.innerText")
        logged_in = any(kw in t for kw in ["退出","充值","余额","会员"])
        log(f"Logged in: {logged_in}")

        if not logged_in:
            log("Please log in manually in the browser window...")
            log("Waiting for login (checking every 2s, max 5min)...")
            for i in range(150):
                await asyncio.sleep(2)
                try:
                    t2 = await page.evaluate("() => document.body.innerText")
                    # Check if account input disappeared or user info appeared
                    acc_gone = await page.locator('input[placeholder*="账号"]').count() == 0
                    has_user = any(kw in t2 for kw in ["退出","充值","余额","会员"])
                    if acc_gone or has_user:
                        log(f"Login detected! ({i*2}s)")
                        logged_in = True
                        break
                except: pass
            if not logged_in:
                log("Login timeout, continuing anyway...")

        # Navigate to esports
        await page.goto(f"{URL}/game/gaming", timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        await asyncio.sleep(5)

        t = await page.evaluate("() => document.body.innerText")
        log(f"Page: {len(t)} chars")

        btns = page.locator('text=进入游戏')
        n = await btns.count()
        log(f"Venues: {n}")

        lpl_all, lck_all = [], []

        for i in range(n):
            apis.clear()
            idx = i
            name = await btns.nth(idx).evaluate("(el,idx)=>{let n=el.parentElement;for(let j=0;j<6;j++){if(!n)break;let t=n.textContent?.trim();if(t&&t.length>3&&t.length<80)return t.substring(0,60);n=n.parentElement;}return'v'+idx}")

            try:
                async with ctx.expect_page(timeout=15000) as info:
                    await btns.nth(i).click()
                vp = await info.value
                try: await vp.wait_for_load_state("networkidle", timeout=25000)
                except: pass
                await asyncio.sleep(6)
            except: vp = page; await asyncio.sleep(4)

            log(f"\n[{i}] {name} | {vp.url}")

            for sel in ["text=英雄联盟","text=LOL","text=LoL","img[alt*=LOL]","img[alt*=英雄联盟]"]:
                try:
                    el = vp.locator(sel).first
                    if await el.count()>0:
                        await el.click(timeout=5000); await asyncio.sleep(4)
                        log(f"  Clicked: {sel}"); break
                except: continue

            vt = await vp.evaluate("() => document.body.innerText")
            safe = re.sub(r'[^\w]','_',name)[:20]
            await vp.screenshot(path=f"data/v{i}_{safe}.png")

            for line in vt.split("\n"):
                line = line.strip()
                if len(line) < 4: continue
                if LPL_R.search(line): lpl_all.append({"venue":name,"text":line})
                if LCK_R.search(line): lck_all.append({"venue":name,"text":line})

            for api in apis:
                s = json.dumps(api["data"], ensure_ascii=False)
                if LPL_R.search(s): lpl_all.append({"venue":name,"api":api["url"],"data":api["data"]})
                if LCK_R.search(s): lck_all.append({"venue":name,"api":api["url"],"data":api["data"]})

            log(f"  LPL:{sum(1 for x in lpl_all if x['venue']==name)} LCK:{sum(1 for x in lck_all if x['venue']==name)} APIs:{len(apis)}")
            for a in apis: log(f"    {a['url']}")
            if vp != page: await vp.close()

        log(f"\n=== LPL({len(lpl_all)}) LCK({len(lck_all)}) ===")
        for m in lpl_all[:30]: log(f"  [LPL][{m['venue']}] {str(m.get('text') or m.get('api','?'))[:200]}")
        for m in lck_all[:30]: log(f"  [LCK][{m['venue']}] {str(m.get('text') or m.get('api','?'))[:200]}")

        Path("data").mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        json.dump({"lpl":lpl_all,"lck":lck_all}, open(f"data/lpl_lck_{ts}.json","w",encoding="utf-8"), ensure_ascii=False, indent=2)
        log(f"\nSaved: data/lpl_lck_{ts}.json")
        await ctx.close()

async def _cap(resp, lst):
    try:
        if "json" in (resp.headers.get("content-type","")) and resp.ok:
            lst.append({"url":resp.url,"data":await resp.json()})
    except: pass

if __name__ == "__main__":
    asyncio.run(main())
