"""Refresh cookies without logging in through Playwright.

The login page rejects Playwright-controlled browser sessions. This script uses
a normal Chrome process for manual login, then exports cookies through the local
Chrome DevTools Protocol after login is already complete.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright

from stable_enter import (
    DEFAULT_LANDING_URL,
    DEFAULT_RESOLVED_ENTRY,
    PROXY_ENV_PASSWORD,
    PROXY_ENV_SERVER,
    PROXY_ENV_USERNAME,
    origin_from_url,
    save_resolved_entry,
    safe_proxy_label,
)

LANDING_URL = DEFAULT_LANDING_URL
COOKIE_FILE = Path("data/cookies.json")
RESOLVED_ENTRY_FILE = Path(DEFAULT_RESOLVED_ENTRY)
DEFAULT_PROFILE = Path("data/manual_chrome_profile")
DEFAULT_PORT = 9222
AUTH_COOKIE_NAMES = {"X-API-TOKEN", "X-API-UUID"}


def log(message: str) -> None:
    print(message, flush=True)


def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def chrome_path() -> Path:
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("chrome.exe not found in the standard install paths")


def start_chrome(profile: Path, port: int, url: str, proxy_server: str = "") -> None:
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        str(chrome_path()),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile.resolve()}",
        "--no-first-run",
        "--no-default-browser-check",
        "--lang=zh-CN",
        url,
    ]
    proxy_server = (proxy_server or "").strip()
    if proxy_server:
        args.insert(-1, f"--proxy-server={proxy_server}")
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("Opened normal Chrome for manual login.")
    log(f"Profile: {profile.resolve()}")
    log(f"DevTools: http://127.0.0.1:{port}")
    if proxy_server:
        log(f"Proxy: {safe_proxy_label(proxy_server)}")
    log("If the landing page opens, click the web entry button, then finish login/CAPTCHA.")
    log("Finish login/CAPTCHA in that Chrome window, then run:")
    log("  python refresh_login.py --export")


def page_business_url(contexts, landing_url: str) -> str:
    landing_host = landing_url.split("//", 1)[-1].split("/", 1)[0].lower()
    fallback = ""
    for context in contexts:
        for page in context.pages:
            url = page.url
            if not url.startswith("http"):
                continue
            if not fallback:
                fallback = url
            host = url.split("//", 1)[-1].split("/", 1)[0].lower()
            if host and host != landing_host:
                return url
    return fallback


async def export_cookies(port: int, cookie_file: Path, resolved_entry_file: Path, landing_url: str) -> int:
    endpoint = f"http://127.0.0.1:{port}"
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        try:
            contexts = browser.contexts
            if not contexts:
                raise RuntimeError("Chrome DevTools connected, but no browser context was found")

            cookies = await contexts[0].cookies()
            names = {cookie.get("name") for cookie in cookies}
            missing = sorted(AUTH_COOKIE_NAMES - names)
            if missing:
                log(f"auth cookies missing: {missing}")
                log("Make sure the normal Chrome window is logged in, then rerun: python refresh_login.py --export")
                return 2

            cookie_file.parent.mkdir(parents=True, exist_ok=True)
            if cookie_file.exists():
                backup = cookie_file.with_name(f"{cookie_file.name}.bak_{timestamp()}")
                backup.write_text(cookie_file.read_text(encoding="utf-8"), encoding="utf-8")
                log(f"Backed up old cookies -> {backup}")

            cookie_file.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
            log(f"Saved {len(cookies)} cookies -> {cookie_file}")
            current_url = page_business_url(contexts, landing_url)
            if current_url and not current_url.startswith(landing_url.rstrip("/")):
                save_resolved_entry(
                    origin_from_url(current_url),
                    current_url,
                    "refresh_login_export",
                    landing_url,
                    str(resolved_entry_file),
                )
            else:
                log("No business-domain tab found; resolved entry was not updated.")
            return 0
        finally:
            await browser.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Open normal Chrome for login and export cookies")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--open", action="store_true", help="open normal Chrome for manual login")
    mode.add_argument("--export", action="store_true", help="export cookies from the opened Chrome")
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--url", default=LANDING_URL)
    parser.add_argument("--cookies", default=str(COOKIE_FILE))
    parser.add_argument("--resolved-entry", default=str(RESOLVED_ENTRY_FILE))
    parser.add_argument("--proxy-server", default=os.getenv(PROXY_ENV_SERVER, ""))
    parser.add_argument("--proxy-username", default=os.getenv(PROXY_ENV_USERNAME, ""))
    parser.add_argument("--proxy-password", default=os.getenv(PROXY_ENV_PASSWORD, ""))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.export:
        raise SystemExit(
            asyncio.run(
                export_cookies(
                    args.port,
                    Path(args.cookies),
                    Path(args.resolved_entry),
                    args.url,
                )
            )
        )

    # Default behavior is open-only. Keeping this as the default prevents any
    # automation client from attaching while the CAPTCHA is being solved.
    if args.proxy_username or args.proxy_password:
        log("Proxy username/password are used by Playwright crawlers; normal Chrome may still prompt for proxy auth.")
    start_chrome(Path(args.profile), args.port, args.url, args.proxy_server)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
