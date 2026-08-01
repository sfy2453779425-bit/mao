#!/usr/bin/env python
"""Stable entry checker for the esports venue.

This script focuses only on getting into the site and confirming that the
esports venue is usable. It avoids clicking localized "enter game" buttons and
uses direct venue URLs plus API-response checks instead.
"""

import argparse
import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright


DEFAULT_BASE_URL = ""
DEFAULT_LANDING_URL = "https://www.ky-sport.com/"
DEFAULT_RESOLVED_ENTRY = "data/resolved_entry.json"
DEFAULT_PROFILE = "data/chrome_profile"
DEFAULT_VENUE = "YBDJ"
DEFAULT_COOKIES = "data/cookies.json"
PROXY_ENV_SERVER = "ODDS_PROXY_SERVER"
PROXY_ENV_USERNAME = "ODDS_PROXY_USERNAME"
PROXY_ENV_PASSWORD = "ODDS_PROXY_PASSWORD"
ESPORTS_TEXT = "\u7535\u7ade"
ENTER_GAME_TEXT = "\u8fdb\u5165\u6e38\u620f"
WEB_ENTRY_TEXTS = (
    "\u5f00\u4e91\u7f51\u9875\u7248",
    "\u5f00\u4e91\u4f53\u80b2\u7f51\u9875\u7248",
    "\u7f51\u9875\u7248",
)

LOGIN_URL_MARKERS = ("/user/login", "/login")
AUTH_COOKIE_NAMES = {"X-API-TOKEN", "X-API-UUID"}
LOGGED_OUT_BUTTON_TEXTS = ("\u767b\u5f55", "\u6ce8\u518c")
GEO_BLOCK_HARD_MARKERS = (
    "Access Denied",
    "ACCESS RESTRICTED",
    "Apeiro8",
    "apeiro8",
    "08-01-000",
    "\u72b6\u6001 : 403",
    "\u72b6\u6001: 403",
    "Status : 403",
    "Status: 403",
    "\u8bbf\u95ee\u9650\u5236",
    "\u7981\u6b62\u8bbf\u95ee",
    "\u5730\u533a\u5df2\u88ab\u7981\u6b62\u8bbf\u95ee",
    "\u6240\u5728\u7684\u5730\u533a\u5df2\u88ab\u7981\u6b62",
)
GEO_BLOCK_SOFT_TERMS = ("\u4ec5\u5141\u8bb8", "\u4e2d\u56fdIP", "\u9999\u6e2fIP")
SENSITIVE_KEY_MARKERS = ("token", "cookie", "password", "authorization", "api-uuid", "api_uuid")
VENUE_API_HINTS = (
    "/game/api/",
    "/game/view",
    "/game/nav",
    "/game/balance",
    "/game/userver",
    "recommend",
    "index",
    "queryGameAppByType",
)


def log(message: str) -> None:
    print(message, flush=True)


def data_dir() -> Path:
    path = Path("data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


class GeoBlockedError(RuntimeError):
    """Raised when the entry page is reachable but blocked by region/CDN rules."""


def origin_from_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return url.rstrip("/")


def looks_geo_blocked_text(text: str) -> bool:
    lower = text.lower()
    if any(marker.lower() in lower for marker in GEO_BLOCK_HARD_MARKERS):
        return True
    return all(term.lower() in lower for term in GEO_BLOCK_SOFT_TERMS)


def redact_sensitive_url(value: str) -> str:
    try:
        parts = urlsplit(value)
    except ValueError:
        parts = None
    if parts and parts.scheme and parts.netloc:
        query = []
        for key, item in parse_qsl(parts.query, keep_blank_values=True):
            replacement = "<redacted>" if any(marker in key.lower() for marker in SENSITIVE_KEY_MARKERS) else item
            query.append((key, replacement))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    return re.sub(
        r"(?i)((?:token|password|authorization|api[-_]?uuid)\s*[=:]\s*)[^\s&,;]+",
        r"\1<redacted>",
        value,
    )


def redact_debug_value(value, key: str = ""):
    if any(marker in key.lower() for marker in SENSITIVE_KEY_MARKERS):
        return "<redacted>"
    if isinstance(value, dict):
        return {item_key: redact_debug_value(item, str(item_key)) for item_key, item in value.items()}
    if isinstance(value, list):
        return [redact_debug_value(item) for item in value]
    if isinstance(value, str):
        return redact_sensitive_url(value)
    return value


def text_snippet(text: str, limit: int = 180) -> str:
    return " ".join(text.split())[:limit]


def proxy_config_from_values(server: str, username: str = "", password: str = "") -> dict | None:
    server = (server or "").strip()
    if not server:
        return None

    config = {"server": server}
    username = (username or "").strip()
    if username:
        config["username"] = username
    if password:
        config["password"] = password
    return config


def proxy_config_from_args(args) -> dict | None:
    return proxy_config_from_values(
        getattr(args, "proxy_server", ""),
        getattr(args, "proxy_username", ""),
        getattr(args, "proxy_password", ""),
    )


def safe_proxy_label(server: str) -> str:
    server = (server or "").strip()
    if not server:
        return ""
    parts = urlsplit(server)
    if parts.scheme and parts.hostname:
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://{parts.hostname}{port}"
    return server


def save_resolved_entry(
    base_url: str,
    current_url: str,
    source: str,
    landing_url: str,
    resolved_entry_file: str,
) -> None:
    path = Path(resolved_entry_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "resolved_at": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "landing_url": landing_url,
        "base_url": base_url.rstrip("/"),
        "current_url": current_url,
    }
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    log(f"saved resolved entry -> {path}: {payload['base_url']}")


def load_resolved_entry(resolved_entry_file: str) -> str:
    path = Path(resolved_entry_file)
    if not path.exists():
        return ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    return str(payload.get("base_url", "")).rstrip("/")


async def capture_json_response(response, bucket: list[dict]) -> None:
    try:
        content_type = response.headers.get("content-type", "")
        if response.ok and "json" in content_type:
            bucket.append(
                {
                    "url": response.url,
                    "status": response.status,
                    "data": await response.json(),
                }
            )
    except Exception as exc:
        bucket.append(
            {
                "url": getattr(response, "url", "?"),
                "status": getattr(response, "status", 0),
                "error": f"response capture failed: {exc}",
            }
        )


async def page_text(page) -> str:
    try:
        return await page.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:
        return ""


async def assert_not_geo_blocked(page, label: str = "page") -> None:
    text = await page_text(page)
    if looks_geo_blocked_text(text):
        snippet = text_snippet(text)
        raise GeoBlockedError(f"geo_blocked at {label}: url={page.url}; text={snippet}")


async def save_debug(page, apis: list[dict], label: str) -> dict:
    out_dir = data_dir()
    ts = timestamp()
    screenshot = out_dir / f"entry_{label}_{ts}.png"
    text_file = out_dir / f"entry_{label}_{ts}.txt"
    api_file = out_dir / f"entry_{label}_{ts}.json"

    text = await page_text(page)
    try:
        await page.screenshot(path=str(screenshot), full_page=True)
    except Exception as exc:
        log(f"debug screenshot failed: {exc}")
        screenshot = None

    text_file.write_text(text, encoding="utf-8", errors="replace")
    safe_apis = redact_debug_value(apis)
    api_file.write_text(json.dumps(safe_apis, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "screenshot": str(screenshot) if screenshot else "",
        "text": str(text_file),
        "apis": str(api_file),
    }


async def goto_with_retry(page, url: str, attempts: int, timeout_ms: int) -> None:
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            log(f"goto attempt {attempt}/{attempts}: {url}")
            response = await page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            if response and response.status == 403:
                raise GeoBlockedError(f"geo_blocked at {url}: http_status=403")
            try:
                await page.wait_for_selector("#__next", timeout=15000)
            except PlaywrightTimeout:
                log("warning: #__next did not appear; continuing with page checks")
            await assert_not_geo_blocked(page, url)
            return
        except GeoBlockedError:
            raise
        except Exception as exc:
            last_error = exc
            log(f"goto failed: {exc}")
            if attempt < attempts:
                await asyncio.sleep(2 * attempt)
    raise RuntimeError(f"failed to load {url}: {last_error}")


async def has_auth_cookie(context) -> bool:
    try:
        cookies = await context.cookies()
    except Exception:
        return False
    names = {cookie.get("name") for cookie in cookies}
    return bool(names & AUTH_COOKIE_NAMES)


async def load_cookies(context, cookie_file: str) -> int:
    path = Path(cookie_file)
    if not path.exists():
        return 0

    raw = json.loads(path.read_text(encoding="utf-8"))
    cookies = []
    for cookie in raw:
        item = {
            "name": cookie.get("name"),
            "value": cookie.get("value", ""),
            "domain": cookie.get("domain"),
            "path": cookie.get("path", "/"),
        }
        if not item["name"] or not item["domain"]:
            continue
        if cookie.get("expires", -1) not in (-1, None):
            item["expires"] = cookie["expires"]
        if "httpOnly" in cookie:
            item["httpOnly"] = bool(cookie["httpOnly"])
        if "secure" in cookie:
            item["secure"] = bool(cookie["secure"])
        if cookie.get("sameSite") in {"Strict", "Lax", "None"}:
            item["sameSite"] = cookie["sameSite"]
        cookies.append(item)

    if cookies:
        await context.add_cookies(cookies)
    return len(cookies)


async def save_cookies(context, cookie_file: str) -> int:
    cookies = await context.cookies()
    path = Path(cookie_file)
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        backup = path.with_name(f"{path.name}.bak_{timestamp()}")
        backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        log(f"backed up old cookies -> {backup}")

    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    log(f"saved {len(cookies)} cookies -> {path}")
    return len(cookies)


async def looks_like_login(page) -> bool:
    url = page.url.lower()
    if any(marker in url for marker in LOGIN_URL_MARKERS):
        return True

    # Avoid depending on corrupted localized text. Login pages usually have
    # password inputs even when the visible text changes.
    try:
        password_inputs = await page.locator('input[type="password"]').count()
        if password_inputs:
            return True
    except Exception:
        pass

    for text in LOGGED_OUT_BUTTON_TEXTS:
        try:
            items = page.get_by_text(text, exact=True)
            count = await items.count()
            for index in range(count):
                item = items.nth(index)
                if await item.is_visible(timeout=500):
                    return True
        except Exception:
            pass

    return False


async def click_login_button(page, timeout_ms: int) -> bool:
    for text in LOGGED_OUT_BUTTON_TEXTS:
        try:
            items = page.get_by_text(text, exact=True)
            count = await items.count()
            for index in range(count):
                item = items.nth(index)
                if await item.is_visible(timeout=500):
                    await item.click(timeout=timeout_ms)
                    log(f"clicked {text}")
                    return True
        except Exception:
            continue
    return False


async def click_confirm_button(page, timeout_ms: int) -> bool:
    for text in ("\u786e\u5b9a", "OK"):
        try:
            items = page.get_by_text(text, exact=True)
            count = await items.count()
            for index in range(count):
                item = items.nth(index)
                if await item.is_visible(timeout=500):
                    await item.click(timeout=timeout_ms)
                    log(f"clicked {text}")
                    return True
        except Exception:
            continue
    return False


async def wait_for_manual_login(page, context, seconds: int) -> bool:
    log(f"login is required; finish it in the browser window within {seconds}s")
    for remaining in range(seconds, 0, -2):
        await asyncio.sleep(2)
        if remaining % 30 == 0:
            log(f"waiting for login... {remaining}s left")
        if not await looks_like_login(page) and await has_auth_cookie(context):
            log("login detected")
            return True
    return False


async def refresh_login_if_needed(page, context, args, apis: list[dict], label: str) -> bool:
    if not await looks_like_login(page):
        return True

    if args.headless:
        debug = await save_debug(page, apis, f"login_required_{label}_headless")
        log("login required, but browser is headless")
        log(f"debug saved: {debug}")
        return False

    await click_confirm_button(page, args.timeout * 1000)
    await click_login_button(page, args.timeout * 1000)
    ok = await wait_for_manual_login(page, context, args.login_timeout)
    if not ok:
        debug = await save_debug(page, apis, f"login_timeout_{label}")
        log(f"login timeout; debug saved: {debug}")
        return False
    await save_cookies(context, args.cookies)
    return True


async def wait_for_venue_apis(apis: list[dict], min_count: int, seconds: int) -> bool:
    for _ in range(seconds * 2):
        useful = [a for a in apis if any(hint in a.get("url", "") for hint in VENUE_API_HINTS)]
        if len(useful) >= min_count:
            return True
        await asyncio.sleep(0.5)
    return False


async def click_text(page, text: str, timeout_ms: int, description: str) -> bool:
    locator = page.locator(f"text={text}")
    count = await locator.count()
    for index in range(count):
        item = locator.nth(index)
        try:
            if await item.is_visible(timeout=1000):
                await item.click(timeout=timeout_ms)
                log(f"clicked {description}")
                return True
        except Exception:
            continue
    return False


async def click_first_text(page, texts: tuple[str, ...], timeout_ms: int, description: str) -> bool:
    for text in texts:
        if await click_text(page, text, timeout_ms, description):
            return True
    return False


async def find_landing_href(page) -> str:
    return await page.evaluate(
        """(texts) => {
            for (const el of document.querySelectorAll('a, button, [role="button"]')) {
                const label = (el.innerText || el.textContent || '').trim();
                if (!texts.some((text) => label.includes(text))) {
                    continue;
                }
                const href = el.href || el.getAttribute('href') || '';
                if (href) {
                    return href;
                }
            }
            return '';
        }""",
        list(WEB_ENTRY_TEXTS),
    )


def is_landing_host(url: str, landing_url: str) -> bool:
    host = urlsplit(url).netloc.lower()
    landing_host = urlsplit(landing_url).netloc.lower()
    return bool(host and landing_host and host == landing_host)


async def resolve_entry_page(
    page,
    landing_url: str,
    resolved_entry_file: str,
    attempts: int,
    timeout_ms: int,
    base_url: str = "",
):
    if base_url:
        base_url = base_url.rstrip("/")
        await goto_with_retry(page, base_url, attempts=attempts, timeout_ms=timeout_ms)
        await assert_not_geo_blocked(page, "base-url override")
        resolved = origin_from_url(page.url)
        save_resolved_entry(resolved, page.url, "base_url_override", landing_url, resolved_entry_file)
        return page, resolved

    await goto_with_retry(page, landing_url.rstrip("/"), attempts=attempts, timeout_ms=timeout_ms)
    await assert_not_geo_blocked(page, "landing")
    if not is_landing_host(page.url, landing_url):
        resolved = origin_from_url(page.url)
        save_resolved_entry(resolved, page.url, "landing_redirect", landing_url, resolved_entry_file)
        return page, resolved

    existing_pages = set(page.context.pages)
    clicked = await click_first_text(page, WEB_ENTRY_TEXTS, timeout_ms, "web entry")
    if not clicked:
        href = await find_landing_href(page)
        if href:
            log(f"opening landing href: {href}")
            await page.goto(urljoin(landing_url, href), timeout=timeout_ms, wait_until="domcontentloaded")
        else:
            cached = load_resolved_entry(resolved_entry_file)
            if cached:
                log(f"landing web entry not found; trying cached resolved entry: {cached}")
                await goto_with_retry(page, cached, attempts=attempts, timeout_ms=timeout_ms)
                await assert_not_geo_blocked(page, "cached resolved entry")
                resolved = origin_from_url(page.url)
                save_resolved_entry(resolved, page.url, "cached_resolved_entry", landing_url, resolved_entry_file)
                return page, resolved
            raise RuntimeError("could not find web entry link on landing page")

    await page.wait_for_timeout(5000)
    new_pages = [item for item in page.context.pages if item not in existing_pages]
    target_page = new_pages[-1] if new_pages else page
    if target_page is not page:
        try:
            await target_page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        except PlaywrightTimeout:
            pass

    await assert_not_geo_blocked(target_page, "resolved entry")
    if is_landing_host(target_page.url, landing_url):
        raise RuntimeError(f"web entry did not leave landing host: {target_page.url}")

    resolved = origin_from_url(target_page.url)
    save_resolved_entry(resolved, target_page.url, "landing_click", landing_url, resolved_entry_file)
    return target_page, resolved


async def enter_venue(page, base_url: str, venue: str, attempts: int, timeout_ms: int) -> None:
    base_url = base_url.rstrip("/")

    # The direct deep link can show "link expired". The stable path is the same
    # path a user takes: click the esports nav item, then click the venue button.
    if "/game/gaming" not in page.url:
        clicked = await click_text(page, ESPORTS_TEXT, timeout_ms, "esports nav")
        if not clicked:
            await goto_with_retry(page, base_url, attempts=attempts, timeout_ms=timeout_ms)
            clicked = await click_text(page, ESPORTS_TEXT, timeout_ms, "esports nav")
        if not clicked:
            raise RuntimeError("could not find esports nav item")

    try:
        await page.wait_for_url("**/game/gaming**", timeout=timeout_ms)
    except PlaywrightTimeout:
        log(f"warning: esports click did not change URL, current URL: {page.url}")
    await page.wait_for_timeout(3000)

    clicked_enter = await click_text(page, ENTER_GAME_TEXT, timeout_ms, "enter game")
    if not clicked_enter:
        text = await page_text(page)
        raise RuntimeError(f"could not find enter-game button; page text chars={len(text)}")

    try:
        await page.wait_for_url(f"**/game/gaming/{venue.lower()}**", timeout=timeout_ms)
    except PlaywrightTimeout:
        log(f"warning: venue URL did not appear, current URL: {page.url}")
    await page.wait_for_timeout(8000)


async def run(args) -> int:
    out_dir = data_dir()
    profile = Path(args.profile)
    profile.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as p:
        launch_options = {
            "user_data_dir": str(profile),
            "headless": args.headless,
            "channel": args.channel,
            "viewport": {"width": 1600, "height": 900},
            "locale": "zh-CN",
            "accept_downloads": False,
        }
        proxy_config = proxy_config_from_args(args)
        if proxy_config:
            launch_options["proxy"] = proxy_config
            log(f"using proxy: {safe_proxy_label(proxy_config['server'])}")

        context = await p.chromium.launch_persistent_context(**launch_options)
        page = context.pages[0] if context.pages else await context.new_page()
        page.set_default_timeout(args.timeout * 1000)

        apis: list[dict] = []
        context.on("response", lambda r: asyncio.create_task(capture_json_response(r, apis)))

        try:
            loaded_cookies = await load_cookies(context, args.cookies)
            if loaded_cookies:
                log(f"loaded {loaded_cookies} cookies from {args.cookies}")

            page, base_url = await resolve_entry_page(
                page,
                landing_url=args.landing_url,
                resolved_entry_file=args.resolved_entry,
                attempts=args.attempts,
                timeout_ms=args.timeout * 1000,
                base_url=args.base_url,
            )
            log(f"resolved business entry: {base_url}")

            if not await refresh_login_if_needed(page, context, args, apis, "initial"):
                return 2

            apis.clear()
            await enter_venue(
                page,
                base_url,
                args.venue,
                attempts=args.attempts,
                timeout_ms=args.timeout * 1000,
            )

            api_ok = await wait_for_venue_apis(apis, args.min_apis, args.api_wait)
            text = await page_text(page)
            text_ok = len(text.strip()) >= args.min_text
            login_again = await looks_like_login(page)

            if login_again:
                if not await refresh_login_if_needed(page, context, args, apis, "venue"):
                    return 3
                apis.clear()
                await enter_venue(
                    page,
                    base_url,
                    args.venue,
                    attempts=args.attempts,
                    timeout_ms=args.timeout * 1000,
                )
                api_ok = await wait_for_venue_apis(apis, args.min_apis, args.api_wait)
                text = await page_text(page)
                text_ok = len(text.strip()) >= args.min_text
                login_again = await looks_like_login(page)

            debug = await save_debug(page, apis, "ok" if api_ok and text_ok and not login_again else "failed")
            summary = {
                "url": page.url,
                "landing_url": args.landing_url,
                "base_url": base_url,
                "resolved_entry_file": args.resolved_entry,
                "profile": str(profile),
                "api_count": len(apis),
                "useful_api_count": len(
                    [a for a in apis if any(hint in a.get("url", "") for hint in VENUE_API_HINTS)]
                ),
                "text_chars": len(text),
                "login_page": login_again,
                "debug": debug,
            }
            summary_file = out_dir / f"entry_summary_{timestamp()}.json"
            summary_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

            log(json.dumps(summary, ensure_ascii=False, indent=2))

            if login_again:
                return 3
            if not api_ok:
                return 4
            if not text_ok:
                return 5
            await save_cookies(context, args.cookies)
            return 0
        except GeoBlockedError as exc:
            debug = await save_debug(page, apis, "geo_blocked")
            log(f"geo_blocked: {exc}")
            log(f"debug saved: {debug}")
            return 6
        except Exception as exc:
            debug = await save_debug(page, apis, "failed")
            log(f"fatal: {exc}")
            log(f"debug saved: {debug}")
            return 1
        finally:
            if args.keep_open and not args.headless:
                log("keeping browser open; press Ctrl+C here when finished")
                while True:
                    await asyncio.sleep(3600)
            await context.close()


def parse_args():
    parser = argparse.ArgumentParser(description="Stable site/venue entry checker")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="manual business-domain override")
    parser.add_argument("--landing-url", default=DEFAULT_LANDING_URL)
    parser.add_argument("--resolved-entry", default=DEFAULT_RESOLVED_ENTRY)
    parser.add_argument("--proxy-server", default=os.getenv(PROXY_ENV_SERVER, ""))
    parser.add_argument("--proxy-username", default=os.getenv(PROXY_ENV_USERNAME, ""))
    parser.add_argument("--proxy-password", default=os.getenv(PROXY_ENV_PASSWORD, ""))
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument("--cookies", default=DEFAULT_COOKIES)
    parser.add_argument("--venue", default=DEFAULT_VENUE)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--keep-open", action="store_true")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=45, help="Navigation timeout in seconds")
    parser.add_argument("--login-timeout", type=int, default=300)
    parser.add_argument("--api-wait", type=int, default=25)
    parser.add_argument("--min-apis", type=int, default=1)
    parser.add_argument("--min-text", type=int, default=100)
    return parser.parse_args()


def main() -> None:
    try:
        code = asyncio.run(run(parse_args()))
    except KeyboardInterrupt:
        code = 130
    except Exception as exc:
        log(f"fatal: {exc}")
        code = 1
    raise SystemExit(code)


if __name__ == "__main__":
    main()
