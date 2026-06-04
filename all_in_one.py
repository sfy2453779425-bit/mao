"""LPL/LCK 完整盘口爬虫"""
import asyncio, json, re, sys, io
from datetime import datetime
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
from playwright.async_api import async_playwright
def log(msg): print(msg, flush=True)

LPL_R = re.compile(r'\b(LPL|lpl|BLG|JDG|TES|WBG|LNG|EDG|RNG|IG\b|FPX|WE\b|OMG|TT\b|NIP|AL\b|RA\b|UP\b|LGD)\b')
LCK_R = re.compile(r'\b(LCK|lck|T1\b|GEN|DK\b|DRX|HLE|KT\b|KDF|BRO|NS\b|FOX|Dplus|Hanwha|FearX)\b')

async def cap(r, lst):
    try:
        if "json" in (r.headers.get("content-type","")) and r.ok:
            lst.append({"url":r.url,"data":await r.json()})
    except: pass

async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir="data/chrome_prof2", headless=False, channel="chrome",
            viewport={"width":1920,"height":1080}, locale="zh-CN",
            args=["--disable-blink-features=AutomationControlled",
                  "--disable-features=IsolateOrigins,site-per-process"],
        )
        await ctx.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
            Object.defineProperty(navigator, 'plugins', { get: () => [1,2,3,4,5] });
            Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN','zh','en'] });
        """)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        URL = "https://www.st0ad9.vip:8663"
        await page.goto(URL, timeout=30000, wait_until="domcontentloaded")
        await page.wait_for_selector("#__next", timeout=15000)
        # 等待入场动画结束（页面加载后有短暂过渡动画）
        try: await page.wait_for_load_state("networkidle", timeout=30000)
        except: pass
        await asyncio.sleep(6)
        acc_input = page.locator('input[placeholder*="账号"]').first
        has_form = await acc_input.count() > 0 and await acc_input.is_visible()
        logged_in = not has_form
        log(f"Logged in: {logged_in} (login form visible: {has_form})")

        if not logged_in:
            log("=== BROWSER OPEN - login manually ===")
            log("(waiting forever until you log in...)")
            while True:
                await asyncio.sleep(2)
                try:
                    visible = await page.locator('input[placeholder*="账号"]').first.is_visible()
                    if not visible:
                        log("Login detected! Proceeding...")
                        await asyncio.sleep(3)  # extra wait for post-login animation
                        break
                except: pass

        apis = []
        ctx.on("response", lambda r: asyncio.ensure_future(cap(r, apis)))
        await page.goto(f"{URL}/game/gaming", timeout=30000, wait_until="domcontentloaded")
        await page.wait_for_selector("#__next", timeout=15000)
        # 等待入场动画结束
        try: await page.wait_for_load_state("networkidle", timeout=30000)
        except: pass
        await asyncio.sleep(8)

        btns = page.locator('text=进入游戏')
        n = await btns.count()
        log(f"Venues: {n}")

        all_api_data = []
        for i in range(min(n, 3)):
            apis.clear()
            try:
                async with ctx.expect_page(timeout=15000) as info:
                    await btns.nth(i).click()
                vp = await info.value
                try: await vp.wait_for_load_state("networkidle", timeout=35000)
                except: pass
                # 等待场馆页面的加载动画完成
                await asyncio.sleep(8)
            except:
                vp = page; await asyncio.sleep(4)
            log(f"  [{i}] {vp.url} | {len(apis)} APIs")
            for sel in ["text=英雄联盟","text=LOL","text=LoL","img[alt*=LOL]","img[alt*=英雄联盟]"]:
                try:
                    el = vp.locator(sel).first
                    if await el.count()>0:
                        await el.click(timeout=5000)
                        try: await vp.wait_for_load_state("networkidle", timeout=20000)
                        except: pass
                        await asyncio.sleep(6)
                        log(f"  Clicked LOL"); break
                except: continue
            all_api_data.extend(apis)
            if vp != page: await vp.close()

        # Extract real matches from recommend/index
        log(f"\nTotal APIs: {len(all_api_data)}")
        matches = {}
        for a in all_api_data:
            url = a.get('url','')
            if 'recommend' not in url and 'index' not in url: continue
            d = a['data']
            if isinstance(d, dict): d = d.get('data', [])
            if isinstance(d, dict): d = d.get('list', d.get('data', []))
            if not isinstance(d, list): continue
            for m in d:
                if not isinstance(m, dict): continue
                mid = str(m.get('id',''))
                teams = m.get('match_cn_team','') or m.get('match_team','')
                tn = m.get('tournament_cn_name','') or m.get('tournament_short_name','')
                if mid and teams and len(mid) >= 15 and 'bo' in m:
                    s = json.dumps(m, ensure_ascii=False)
                    league = "LPL" if LPL_R.search(s) else ("LCK" if LCK_R.search(s) else None)
                    if league and mid not in matches:
                        matches[mid] = {'teams':teams,'tournament':tn,'league':league,'game_id':str(m.get('game_id',''))}

        log(f"LPL/LCK matches: {len(matches)}")
        for mid, info in matches.items():
            log(f"  [{info['league']}] {mid}: {info['teams']}")

        # Get all markets
        DOM = "https://dawsapiyozx01.1lrox1g1.com:8105"
        all_data = {}
        for mid, info in matches.items():
            log(f"\n  [{info['league']}] {info['teams']}")
            mkts = {}
            for stage in [1, 2]:
                try:
                    await page.goto(f"{DOM}/game/view?match_id={mid}&stage_id={stage}", timeout=10000)
                    body = await page.evaluate("() => document.body.innerText")
                    resp = json.loads(body)
                    items = resp.get("data", [])
                    if isinstance(items, dict): items = list(items.values())
                    for mkt in items:
                        if not isinstance(mkt, dict): continue
                        odds = {}
                        for oid, od in mkt.get("odds",{}).items():
                            odds[od.get("name","?")] = {"odd":od.get("odd",""),"org_odd":od.get("org_odd","")}
                        mkts[mkt["id"]] = {
                            "name":mkt.get("cn_name","") or mkt.get("name",""),
                            "en_name":mkt.get("en_name",""),"round":mkt.get("round",""),
                            "suspended":mkt.get("suspended",""),"return_rate":mkt.get("return_rate",""),
                            "odds":odds}
                except Exception as e:
                    if stage==1: log(f"    err: {e}")
            all_data[mid] = {"info":info,"markets":mkts}
            log(f"    Markets: {len(mkts)}")
            for mi, mkt in list(mkts.items())[:12]:
                o = " | ".join(f"{k}:{v['odd']}" for k,v in mkt["odds"].items())
                log(f"      {mkt['name']}: {o}")

        Path("data").mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = f"data/full_odds_{ts}.json"
        with open(out,"w",encoding="utf-8") as f:
            json.dump(all_data, f, ensure_ascii=False, indent=2)
        log(f"\nSaved: {out}")
        await ctx.close()

if __name__ == "__main__":
    asyncio.run(main())
