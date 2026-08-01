"""
LPL/LCK 盘口爬虫 — 持久化 Profile，登录一次永久复用
"""
import asyncio, json, re, sys, io, random
from datetime import datetime
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import yaml
from playwright.async_api import async_playwright, TimeoutError

LPL_KW = ["lpl","blg","jdg","tes","wbg","lng","edg","rng","ig","fpx","we","omg","tt","nip","al","ra","up","lgd"]
LCK_KW = ["lck","t1","gen","dk","drx","hle","kt","kdf","bro","ns","fox","dplus","hanwha","fearx"]

def log(msg): print(msg, flush=True)

async def classify(text):
    t = text.lower()
    l = sum(1 for k in LPL_KW if k in t) + (10 if "lpl" in t else 0)
    c = sum(1 for k in LCK_KW if k in t) + (10 if "lck" in t else 0)
    if l > c and l > 0: return "LPL"
    if c > l and c > 0: return "LCK"
    return None

async def main():
    cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
    base = cfg["base_url"].rstrip("/")
    user = cfg["credentials"]["username"]
    pwd = cfg["credentials"]["password"]

    async with async_playwright() as p:
        profile = Path("data/chrome_profile")
        profile.mkdir(parents=True, exist_ok=True)

        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            headless=False,
            channel="chrome",
            viewport={"width": 1600, "height": 900},
            locale="zh-CN",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            args=["--disable-blink-features=AutomationControlled"],
        )
        await ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});window.chrome={runtime:{}};")

        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        all_apis = []
        ctx.on("response", lambda r: asyncio.ensure_future(_cap(r, all_apis)))

        # ===== CHECK IF ALREADY LOGGED IN =====
        log("Checking login state...")
        await page.goto(base, timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        await asyncio.sleep(3)

        text = await page.evaluate("() => document.body.innerText")
        logged_in = any(kw in text for kw in ["退出","充值","提现"])

        if not logged_in:
            log("Need to login...")
            acc = page.locator('input[placeholder*="账号"]').first
            pw = page.locator('input[placeholder*="密码"]').first

            # human-like type
            await acc.click(); await asyncio.sleep(0.2)
            for ch in user: await acc.type(ch, delay=random.randint(40,100))
            await asyncio.sleep(0.3)
            await pw.click()
            for ch in pwd: await pw.type(ch, delay=random.randint(40,100))
            log("Credentials typed")

            # Force click login
            await page.locator('text=登录').last.click(force=True, timeout=10000)
            log("Login clicked, waiting...")

            for i in range(120):
                await asyncio.sleep(1)
                try:
                    # 检测登录成功的多种信号
                    t = await page.evaluate("() => document.body.innerText")
                    acc_gone = await page.locator('input[placeholder*="账号"]').count() == 0
                    if any(kw in t for kw in ["退出","充值","提现","会员","余额","钱包"]) or acc_gone:
                        log(f"Logged in! ({i}s)")
                        logged_in = True
                        break
                except: pass

            if not logged_in:
                log("Login detection timed out (will assume logged in)...")
                logged_in = True  # assume success since user said OK
        else:
            log("Already logged in!")

        # ===== SCRAPE ESPORTS =====
        log("\n=== ESPORTS SCRAPE ===")
        await page.goto(f"{base}/game/gaming", timeout=30000)
        await asyncio.sleep(5)

        btns = page.locator('text=进入游戏')
        n = await btns.count()
        log(f"Venue buttons: {n}")

        if n == 0:
            t = await page.evaluate("() => document.body.innerText")
            log(f"No buttons. Page text: {t[:1000]}")

        results = []
        for i in range(n):
            all_apis.clear()
            vname = await btns.nth(i).evaluate("""
                el=>{let n=el.parentElement;for(let j=0;j<6;j++){if(!n)break;let t=n.textContent?.trim();if(t&&t.length>3&&t.length<80)return t.substring(0,80);n=n.parentElement;}return'?'}
            """)
            log(f"\n[{i}] {vname}")

            res = {"venue": vname, "lpl": [], "lck": [], "apis": [], "url": ""}
            try:
                async with ctx.expect_page(timeout=15000) as info:
                    await btns.nth(i).click()
                vp = await info.value
                try: await vp.wait_for_load_state("networkidle", timeout=25000)
                except: pass
                await asyncio.sleep(6)
            except TimeoutError:
                vp = page; await asyncio.sleep(5)

            res["url"] = vp.url
            log(f"  URL: {vp.url}")

            # click LOL tab
            for sel in ["text=英雄联盟","text=LOL","text=LoL","img[alt*=LOL]","img[alt*=英雄联盟]"]:
                try:
                    el = vp.locator(sel).first
                    if await el.count()>0:
                        await el.click(timeout=5000)
                        await asyncio.sleep(4)
                        log(f"  Clicked: {sel}")
                        break
                except: continue

            txt = await vp.evaluate("() => document.body.innerText")
            safe_venue_name = re.sub(r"[^\w]", "_", vname)[:20]
            await vp.screenshot(path=f"data/v{i}_{safe_venue_name}.png")
            log(f"  Page: {len(txt)} chars")

            for line in txt.split("\n"):
                line=line.strip()
                if len(line)<4: continue
                league = await classify(line)
                if league=="LPL": res["lpl"].append({"text":line})
                if league=="LCK": res["lck"].append({"text":line})

            for api in all_apis:
                s = json.dumps(api["data"], ensure_ascii=False)
                league = await classify(s)
                entry = {"api":api["url"],"data":api["data"]}
                if league=="LPL": res["lpl"].append(entry)
                if league=="LCK": res["lck"].append(entry)

            res["apis"] = [a["url"] for a in all_apis]
            results.append(res)
            log(f"  LPL:{len(res['lpl'])} LCK:{len(res['lck'])} APIs:{len(all_apis)}")

            if vp != page: await vp.close()

        # ===== SAVE =====
        lpl_all, lck_all = [], []
        for r in results:
            for x in r["lpl"]: lpl_all.append({**x,"venue":r["venue"]})
            for x in r["lck"]: lck_all.append({**x,"venue":r["venue"]})

        log(f"\n=== DONE ===")
        log(f"LPL: {len(lpl_all)} | LCK: {len(lck_all)}")
        for m in lpl_all[:20]: log(f"  [LPL][{m['venue']}] {str(m.get('text') or m.get('api','?'))[:150]}")
        for m in lck_all[:20]: log(f"  [LCK][{m['venue']}] {str(m.get('text') or m.get('api','?'))[:150]}")

        Path("data").mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = {"lpl":lpl_all,"lck":lck_all,"venues":results}
        json.dump(out, open(f"data/lpl_lck_{ts}.json","w",encoding="utf-8"), ensure_ascii=False, indent=2)
        log(f"\nSaved: data/lpl_lck_{ts}.json")
        log("Close the browser window when ready.")
        await asyncio.sleep(300)

async def _cap(resp, lst):
    try:
        if "json" in (resp.headers.get("content-type","")) and resp.ok:
            lst.append({"url":resp.url,"data":await resp.json()})
    except: pass

if __name__ == "__main__":
    asyncio.run(main())
