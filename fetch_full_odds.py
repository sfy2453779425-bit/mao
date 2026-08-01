"""Fetch LPL/LCK markets from the two real esports data sources.

YBDJ and DBDJ are the same Panda data source with different skins. The scraper
uses YBDJ first and keeps DBDJ as a fallback instead of outputting duplicates.
"""

import asyncio
import argparse
import html
import io
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from playwright.async_api import async_playwright

from stable_enter import (
    DEFAULT_LANDING_URL,
    DEFAULT_RESOLVED_ENTRY,
    GeoBlockedError,
    assert_not_geo_blocked,
    click_text,
    goto_with_retry,
    load_cookies,
    looks_like_login,
    proxy_config_from_args,
    resolve_entry_page,
    safe_proxy_label,
)


sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

DEFAULT_BASE_URL = ""
PROFILE_DIR = "data/chrome_profile"
COOKIE_FILE = "data/cookies.json"
ESPORTS_TEXT = "\u7535\u7ade"
ENTER_GAME_TEXT = "\u8fdb\u5165\u6e38\u620f"
LOL_GAME_ID = "257154660915053"

PANDA_CANDIDATES = [
    {"code": "YBDJ", "name": "\u5f00\u4e91\u7535\u7ade", "engine": "panda"},
    {"code": "DBDJ", "name": "DB\u7535\u7ade", "engine": "panda"},
]
IMDJ_PLATFORM = {"code": "IMDJ", "name": "\u7535\u7ade\u725b", "engine": "imdj"}
KST = timezone(timedelta(hours=9), "Asia/Seoul")


def log(message: str) -> None:
    print(message, flush=True)


def now_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def timestamped_json_path(prefix: str) -> Path:
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S_%f")
    return Path("data") / f"{prefix}_{stamp}.json"


def atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def clean_text(value) -> str:
    text = html.unescape(str(value or ""))
    return text.replace("\xa0", " ").replace("&nbsp;", " ").strip()


def compact_text(value) -> str:
    return "".join(clean_text(value).split())


EXACT_KEEP_MARKETS = {
    "\u51fb\u6740\u603b\u6570\u5927\u5c0f",
    "\u51fb\u6740\u8ba9\u5206",
    "\u6bd4\u8d5b\u65f6\u95f4\u5927\u5c0f",
    "\u5355\u5c40 - \u83b7\u80dc",
}
EXACT_KEEP_MARKETS_COMPACT = {compact_text(item) for item in EXACT_KEEP_MARKETS}

BLACKLIST_MARKET_TERMS = {
    "\u5c0f\u9f99",
    "\u4e9a\u9f99",
    "\u5143\u7d20\u9f99",
    "\u7eb3\u4ec0",
    "\u7537\u7235",
    "\u5148\u950b",
    "\u5ce1\u8c37",
    "\u5de8\u9f99",
    "\u5de2\u866b",
    "\u7b2c\u4e00\u6ef4\u8840",
    "\u9996\u6740",
    "\u7b2c\u4e8c\u6b21\u51fb\u6740",
    "\u7b2c\u4e09\u6b21\u51fb\u6740",
    "\u7b2c\u56db\u6b21\u51fb\u6740",
    "\u54ea\u4e2a\u4f4d\u7f6e",
    "\u9632\u5fa1\u5854",
    "\u6c34\u6676",
    "\u9ad8\u5730",
    "\u7ecf\u6d4e",
    "\u91d1\u94b1",
    "\u5355\u53cc",
    "\u82f1\u96c4",
    "\u5b58\u6d3b",
    "\u9635\u4ea1",
    "\u5206\u949f)",
    "\u5206\u949f\uff09",
}


def is_map_handicap_market(compact_name: str) -> bool:
    handicap_index = compact_name.find("\u8ba9")
    map_index = compact_name.rfind("\u5c40")
    return handicap_index >= 0 and map_index > handicap_index


def is_core_market(compact_name: str) -> bool:
    return (
        "\u603b\u6bd4\u8d5b\u80dc\u5229" in compact_name
        or is_map_handicap_market(compact_name)
        or "\u603b\u5c40\u6570" in compact_name
        or "\u7b2c\u4e00\u5c40\u80dc\u5229" in compact_name
    )


def should_keep_market(name: str, engine: str, keep_all_markets: bool = False) -> bool:
    if keep_all_markets:
        return True

    raw_name = clean_text(name)
    compact_name = compact_text(raw_name)
    if not compact_name:
        return False

    if "+" in compact_name:
        return False
    if any(term in compact_name for term in BLACKLIST_MARKET_TERMS):
        return False

    if engine == "imdj":
        return is_core_market(compact_name)

    if raw_name in EXACT_KEEP_MARKETS or compact_name in EXACT_KEEP_MARKETS_COMPACT:
        return True
    return is_core_market(compact_name)


def classify_text(text: str) -> str | None:
    lower = clean_text(text).lower()
    compact = compact_text(lower)
    if "lckcl" in compact or ("lck" in lower and any(term in lower for term in ("challenger", "academy", "youth"))):
        return None
    if "lpl" in lower or "\u4e2d\u56fd\u804c\u4e1a\u8054\u8d5b" in lower:
        return "LPL"
    if "lck" in lower or "\u97e9\u56fd\u51a0\u519b\u8054\u8d5b" in lower:
        return "LCK"
    return None


def classify_panda_match(match: dict) -> str | None:
    return classify_text(
        f"{match.get('tournament_short_name', '')} {match.get('tournament_cn_name', '')} "
        f"{match.get('tournament_name', '')}"
    )


def iter_panda_match_items(payload: dict) -> list[dict]:
    data = payload.get("data", [])
    if isinstance(data, dict):
        data = data.get("list", data.get("data", []))
    return data if isinstance(data, list) else []


def collect_panda_matches(payloads: list[dict]) -> dict[str, dict]:
    matches: dict[str, dict] = {}
    for payload in payloads:
        for match in iter_panda_match_items(payload):
            if not isinstance(match, dict):
                continue
            league = classify_panda_match(match)
            match_id = str(match.get("id", ""))
            if not league or not match_id:
                continue
            matches[match_id] = {
                "match_id": match_id,
                "league": league,
                "game_id": str(match.get("game_id", "")),
                "teams": clean_text(match.get("match_cn_team") or match.get("match_team")),
                "teams_en": clean_text(match.get("match_en_team")),
                "tournament": clean_text(match.get("tournament_cn_name") or match.get("tournament_short_name")),
                "bo": match.get("bo", ""),
                "start_time": match.get("start_time", ""),
            }
    return matches


def build_panda_headers(headers: dict) -> dict:
    keep = {"accept", "accept-language", "device", "lang", "referer", "token", "user-agent"}
    return {key: value for key, value in headers.items() if key.lower() in keep}


def httpx_proxy_from_config(proxy_config: dict | None):
    if not proxy_config:
        return None
    username = proxy_config.get("username", "")
    password = proxy_config.get("password", "")
    auth = (username, password) if username else None
    return httpx.Proxy(proxy_config["server"], auth=auth)


def extract_panda_session(requests: list[dict]) -> tuple[str, dict]:
    preferred = ["/game/view?", "/game/recommend", "/game/index?", "/game/nav"]
    for marker in preferred:
        for request in requests:
            url = request.get("url", "")
            headers = request.get("headers", {})
            if marker in url and "/game/" in url and headers.get("token"):
                return url.split("/game/")[0], build_panda_headers(headers)
    raise RuntimeError("could not capture platform game API token")


async def fetch_json(client: httpx.AsyncClient, base: str, path: str, attempts: int = 3) -> dict:
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            response = await client.get(f"{base}{path}")
            response.raise_for_status()
            data = response.json()
            if str(data.get("status")).lower() == "false":
                raise RuntimeError(f"{path} failed: {data}")
            return data
        except Exception as exc:
            last_error = exc
            if attempt < attempts:
                await asyncio.sleep(1.5 * attempt)
    raise RuntimeError(f"{path} failed after {attempts} attempts: {last_error}")


def normalize_panda_markets(payload: dict, stage_id: int, keep_all_markets: bool = False) -> dict[str, dict]:
    items = payload.get("data", [])
    if isinstance(items, dict):
        items = list(items.values())
    if not isinstance(items, list):
        return {}

    markets = {}
    for market in items:
        if not isinstance(market, dict):
            continue

        market_name = clean_text(market.get("cn_name") or market.get("name"))
        if not should_keep_market(market_name, "panda", keep_all_markets):
            continue

        raw_odds = market.get("odds", {})
        if isinstance(raw_odds, dict):
            raw_odds = list(raw_odds.values())

        odds = {}
        for odd in raw_odds if isinstance(raw_odds, list) else []:
            if not isinstance(odd, dict):
                continue
            odd_name = clean_text(odd.get("name") or odd.get("en_name") or odd.get("id"))
            odds[odd_name] = {
                "odd": odd.get("odd", ""),
                "org_odd": odd.get("org_odd", ""),
                "suspended": odd.get("suspended", ""),
                "visible": odd.get("visible", ""),
            }

        market_id = str(market.get("id", ""))
        if not market_id:
            continue
        markets[market_id] = {
            "stage_id": stage_id,
            "name": market_name,
            "en_name": clean_text(market.get("en_name")),
            "round": market.get("round", ""),
            "suspended": market.get("suspended", ""),
            "visible": market.get("visible", ""),
            "return_rate": market.get("return_rate", ""),
            "odds": odds,
        }
    return markets


async def fetch_panda_match_markets(
    client: httpx.AsyncClient,
    api_base: str,
    match_id: str,
    keep_all_markets: bool = False,
) -> tuple[dict[str, dict], list[str]]:
    markets: dict[str, dict] = {}
    errors: list[str] = []
    for stage_id in (1, 2):
        try:
            payload = await fetch_json(client, api_base, f"/game/view?match_id={match_id}&stage_id={stage_id}")
            markets.update(normalize_panda_markets(payload, stage_id, keep_all_markets))
            await asyncio.sleep(0.5)
        except Exception as exc:
            errors.append(f"stage {stage_id}: {exc}")
    return markets, errors


def capture_game_request(bucket: list[dict], request) -> None:
    url = request.url
    if "/game/" not in url and "/api/" not in url:
        return
    bucket.append(
        {
            "method": request.method,
            "url": url,
            "headers": request.headers,
            "post_data": request.post_data,
        }
    )


async def capture_json_response(response, bucket: list[dict]) -> None:
    try:
        content_type = response.headers.get("content-type", "")
        if response.ok and "json" in content_type:
            bucket.append({"url": response.url, "data": await response.json()})
    except Exception:
        pass


async def enter_platform(page, platform: dict, base_url: str, timeout_ms: int = 45000) -> None:
    await goto_with_retry(page, base_url.rstrip("/"), attempts=3, timeout_ms=timeout_ms)
    await assert_not_geo_blocked(page, "business entry")
    if await looks_like_login(page):
        await page.screenshot(path="data/fetch_login_required.png", full_page=True)
        raise RuntimeError("login required; refresh data/cookies.json first")

    clicked = await click_text(page, ESPORTS_TEXT, timeout_ms, "esports nav")
    if not clicked:
        raise RuntimeError("could not find esports nav item")
    await page.wait_for_url("**/game/gaming**", timeout=timeout_ms)
    await page.wait_for_timeout(3000)
    if await looks_like_login(page):
        await page.screenshot(path="data/fetch_login_required.png", full_page=True)
        raise RuntimeError("login required; refresh data/cookies.json first")

    clicked_platform = await click_text(page, platform["name"], timeout_ms, platform["name"])
    if not clicked_platform:
        raise RuntimeError(f"could not find platform tab: {platform['name']}")
    await page.wait_for_timeout(1200)

    clicked_enter = await click_text(page, ENTER_GAME_TEXT, timeout_ms, "enter game")
    if not clicked_enter:
        raise RuntimeError(f"could not find enter button for {platform['code']}")
    await page.wait_for_timeout(15000 if platform["engine"] == "imdj" else 9000)
    if await looks_like_login(page):
        await page.screenshot(path="data/fetch_login_required.png", full_page=True)
        raise RuntimeError("login required; refresh data/cookies.json first")


async def scrape_panda_platform(
    platform: dict,
    api_payloads: list[dict],
    game_requests: list[dict],
    keep_all_markets: bool = False,
    proxy_config: dict | None = None,
) -> dict:
    api_base, game_headers = extract_panda_session(game_requests)
    log(f"  API base: {urlsplit(api_base).netloc}")

    async with httpx.AsyncClient(
        headers=game_headers,
        proxy=httpx_proxy_from_config(proxy_config),
        timeout=30.0,
        trust_env=False,
    ) as client:
        discovery_payloads = [
            await fetch_json(client, api_base, "/game/recommend"),
            await fetch_json(client, api_base, "/game/index?game_id=0&flag=1&day=1"),
            await fetch_json(client, api_base, f"/game/index?game_id={LOL_GAME_ID}&flag=1&day=1"),
        ]
        discovery_payloads.extend(item["data"] for item in api_payloads if isinstance(item.get("data"), dict))

        matches = collect_panda_matches(discovery_payloads)
        results = {}
        for match_id, match in matches.items():
            log(f"  [{match['league']}] {match['teams']}")
            markets, errors = await fetch_panda_match_markets(client, api_base, match_id, keep_all_markets)
            results[match_id] = {"match": match, "markets": markets}
            if errors:
                results[match_id]["errors"] = errors
                for error in errors:
                    log(f"    WARN: {error}")
            log(f"    Markets: {len(markets)}")
            await asyncio.sleep(0.75)

    return {
        "code": platform["code"],
        "name": platform["name"],
        "engine": platform["engine"],
        "api_base": api_base,
        "league_counts": league_counts(results),
        "matches": results,
    }


async def scrape_panda_source(
    page,
    base_url: str,
    api_payloads: list[dict],
    game_requests: list[dict],
    keep_all_markets: bool = False,
    proxy_config: dict | None = None,
) -> dict:
    fallback_errors = []
    for candidate in PANDA_CANDIDATES:
        log(f"  Trying {candidate['code']} {candidate['name']}")
        api_payloads.clear()
        game_requests.clear()
        try:
            await enter_platform(page, candidate, base_url)
            result = await scrape_panda_platform(
                candidate,
                api_payloads,
                game_requests,
                keep_all_markets,
                proxy_config,
            )
            result["code"] = "PANDA"
            result["name"] = "Panda\u7535\u7ade"
            result["engine"] = "panda"
            result["source_used"] = {
                "code": candidate["code"],
                "name": candidate["name"],
                "api_base": result.get("api_base", ""),
            }
            result["fallback_candidates"] = [
                {"code": item["code"], "name": item["name"]} for item in PANDA_CANDIDATES
            ]
            if fallback_errors:
                result["fallback_errors"] = fallback_errors
            return result
        except Exception as exc:
            error = {"code": candidate["code"], "name": candidate["name"], "error": str(exc)}
            fallback_errors.append(error)
            log(f"  WARN: {candidate['code']} failed: {exc}")

    raise RuntimeError(f"all Panda candidates failed: {fallback_errors}")


def find_imdj_launch_url(api_payloads: list[dict]) -> str:
    for payload in api_payloads:
        if "/game/api/v1/venue/launch" not in payload.get("url", ""):
            continue
        url = ((payload.get("data") or {}).get("data") or {}).get("url", "")
        if "esport.aspx" in url or "imes-" in url:
            return url
    raise RuntimeError("could not capture IMDJ launch URL")


def imdj_index_request(requests: list[dict]) -> dict:
    for request in requests:
        if "GetIndexMatchV2" in request.get("url", "") and request.get("post_data"):
            return request
    raise RuntimeError("could not capture IMDJ index request")


def imdj_headers(headers: dict) -> dict:
    skip = {"content-length", "host"}
    return {key: value for key, value in headers.items() if key.lower() not in skip}


async def post_imdj(client: httpx.AsyncClient, url: str, body: dict) -> dict:
    response = await client.post(url, json=body)
    response.raise_for_status()
    data = response.json()
    if data.get("StatusCode") not in (0, 100, None):
        raise RuntimeError(f"{url} failed: {data.get('StatusCode')} {data.get('StatusDesc')}")
    return data


def imdj_league(league: dict) -> str | None:
    return classify_text(f"{league.get('LGName', '')} {league.get('BaseLGName', '')} {league.get('BaseLGAbbr', '')}")


def collect_imdj_matches(payload: dict) -> dict[str, dict]:
    matches: dict[str, dict] = {}
    for sport in payload.get("Sport", []):
        for league in sport.get("LG", []):
            league_name = imdj_league(league)
            if not league_name:
                continue
            tournament = clean_text(league.get("LGName") or league.get("BaseLGName"))
            for parent in league.get("ParentMatch", []):
                match_id = str(parent.get("PMatchNo", ""))
                if not match_id:
                    continue
                matches[match_id] = {
                    "match_id": match_id,
                    "external_match_id": parent.get("ExtMatchId", ""),
                    "league": league_name,
                    "teams": f"{clean_text(parent.get('PHTName'))},{clean_text(parent.get('PATName'))}",
                    "team_home": clean_text(parent.get("PHTName")),
                    "team_away": clean_text(parent.get("PATName")),
                    "tournament": tournament,
                    "bo": parent.get("MatchType", ""),
                    "start_time": parent.get("PMCDate", ""),
                    "status": parent.get("GameStatus", ""),
                }
    return matches


def imdj_selection_name(selection: dict, parent: dict) -> str:
    name = clean_text(selection.get("SName"))
    name = name.replace("{TeamA}", clean_text(parent.get("PHTName")))
    name = name.replace("{TeamB}", clean_text(parent.get("PATName")))
    hdp = selection.get("HDP")
    if hdp not in ("", None, 0, 0.0):
        name = f"{name} {hdp:g}" if isinstance(hdp, (int, float)) else f"{name} {hdp}"
    return name or str(selection.get("SCode", ""))


def normalize_imdj_markets(payload: dict, keep_all_markets: bool = False) -> dict[str, dict]:
    markets: dict[str, dict] = {}
    for sport in payload.get("Sport", []):
        for league in sport.get("LG", []):
            for parent in league.get("ParentMatch", []):
                for market in parent.get("Match", []):
                    market_id = str(market.get("MatchNo", ""))
                    market_name = clean_text(market.get("GTName"))
                    if not should_keep_market(market_name, "imdj", keep_all_markets):
                        continue
                    odds = {}
                    for group_index, group in enumerate(market.get("Odds", [])):
                        for selection in group.get("SEL", []):
                            name = imdj_selection_name(selection, parent)
                            odds[name] = {
                                "odd": selection.get("Odds", ""),
                                "hdp": selection.get("HDP", ""),
                                "locked": selection.get("IsLock", ""),
                                "group": group_index,
                            }
                    markets[market_id] = {
                        "name": market_name,
                        "code": market.get("GTCode", ""),
                        "game_order": market.get("GameOrder", ""),
                        "is_live": market.get("IsLive", ""),
                        "is_parlay": market.get("IsParlay", ""),
                        "status": market.get("Status", ""),
                        "odds": odds,
                    }
    return markets


async def scrape_imdj_platform(
    context,
    platform: dict,
    api_payloads: list[dict],
    keep_all_markets: bool = False,
    proxy_config: dict | None = None,
) -> dict:
    launch_url = find_imdj_launch_url(api_payloads)
    log(f"  Launch: {urlsplit(launch_url).netloc}")

    page = await context.new_page()
    api_requests: list[dict] = []
    page.on("request", lambda request: capture_game_request(api_requests, request))
    try:
        response = await page.goto(launch_url, timeout=45000, wait_until="domcontentloaded")
        if response and response.status >= 400:
            raise RuntimeError(f"IMDJ launch failed: HTTP {response.status}")
        await page.wait_for_timeout(15000)

        index_request = imdj_index_request(api_requests)
        index_body = json.loads(index_request["post_data"])
        index_body["SportBLFilter"] = [{"SportId": 45, "BaseLGIDs": [-99]}]
        index_body["MatchCnt"] = 100
        index_body.pop("PHash", None)
        index_body.pop("Timestamp", None)
        index_body.pop("Stats", None)

        headers = imdj_headers(index_request["headers"])
        async with httpx.AsyncClient(
            headers=headers,
            proxy=httpx_proxy_from_config(proxy_config),
            timeout=30.0,
            trust_env=False,
        ) as client:
            index_payload = await post_imdj(client, index_request["url"], index_body)
            matches = collect_imdj_matches(index_payload)

            detail_url = index_request["url"].replace("GetIndexMatchV2", "GetMatchDetailsByParentV2")
            results = {}
            for match_id, match in matches.items():
                log(f"  [{match['league']}] {match['teams']}")
                detail_body = {
                    "GameCat": 1,
                    "PMatchNo": match_id,
                    "Token": index_body["Token"],
                    "Language": "chs",
                    "BettingChannel": 1,
                    "Grp": -99,
                    "GTGrpCnt": 20,
                    "Timezone": "09:00:00",
                    "TriggeredBy": 1,
                    "IsLiveStreamOn": False,
                }
                detail_payload = await post_imdj(client, detail_url, detail_body)
                markets = normalize_imdj_markets(detail_payload, keep_all_markets)
                results[match_id] = {"match": match, "markets": markets}
                log(f"    Markets: {len(markets)}")

        return {
            "code": platform["code"],
            "name": platform["name"],
            "engine": platform["engine"],
            "api_base": index_request["url"].split("/api/")[0],
            "league_counts": league_counts(results),
            "matches": results,
        }
    finally:
        await page.close()


async def scrape_imdj_with_route_fallback(
    playwright,
    context,
    platform: dict,
    api_payloads: list[dict],
    keep_all_markets: bool,
    proxy_config: dict | None,
) -> dict:
    try:
        result = await scrape_imdj_platform(
            context,
            platform,
            api_payloads,
            keep_all_markets,
            proxy_config,
        )
        result["route"] = "proxy" if proxy_config else "direct"
        return result
    except Exception as route_error:
        if not proxy_config:
            raise
        route_error_message = str(route_error)
        log(f"  WARN: configured proxy failed for IMDJ: {route_error_message}; retrying direct")

    direct_browser = await playwright.chromium.launch(channel="chrome", headless=True)
    try:
        direct_context = await direct_browser.new_context(
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
        )
        result = await scrape_imdj_platform(
            direct_context,
            platform,
            api_payloads,
            keep_all_markets,
            None,
        )
    finally:
        await direct_browser.close()

    result["route"] = "direct"
    result["fallback_errors"] = [route_error_message]
    return result


def league_counts(results: dict) -> dict:
    return {
        "LPL": sum(1 for item in results.values() if item["match"]["league"] == "LPL"),
        "LCK": sum(1 for item in results.values() if item["match"]["league"] == "LCK"),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch LPL/LCK esports odds.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="manual business-domain override")
    parser.add_argument("--landing-url", default=DEFAULT_LANDING_URL)
    parser.add_argument("--resolved-entry", default=DEFAULT_RESOLVED_ENTRY)
    parser.add_argument("--profile", default=PROFILE_DIR)
    parser.add_argument("--cookies", default=COOKIE_FILE, help="cookie JSON to load; pass empty string to skip")
    parser.add_argument("--proxy-server", default=os.getenv("ODDS_PROXY_SERVER", ""))
    parser.add_argument("--proxy-username", default=os.getenv("ODDS_PROXY_USERNAME", ""))
    parser.add_argument("--proxy-password", default=os.getenv("ODDS_PROXY_PASSWORD", ""))
    parser.add_argument(
        "--all",
        action="store_true",
        help="keep all raw markets instead of the default model-focused market filter",
    )
    return parser.parse_args()


def should_keep_all_markets(args: argparse.Namespace) -> bool:
    return args.all or os.getenv("KEEP_ALL", "").strip().lower() in {"1", "true", "yes"}


async def save_entry_debug(page, label: str) -> dict:
    Path("data").mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshot = Path("data") / f"fetch_{label}_{ts}.png"
    text_file = Path("data") / f"fetch_{label}_{ts}.txt"
    try:
        await page.screenshot(path=str(screenshot), full_page=True)
    except Exception:
        screenshot = None
    try:
        text = await page.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:
        text = ""
    text_file.write_text(text, encoding="utf-8", errors="replace")
    return {"screenshot": str(screenshot) if screenshot else "", "text": str(text_file)}


def empty_platform_errors(error: str) -> dict:
    return {
        "PANDA": {
            "code": "PANDA",
            "name": "Panda\u7535\u7ade",
            "engine": "panda",
            "fallback_candidates": [
                {"code": item["code"], "name": item["name"]} for item in PANDA_CANDIDATES
            ],
            "error": error,
            "matches": {},
        },
        "IMDJ": {
            "code": IMDJ_PLATFORM["code"],
            "name": IMDJ_PLATFORM["name"],
            "engine": IMDJ_PLATFORM["engine"],
            "error": error,
            "matches": {},
        },
    }


def platform_metrics(data: dict) -> dict:
    matches = data.get("matches", {}) or {}
    market_count = 0
    selection_count = 0
    valid_odds_count = 0
    invalid_odds_count = 0
    empty_market_matches = 0
    match_error_count = 0

    for item in matches.values():
        markets = item.get("markets", {}) or {}
        if not markets:
            empty_market_matches += 1
        market_count += len(markets)
        if item.get("errors"):
            match_error_count += 1
        for market in markets.values():
            selections = market.get("odds", {}) or {}
            selection_count += len(selections)
            for selection in selections.values():
                try:
                    odd = float(selection.get("odd"))
                except (TypeError, ValueError):
                    invalid_odds_count += 1
                    continue
                if math.isfinite(odd) and odd > 1.0:
                    valid_odds_count += 1
                else:
                    invalid_odds_count += 1

    return {
        "league_counts": data.get("league_counts", league_counts(matches)),
        "match_count": len(matches),
        "market_count": market_count,
        "selection_count": selection_count,
        "valid_odds_count": valid_odds_count,
        "invalid_odds_count": invalid_odds_count,
        "empty_market_matches": empty_market_matches,
        "match_error_count": match_error_count,
        "error": str(data.get("error", "")),
    }


def odds_summary(platforms: dict) -> dict:
    summary = {code: platform_metrics(data) for code, data in platforms.items()}
    summary["totals"] = {
        key: sum(int(item.get(key, 0)) for item in summary.values())
        for key in (
            "match_count",
            "market_count",
            "selection_count",
            "valid_odds_count",
            "invalid_odds_count",
            "empty_market_matches",
            "match_error_count",
        )
    }
    return summary


def assess_odds_quality(platforms: dict) -> tuple[str, list[str]]:
    summary = odds_summary(platforms)
    totals = summary["totals"]
    reasons: list[str] = []

    if totals["valid_odds_count"] == 0:
        reasons.append("no valid odds were collected")
        return "failed", reasons

    for code in ("PANDA", "IMDJ"):
        metrics = summary.get(code, {})
        if metrics.get("error"):
            reasons.append(f"{code} failed: {metrics['error']}")
        elif not metrics.get("valid_odds_count"):
            reasons.append(f"{code} returned no valid odds")
        if metrics.get("empty_market_matches"):
            reasons.append(f"{code} has {metrics['empty_market_matches']} matches without markets")
        if metrics.get("match_error_count"):
            reasons.append(f"{code} has {metrics['match_error_count']} matches with market errors")
        if metrics.get("invalid_odds_count"):
            reasons.append(f"{code} has {metrics['invalid_odds_count']} invalid odds")

    return ("partial", reasons) if reasons else ("complete", [])


async def main() -> None:
    args = parse_args()
    keep_all_markets = should_keep_all_markets(args)
    log(f"Market mode: {'all raw markets' if keep_all_markets else 'filtered model markets'}")

    async with async_playwright() as playwright:
        launch_options = {
            "user_data_dir": PROFILE_DIR,
            "headless": True,
            "channel": "chrome",
            "viewport": {"width": 1920, "height": 1080},
            "locale": "zh-CN",
        }
        proxy_config = proxy_config_from_args(args)
        if proxy_config:
            launch_options["proxy"] = proxy_config
            log(f"Using proxy: {safe_proxy_label(proxy_config['server'])}")

        launch_options["user_data_dir"] = args.profile
        context = await playwright.chromium.launch_persistent_context(**launch_options)
        page = context.pages[0] if context.pages else await context.new_page()

        api_payloads: list[dict] = []
        game_requests: list[dict] = []
        context.on("request", lambda request: capture_game_request(game_requests, request))
        context.on("response", lambda response: asyncio.create_task(capture_json_response(response, api_payloads)))

        loaded_cookies = 0
        if args.cookies:
            loaded_cookies = await load_cookies(context, args.cookies)
        log(f"Loaded {loaded_cookies} cookies")

        entry = {
            "landing_url": args.landing_url,
            "base_url": "",
            "resolved_entry_file": args.resolved_entry,
            "proxy_server": safe_proxy_label(args.proxy_server),
        }
        try:
            page, base_url = await resolve_entry_page(
                page,
                landing_url=args.landing_url,
                resolved_entry_file=args.resolved_entry,
                attempts=3,
                timeout_ms=45000,
                base_url=args.base_url,
            )
            entry["base_url"] = base_url
            log(f"Resolved entry: {base_url}")
        except GeoBlockedError as exc:
            debug = await save_entry_debug(page, "geo_blocked")
            error = f"geo_blocked: {exc}"
            log(f"  ERROR: {error}")
            platforms = empty_platform_errors(error)
            out = {
                "schema_version": "1.1",
                "run_status": "failed",
                "scraped_at": now_iso(),
                "timezone": "Asia/Seoul",
                "entry": {**entry, "error": error, "debug": debug},
                "platforms": platforms,
                "summary": odds_summary(platforms),
                "quality_warnings": [error],
            }
            out_path = timestamped_json_path("lpl_lck_odds_failed")
            atomic_write_json(out_path, out)
            log(f"\nSaved failure diagnostic: {out_path}")
            await context.close()
            raise SystemExit(2)
        except Exception as exc:
            debug = await save_entry_debug(page, "entry_failed")
            error = f"entry_failed: {exc}"
            log(f"  ERROR: {error}")
            platforms = empty_platform_errors(error)
            out = {
                "schema_version": "1.1",
                "run_status": "failed",
                "scraped_at": now_iso(),
                "timezone": "Asia/Seoul",
                "entry": {**entry, "error": error, "debug": debug},
                "platforms": platforms,
                "summary": odds_summary(platforms),
                "quality_warnings": [error],
            }
            out_path = timestamped_json_path("lpl_lck_odds_failed")
            atomic_write_json(out_path, out)
            log(f"\nSaved failure diagnostic: {out_path}")
            await context.close()
            raise SystemExit(2)

        platforms = {}

        log("\n=== PANDA Panda\u7535\u7ade ===")
        try:
            platforms["PANDA"] = await scrape_panda_source(
                page,
                base_url,
                api_payloads,
                game_requests,
                keep_all_markets,
                proxy_config,
            )
        except Exception as exc:
            log(f"  ERROR: {exc}")
            platforms["PANDA"] = {
                "code": "PANDA",
                "name": "Panda\u7535\u7ade",
                "engine": "panda",
                "fallback_candidates": [
                    {"code": item["code"], "name": item["name"]} for item in PANDA_CANDIDATES
                ],
                "error": str(exc),
                "matches": {},
            }

        log(f"\n=== {IMDJ_PLATFORM['code']} {IMDJ_PLATFORM['name']} ===")
        api_payloads.clear()
        game_requests.clear()
        try:
            await enter_platform(page, IMDJ_PLATFORM, base_url)
            platforms["IMDJ"] = await scrape_imdj_with_route_fallback(
                playwright,
                context,
                IMDJ_PLATFORM,
                api_payloads,
                keep_all_markets,
                proxy_config,
            )
        except Exception as exc:
            log(f"  ERROR: {exc}")
            platforms["IMDJ"] = {
                "code": IMDJ_PLATFORM["code"],
                "name": IMDJ_PLATFORM["name"],
                "engine": IMDJ_PLATFORM["engine"],
                "error": str(exc),
                "matches": {},
            }

        run_status, quality_warnings = assess_odds_quality(platforms)
        out = {
            "schema_version": "1.1",
            "run_status": run_status,
            "scraped_at": now_iso(),
            "timezone": "Asia/Seoul",
            "entry": entry,
            "platforms": platforms,
            "summary": odds_summary(platforms),
            "quality_warnings": quality_warnings,
        }

        if run_status == "failed":
            out_path = timestamped_json_path("lpl_lck_odds_failed")
            atomic_write_json(out_path, out)
            log(f"\nSaved failure diagnostic: {out_path}")
            await context.close()
            raise SystemExit(2)

        prefix = "lpl_lck_odds_deduped" if run_status == "complete" else "lpl_lck_odds_partial"
        out_path = timestamped_json_path(prefix)
        atomic_write_json(out_path, out)
        log(f"\nSaved: {out_path}")
        if quality_warnings:
            for warning in quality_warnings:
                log(f"  QUALITY: {warning}")
        await context.close()
        if run_status == "partial":
            raise SystemExit(3)


def cli() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    cli()
