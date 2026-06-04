"""
用你自己的 Chrome 用户数据 — 你刚登的录直接在
"""
import asyncio, json, re, sys, io
from datetime import datetime
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
from playwright.async_api import async_playwright
def log(msg): print(msg, flush=True)

LPL_KW = ['LPL','lpl','BLG','JDG','TES','WBG','LNG','EDG','RNG','IG','FPX','WE','OMG','TT','NIP','AL','RA','UP','LGD',
          'Bilibili','Top Esports','JD Gaming','Weibo Gaming','Invictus','FunPlus','Anyone','Rare Atom','Ultra Prime']
LCK_KW = ['LCK','lck','T1','GEN','DK','DRX','HLE','KT','KDF','BRO','NS','FOX','Dplus','Hanwha','FearX',
          'Nongshim','Kwangdong','OK Brion']

async def main():
    async with async_playwright() as p:
        # 直接用你的 Chrome 用户数据目录
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=r"C:\Users\lain\AppData\Local\Google\Chrome\User Data",
            headless=True, channel="chrome",
            viewport={"width":1920,"height":1080}, locale="zh-CN",
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        apis = []
        ctx.on("response", lambda r: asyncio.ensure_future(_cap(r, apis)))

        # Go to esports venue
        log("Navigating to esports...")
        await page.goto("https://www.st0ad9.vip:8663/game/gaming/ybdj?enName=YBDJ", timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        try: await page.wait_for_load_state("networkidle", timeout=30000)
        except: pass
        await asyncio.sleep(10)
        log(f"APIs: {len(apis)}")

        # Check we're not redirected to login
        if '/user/login' in page.url:
            log("NOT LOGGED IN - redirected to login page")
            await ctx.close()
            return

        log(f"URL: {page.url} (OK, not redirected to login)")

        # Extract LPL/LCK matches
        DOM = "https://dawsapiyozx01.1lrox1g1.com:8105"
        matches = {}
        for a in apis:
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
                    league = "LPL" if any(k.lower() in s.lower() for k in LPL_KW) else ("LCK" if any(k.lower() in s.lower() for k in LCK_KW) else None)
                    if league and mid not in matches:
                        matches[mid] = {'teams':teams,'tournament':tn,'league':league,'game_id':str(m.get('game_id',''))}

        log(f"LPL/LCK matches: {len(matches)}")
        for mid, m in matches.items():
            log(f"  [{m['league']}] {mid}: {m['teams']} [{m['tournament']}]")

        if not matches:
            log("No matches found. Dumping API URLs for debug:")
            for a in apis:
                log(f"  {a['url']}")

        # Get all markets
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
            for mi, mkt in list(mkts.items())[:10]:
                o = " | ".join(f"{k}:{v['odd']}" for k,v in mkt["odds"].items())
                log(f"      {mkt['name']}: {o}")

        Path("data").mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = f"data/full_odds_{ts}.json"
        with open(out,"w",encoding="utf-8") as f:
            json.dump(all_data, f, ensure_ascii=False, indent=2)
        log(f"\nSaved: {out}")
        await ctx.close()

async def _cap(r, lst):
    try:
        if "json" in (r.headers.get("content-type","")) and r.ok:
            lst.append({"url":r.url,"data":await r.json()})
    except: pass

if __name__ == "__main__":
    asyncio.run(main())
