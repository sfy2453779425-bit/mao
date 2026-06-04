"""
用浏览器获取有效 session，导出 cookie 和 headers，
然后直接用 httpx 批量调用盘口 API（快且不触发 CAPTCHA）
"""
import asyncio
import json
import sys
import io
from pathlib import Path
from datetime import datetime

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import yaml
from playwright.async_api import async_playwright
import httpx


def log(msg):
    print(msg, flush=True)


async def main():
    with open("config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    base_url = cfg["base_url"].rstrip("/")

    # ===== 第一步：用浏览器获取有效 session =====
    log("Phase 1: Getting valid browser session...")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
        )

        # 收集真实请求的 headers  (抓一个成功的 API 请求)
        captured_headers = {}

        async def on_request(request):
            url = request.url
            if "/api/" in url and "json" in (request.headers.get("accept", "") or ""):
                if not captured_headers:
                    captured_headers["url"] = url
                    captured_headers["headers"] = dict(request.headers)
                    captured_headers["method"] = request.method
                    log(f"  Captured headers from: {url}")

        context.on("request", on_request)

        page = await context.new_page()
        await page.goto(base_url + "/game/gaming", timeout=30000)
        try:
            await page.wait_for_selector("#__next", timeout=15000)
        except Exception:
            pass
        await asyncio.sleep(6)

        # 获取 cookies
        browser_cookies = await context.cookies()
        log(f"  Got {len(browser_cookies)} cookies from browser")

        # 也手动填入凭据并尝试登录（如果表单可见）
        username = cfg["credentials"]["username"]
        password = cfg["credentials"]["password"]

        acc = page.locator('input[placeholder*="账号"]').first
        pwd = page.locator('input[placeholder*="密码"]').first
        if await acc.count() > 0 and await pwd.count() > 0:
            await acc.fill(username)
            await pwd.fill(password)
            log("  Filled login form")

        await page.screenshot(path="data/session_page.png")
        log("  Screenshot: data/session_page.png")

        await browser.close()

    # ===== 第二步：用浏览器 session 直接调 API =====
    log("\nPhase 2: Calling APIs with browser session...")

    # 构建 cookie
    cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in browser_cookies)

    # 用捕获的真实 headers
    headers = captured_headers.get("headers", {}).copy() if captured_headers else {}
    headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Cookie": cookie_str,
        "Referer": base_url + "/game/gaming",
        "Origin": base_url,
    })

    # 打印实际使用的 headers
    log(f"  Using {len(headers)} headers, {len(browser_cookies)} cookies")

    results = {}

    async with httpx.AsyncClient(timeout=20, headers=headers, verify=False, follow_redirects=True) as client:

        apis = [
            "/site/api/v1/video/hotLive/odds",
            "/site/api/v1/video/hotLive/list",
            "/game/api/v1/venue/queryGameAppByType",
            "/game/api/v1/venue/launch",
            "/site/api/v1/site/venue/sort",
            "/site/api/v1/configuration/preInfo",
            "/site/api/v1/user/register/stop",
            "/act/api/v1/advertising/queryBannerList",
            "/act/api/v1/advertising/getMyDiscountAd",
            "/act/api/v1/advertising/queryWebSponsoredImage",
            "/site/api/v1/video/customAnchorList",
            "/site/api/v1/video/anchorTypes",
        ]

        for path in apis:
            url = base_url + path
            try:
                r = await client.get(url)
                s = ""
                if r.status_code == 200:
                    try:
                        data = r.json()
                        results[url] = data
                        s = json.dumps(data, ensure_ascii=False)
                    except Exception:
                        results[url] = r.text
                        s = r.text
                log(f"[{r.status_code}] {path}")
                if s:
                    log(f"  -> {s[:400]}")
                    if any(kw in s.lower() for kw in ["lol", "lpl", "lck", "英雄联盟", "esport"]):
                        log(f"  *** RELEVANT ***")
            except Exception as e:
                log(f"[ERR] {path}: {e}")

        # 外部 API
        ext_url = "https://bkapi4.pumanyz.com/video/v1/yfv/anchor/yb.txt"
        try:
            r = await client.get(ext_url)
            if r.status_code == 200:
                data = r.json()
                results[ext_url] = data
                # 分析所有 sport_type
                events = data.get("data", {}).get("not_started", [])
                sport_types = set(e.get("sport_type") for e in events)
                log(f"\n[200] {ext_url}")
                log(f"  Sport types: {sport_types}")
                log(f"  Total events: {sum(len(e.get('events',[])) for e in events)}")
        except Exception as e:
            log(f"[ERR] {ext_url}: {e}")

    # 保存
    Path("./data").mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = f"data/session_apis_{ts}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "cookies_count": len(browser_cookies),
            "results": results,
        }, f, ensure_ascii=False, indent=2)
    log(f"\nSaved: {out_path} ({len(results)} APIs with data)")


if __name__ == "__main__":
    asyncio.run(main())
