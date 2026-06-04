"""
带 Cookie 调用电竞/盘口 API
"""
import json
import sys
import io
from datetime import datetime
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import httpx


def log(msg):
    print(msg, flush=True)


async def main():
    # 加载 cookies
    with open("data/cookies.json") as f:
        saved_cookies = json.load(f)

    base = "https://www.st0ad9.vip:8663"

    # 构建 cookie header
    cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in saved_cookies)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Cookie": cookie_str,
        "X-API-TOKEN": next((c["value"] for c in saved_cookies if c["name"] == "X-API-TOKEN"), ""),
        "X-API-UUID": next((c["value"] for c in saved_cookies if c["name"] == "X-API-UUID"), ""),
    }

    results = {}

    async with httpx.AsyncClient(timeout=20, headers=headers, verify=False, follow_redirects=True) as client:

        # 关键 API 列表（重点电竞/盘口）
        apis = [
            # 盘口
            "/site/api/v1/video/hotLive/odds",
            "/site/api/v1/video/hotLive/list",
            # 场馆/游戏
            "/game/api/v1/venue/queryGameAppByType",
            "/game/api/v1/venue/launch",
            "/site/api/v1/site/venue/sort",
            # 配置
            "/site/api/v1/configuration/preInfo",
            # 用户
            "/site/api/v1/user/register/stop",
            # 广告
            "/act/api/v1/advertising/queryBannerList",
            "/act/api/v1/advertising/getMyDiscountAd",
            "/act/api/v1/advertising/queryWebSponsoredImage",
            # 直播
            "/site/api/v1/video/customAnchorList",
            "/site/api/v1/video/anchorTypes",
            # 通知
            "/site/api/v1/advertising/queryNoticeList",
            # 博彩面板
            "/site/api/v1/site/sitePcBottom/querySitePcBottomList",
            "/site/api/v1/site/naming/list",
            # 额外尝试
            "/api/json-cache/y-h5-main:ky:prod:platformCounts",
        ]

        for path in apis:
            url = base + path
            try:
                r = await client.get(url)
                status = r.status_code
                if status == 200:
                    try:
                        data = r.json()
                        results[url] = data
                        s = json.dumps(data, ensure_ascii=False)
                        log(f"[{status}] {path}")
                        log(f"  -> {s[:500]}")

                        # 搜索 LPL/LCK
                        if any(kw in s.lower() for kw in ["lol", "lpl", "lck", "英雄联盟", "esport", "league of legend"]):
                            log(f"  *** ESPORTS/LOL/LPL/LCK FOUND ***")
                    except json.JSONDecodeError:
                        results[url] = r.text[:500]
                        log(f"[{status}] {path} -> text({len(r.text)} chars)")
                else:
                    log(f"[{status}] {path}")
            except Exception as e:
                log(f"[ERR] {path}: {e}")

        # 尝试带参数的电竞 API
        esports_params = [
            ("/site/api/v1/video/hotLive/odds", {"sportType": "LOL"}),
            ("/site/api/v1/video/hotLive/odds", {"sportType": "ESPORTS"}),
            ("/site/api/v1/video/hotLive/odds", {"sportType": "2"}),
            ("/site/api/v1/video/hotLive/list", {"sportType": "LOL"}),
            ("/site/api/v1/video/hotLive/list", {"sportType": "ESPORTS"}),
            ("/game/api/v1/venue/queryGameAppByType", {"type": "ESPORTS"}),
            ("/game/api/v1/venue/queryGameAppByType", {"type": "LOL"}),
        ]

        log("\n--- With params ---")
        for path, params in esports_params:
            url = base + path
            try:
                r = await client.get(url, params=params)
                if r.status_code == 200:
                    data = r.json()
                    results[f"{url}?{json.dumps(params)}"] = data
                    s = json.dumps(data, ensure_ascii=False)
                    log(f"[{r.status_code}] {path} {params}")
                    log(f"  -> {s[:500]}")
                else:
                    log(f"[{r.status_code}] {path} {params}")
            except Exception as e:
                log(f"[ERR] {path} {params}: {e}")

    # 保存
    Path("./data").mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = f"data/api_cookies_{ts}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    log(f"\nSaved: {out_path} ({len(results)} APIs with data)")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
