"""
手动登录 -> 保存 Cookie（解决后直接运行 lol_odds_scraper.py 爬数据）
"""
import asyncio
import json
import random
import sys
import io
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import yaml
from playwright.async_api import async_playwright


def log(msg):
    print(msg, flush=True)


async def human_type(el, text: str):
    await el.click()
    await asyncio.sleep(random.uniform(0.2, 0.4))
    for ch in text:
        await el.type(ch, delay=random.randint(60, 140))


async def main():
    with open("config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    username = cfg["credentials"]["username"]
    password = cfg["credentials"]["password"]

    log("Starting browser...")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1600, "height": 900},
            locale="zh-CN",
        )

        # 反检测
        await context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
            Object.defineProperty(navigator, 'plugins', { get: () => [1,2,3,4,5] });
            Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN','zh','en'] });
        """)

        page = await context.new_page()
        log("Loading page...")
        await page.goto("https://www.st0ad9.vip:8663", timeout=30000)
        await page.wait_for_selector("#__next", timeout=15000)
        await asyncio.sleep(4)

        # 填表
        acc = page.locator('input[placeholder*="账号"]').first
        pwd = page.locator('input[placeholder*="密码"]').first
        log(f"Account field: {await acc.count() > 0}")
        log(f"Password field: {await pwd.count() > 0}")

        await human_type(acc, username)
        await asyncio.sleep(0.5)
        await human_type(pwd, password)
        log("Credentials filled (human-like typing)")

        # 截图看状态
        Path("./data").mkdir(exist_ok=True)
        await page.screenshot(path="data/login_form.png")
        log("Screenshot saved: data/login_form.png")

        log("\n*** BROWSER OPEN - solve CAPTCHA then click LOGIN ***")
        log("*** Waiting for login success (max 5 min)... ***\n")

        # 等登录成功
        logged_in = False
        for i in range(300):
            await asyncio.sleep(1)
            try:
                t = await page.evaluate("() => document.body.innerText")
                if any(kw in t for kw in ["退出", "充值", "提现", "会员中心"]):
                    log(f"LOGIN SUCCESS! ({i+1}s)")
                    logged_in = True
                    break
            except Exception:
                pass

        if logged_in:
            cookies = await context.cookies()
            with open("data/cookies.json", "w", encoding="utf-8") as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
            log(f"Saved {len(cookies)} cookies -> data/cookies.json")
            log("Now run: python lol_odds_scraper.py")
        else:
            log("Timeout - login not detected. Try again.")

        await asyncio.sleep(10)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
