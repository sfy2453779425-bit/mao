"""
直接 API 探索 — 找到 LOL/LPL/LCK 的盘口数据接口
不需要登录，不需要浏览器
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
    base = "https://www.st0ad9.vip:8663"
    ext_base = "https://bkapi4.pumanyz.com"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Referer": base,
    }

    results = {}

    async with httpx.AsyncClient(timeout=15, headers=headers, verify=False) as client:

        # ===== 主站 API =====
        main_apis = [
            "/site/api/v1/video/hotLive/odds",
            "/site/api/v1/video/hotLive/odds?sportType=LOL",
            "/site/api/v1/video/hotLive/odds?sportType=ESPORTS",
            "/site/api/v1/video/hotLive/odds?sportType=1",
            "/site/api/v1/video/hotLive/list",
            "/site/api/v1/video/hotLive/list?sportType=LOL",
            "/site/api/v1/video/hotLive/list?sportType=ESPORTS",
            "/site/api/v1/video/customAnchorList",
            "/site/api/v1/video/anchorTypes",
            "/site/api/v1/site/venue/sort",
            "/game/api/v1/venue/queryGameAppByType",
            "/game/api/v1/venue/launch",
            # 可能的电竞 API
            "/sact/api/v1/signProThird/info",
            "/act/api/v1/advertising/queryBannerList",
            # 盘口相关
            "/api/v1/odds/list",
            "/api/v1/match/list",
            "/api/v1/esports/odds",
            "/api/v1/esports/match",
        ]

        for path in main_apis:
            url = base + path
            try:
                r = await client.get(url)
                log(f"[{r.status_code}] {path}")
                if r.status_code == 200:
                    try:
                        data = r.json()
                        results[url] = data
                        s = json.dumps(data, ensure_ascii=False)[:400]
                        log(f"  -> {s}")
                    except Exception:
                        results[url] = r.text[:500]
                        log(f"  -> text: {r.text[:200]}")
            except Exception as e:
                log(f"[ERR] {path}: {e}")

        # ===== 外部 API (bkapi4.pumanyz.com) =====
        ext_apis = [
            "/video/v1/yfv/anchor/yb.txt",
            "/video/v1/yfv/anchor/yb.txt?sportType=LOL",
            "/video/v1/yfv/anchor/yb.txt?sportType=ESPORTS",
            "/video/v1/yfv/anchor/yb.txt?sportType=2",
            "/video/v1/match/list",
            "/video/v1/match/list?sportType=LOL",
            "/video/v1/match/list?sportType=ESPORTS",
            "/video/v1/odds/list",
            "/video/v1/esports/list",
        ]

        for path in ext_apis:
            url = ext_base + path
            try:
                r = await client.get(url)
                log(f"[{r.status_code}] {url}")
                if r.status_code == 200:
                    try:
                        data = r.json()
                        results[url] = data
                        s = json.dumps(data, ensure_ascii=False)
                        # 搜索 LPL/LCK
                        found = []
                        if "lpl" in s.lower() or "lck" in s.lower():
                            found.append("LPL/LCK KEYWORD")
                        if "英雄联盟" in s:
                            found.append("LOL")
                        log(f"  -> {s[:500]}")
                        if found:
                            log(f"  *** {found} ***")
                    except Exception:
                        results[url] = r.text[:1000]
                        log(f"  -> {r.text[:300]}")
            except Exception as e:
                log(f"[ERR] {url}: {e}")

    # 保存
    Path("./data").mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = f"data/api_discovery_{ts}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    log(f"\nSaved: {out_path}")
    log(f"Total APIs with data: {len(results)}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
