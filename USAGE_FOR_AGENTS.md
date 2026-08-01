# LPL/LCK Odds Data Usage For Agents

## Workspace

```text
D:\lol_scraper
```

## Network Requirement

Run login and collection from an exit IP currently accepted by the site. Region
labels alone are not sufficient: China/Hong Kong cloud and VPN IP ranges can
also be blocked. Treat `geo_blocked` as a route/IP problem, not a parser problem.

Prefer one stable exit for manual Chrome, Playwright, and follow-up API calls.
Free or rotating proxies often change reputation or exit between login and API
requests and should not be used for production collection.

## Main Files

```text
D:\lol_scraper\fetch_full_odds.py
```

Main entry point. It discovers the current business domain from
`https://www.ky-sport.com/`, enters the esports venues, fetches only LPL/LCK
matches, dedupes the Panda skins, and writes JSON output. Use `--base-url` only
as a manual override.

```text
D:\lol_scraper\fetch_results.py
```

Independent results recorder. It reads the latest valid odds snapshot by default,
matches the tracked LPL/LCK games against Leaguepedia Cargo data, and writes a
separate `lpl_lck_results_YYYYMMDD_HHMMSS_ffffff.json` file.
If Leaguepedia is unavailable or has stale unfinished rows, it falls back to
GOL.gg. GOL tournament candidates are inferred from the tracked odds event/date;
manual `LPL=name` and `LCK=name` overrides are also supported.

```text
D:\lol_scraper\stable_enter.py
```

Shared helper for stable site entry, landing discovery, cookie loading, retry
navigation, geo-block detection, and venue clicks. Do not run this directly for
data except when diagnosing entry health.

```text
D:\lol_scraper\refresh_login.py
```

Visible-browser login refresher. Run this when cookies expire. It opens normal
Chrome at `https://www.ky-sport.com/`; click the web entry button, finish
login/CAPTCHA, then export cookies. Export backs up the previous cookie file,
saves fresh cookies to `D:\lol_scraper\data\cookies.json`, and records the
current business domain in `D:\lol_scraper\data\resolved_entry.json` when a
business-domain tab is open. The login window is a normal Chrome process, not a
Playwright-controlled page, because the site can reject automation-controlled
login attempts.

```text
D:\lol_scraper\data\cookies.json
```

Saved login cookies. If the scraper reports login required, refresh this file first.

```text
D:\lol_scraper\data\resolved_entry.json
```

Latest discovered business-domain origin. It is written by landing discovery and
by `refresh_login.py --export` when the manual Chrome window is on the business
domain. This file is diagnostic/cache data; the default odds run still starts
from `https://www.ky-sport.com/`.

## Output Files

Complete odds runs write:

```text
D:\lol_scraper\data\lpl_lck_odds_deduped_YYYYMMDD_HHMMSS_ffffff.json
```

Partial and failed runs are separated so downstream model connectors do not
mistake them for complete cross-platform snapshots:

```text
D:\lol_scraper\data\lpl_lck_odds_partial_YYYYMMDD_HHMMSS_ffffff.json
D:\lol_scraper\data\lpl_lck_odds_failed_YYYYMMDD_HHMMSS_ffffff.json
```

Results runs write:

```text
D:\lol_scraper\data\lpl_lck_results_YYYYMMDD_HHMMSS_ffffff.json
```

Incomplete result coverage writes `lpl_lck_results_partial_*.json`; source
failure writes `lpl_lck_results_failed_*.json`. Neither should be consumed as a
complete settlement snapshot.

If both Leaguepedia and the GOL.gg fallback fail before any result rows are loaded,
the script writes:

```text
D:\lol_scraper\data\lpl_lck_results_failed_YYYYMMDD_HHMMSS_ffffff.json
```

Do not treat `lpl_lck_results_failed_*.json` as a usable result snapshot.

## Run Commands

Default mode, recommended for downstream agents:

```powershell
cd D:\lol_scraper
python fetch_full_odds.py
```

Manual business-domain override, only if `data\resolved_entry.json` is known to
be current:

```powershell
cd D:\lol_scraper
python fetch_full_odds.py --base-url https://resolved-business-domain.example
```

Run through a fixed accepted proxy:

```powershell
cd D:\lol_scraper
python refresh_login.py --open --proxy-server socks5://HOST:PORT
# click the web entry button, finish login/CAPTCHA
python refresh_login.py --export
python fetch_full_odds.py --proxy-server socks5://HOST:PORT
```

For an authenticated proxy, pass credentials to the Playwright crawler:

```powershell
cd D:\lol_scraper
python fetch_full_odds.py --proxy-server http://HOST:PORT --proxy-username USER --proxy-password PASS
```

Environment-variable form:

```powershell
$env:ODDS_PROXY_SERVER='socks5://HOST:PORT'
$env:ODDS_PROXY_USERNAME='USER'
$env:ODDS_PROXY_PASSWORD='PASS'
python fetch_full_odds.py
```

Normal Chrome may still show a proxy authentication prompt during
`refresh_login.py --open`; enter the proxy credentials manually there if needed.

Fetch results for the latest valid odds snapshot:

```powershell
cd D:\lol_scraper
python fetch_results.py
```

Fetch results for a specific odds file or KST date:

```powershell
cd D:\lol_scraper
python fetch_results.py --odds data\lpl_lck_odds_deduped_20260603_115943.json
python fetch_results.py --date 2026-06-03
```

`--date` uses Leaguepedia's schedule for that KST date as the primary match list,
then attaches PANDA/IMDJ source IDs when the odds snapshot contains the same match.
This is the right mode for completed matches that are no longer listed in the
latest odds file.
When Leaguepedia is rate-limited, `--date` falls back to GOL.gg matchlists and can
still record series scores plus per-game rows when GOL.gg has the completed match.
If automatic event inference does not match GOL's spelling, provide an explicit
override:

```powershell
python fetch_results.py --date 2026-08-01 `
  --gol-tournament "LPL=LPL 2026 Split 3" `
  --gol-tournament "LCK=LCK 2026 Rounds 3-5"
```

If the scraper reports login required:

```powershell
cd D:\lol_scraper
python refresh_login.py --open
# click the web entry button, then finish login/CAPTCHA in the normal Chrome window
python refresh_login.py --export
python fetch_full_odds.py
```

On a new machine:

```powershell
cd D:\lol_scraper
python -m pip install -r requirements.txt
python -m playwright install chromium
python refresh_login.py --open
# click the web entry button, finish login/CAPTCHA
python refresh_login.py --export
python fetch_full_odds.py
python fetch_results.py --date 2026-06-04
```

On auth failure, `fetch_full_odds.py` writes `lpl_lck_odds_failed_YYYYMMDD_HHMMSS_ffffff.json`
instead of a `lpl_lck_odds_deduped_*.json` file, so downstream connectors do not
mistake a failed login snapshot for valid odds data.

On entry/network failure, `fetch_full_odds.py` also writes a failed odds file.
Check the top-level `entry` object:

```json
{
  "entry": {
    "landing_url": "https://www.ky-sport.com/",
    "base_url": "",
    "resolved_entry_file": "data/resolved_entry.json",
    "error": "geo_blocked: ..."
  }
}
```

`geo_blocked` means the current IP/location is blocked. `entry_failed` means the
landing page could not resolve a usable business entry, for example a Cloudflare
520 page.

Full raw mode, only for debugging or rebuilding the filter:

```powershell
cd D:\lol_scraper
python fetch_full_odds.py --all
```

Equivalent full raw mode with environment variable:

```powershell
cd D:\lol_scraper
$env:KEEP_ALL='1'
python fetch_full_odds.py
```

## Logical Data Sources

The output has two logical platform blocks:

```text
platforms.PANDA
platforms.IMDJ
```

`PANDA` is the shared Panda esports source. The main site exposes it as two skins:

```text
YBDJ = 开云电竞, primary
DBDJ = DB电竞, fallback only
```

YBDJ and DBDJ are the same underlying Panda data. The scraper uses YBDJ first and only tries DBDJ if YBDJ fails. Do not treat them as two independent platforms in downstream analysis.

`IMDJ = 电竞牛` is a separate source and should be consumed separately.

## Default Market Filter

Default output is intentionally filtered for model consumption.

PANDA keeps these market families:

```text
击杀总数大小
击杀让分
比赛时间大小
单局 - 获胜
总比赛胜利, if present
让局, if present
总局数, if present
第一局胜利, if present
```

IMDJ keeps:

```text
总比赛胜利
让局
总局数
第一局胜利
```

The filter removes combo markets and noisy resource/building/economy/event props, including names containing:

```text
+
小龙 / 亚龙 / 元素龙 / 巨龙 / 纳什 / 男爵 / 先锋 / 峡谷 / 巢虫
第一滴血 / 首杀 / 第二次击杀 / 第三次击杀 / 第四次击杀 / 哪个位置
防御塔 / 水晶 / 高地
经济 / 金钱
单双
英雄 / 存活 / 阵亡
分钟) / 分钟）
```

Use `--all` or `KEEP_ALL=1` if an agent needs the unfiltered raw market set.

## JSON Shape

Top level:

```json
{
  "schema_version": "1.1",
  "run_status": "complete",
  "scraped_at": "2026-08-01T09:19:50+09:00",
  "timezone": "Asia/Seoul",
  "platforms": {
    "PANDA": {},
    "IMDJ": {}
  },
  "summary": {}
}
```

## Results JSON Shape

Results are stored separately from odds:

```json
{
  "schema_version": "1.1",
  "run_status": "complete",
  "scraped_at": "2026-08-01T12:30:00+09:00",
  "source_odds_file": "D:\\lol_scraper\\data\\lpl_lck_odds_deduped_20260603_115943.json",
  "timezone": "Asia/Seoul",
  "summary": {
    "match_count": 3,
    "final_count": 0,
    "pending_count": 3,
    "league_counts": {
      "LPL": 2,
      "LCK": 1
    }
  },
  "matches": [],
  "errors": []
}
```

Each result match has:

```json
{
  "league": "LPL",
  "status": "scheduled",
  "teams": {
    "team1": "EDward Gaming",
    "team2": "Bilibili Gaming"
  },
  "score": {},
  "winner": "",
  "scheduled_utc": "2026-06-03T09:00:00Z",
  "scheduled_kst": "2026-06-03T18:00:00+09:00",
  "bo": 5,
  "source_ids": {
    "leaguepedia_match_id": "LPL/2026 Season/Split 2 Playoffs_Round 1_2",
    "panda_match_id": "5460841374016538",
    "imdj_match_id": "40372994"
  },
  "games": [],
  "warnings": []
}
```

`status` is one of `scheduled`, `live`, `final`, or `unknown`. Final matches include
series score, winner, and per-game rows when Leaguepedia `ScoreboardGames` data is available.

Per platform:

```json
{
  "code": "PANDA",
  "name": "Panda电竞",
  "engine": "panda",
  "api_base": "https://...",
  "league_counts": {
    "LPL": 3,
    "LCK": 0
  },
  "matches": {},
  "source_used": {
    "code": "YBDJ",
    "name": "开云电竞",
    "api_base": "https://..."
  },
  "fallback_candidates": [
    {"code": "YBDJ", "name": "开云电竞"},
    {"code": "DBDJ", "name": "DB电竞"}
  ]
}
```

`IMDJ` does not use `source_used` because it is already a distinct platform.

Per match:

```json
{
  "match": {
    "match_id": "5451920513942529",
    "league": "LPL",
    "teams": "AL,西安WE",
    "tournament": "LPL 中国职业联赛 - 第二赛段季后赛",
    "bo": 5,
    "start_time": 1780304400
  },
  "markets": {}
}
```

PANDA market:

```json
{
  "stage_id": 1,
  "name": "击杀总数大小",
  "en_name": "Total Kills",
  "round": 1,
  "suspended": 0,
  "visible": 1,
  "return_rate": 95.5,
  "odds": {
    "大于>28.5": {
      "odd": "1.751",
      "org_odd": "1.751",
      "suspended": 0,
      "visible": 1
    }
  }
}
```

IMDJ market:

```json
{
  "name": "BO5 总比赛胜利",
  "code": "SeriesWin",
  "game_order": 0,
  "is_live": false,
  "is_parlay": true,
  "status": 1,
  "odds": {
    "Anyone's Legend": {
      "odd": 1.186,
      "hdp": 0.0,
      "locked": false,
      "group": 0
    }
  }
}
```

## Data Quality Gate

Every maintained output includes `schema_version`, `run_status`, and quality
metadata. `complete` means the collected rows passed structural checks;
`partial` means at least one platform/source failed, a match has no markets, an
odd is invalid, a result could not be linked, or a final lacks details;
`failed` means no valid odds or no usable result source was available.

The command exit codes are `0=complete`, `3=partial`, and `2=failed`. Do not
interpret a nonzero exit code as permission to reuse an older snapshot silently.

## Agent Notes

- Prefer the latest filtered `lpl_lck_odds_deduped_*.json` for model input.
- Prefer the latest `lpl_lck_results_*.json` for recorded match results.
- Treat `lpl_lck_odds_partial_*.json` and `lpl_lck_results_partial_*.json` as
  explicit-review inputs, never as automatic cross-platform/settlement evidence.
- Ignore `lpl_lck_results_failed_*.json`; those are diagnostics for failed result crawls.
- Ignore `lpl_lck_odds_failed_*.json` for model input; those are diagnostics for
  failed entry/login/platform runs.
- Read `platforms.PANDA.matches` and `platforms.IMDJ.matches`; do not split Panda back into YBDJ and DBDJ.
- `LCK` can be `0` when no current LCK matches are listed by the source.
- If a run fails at login, run `python refresh_login.py --open`, click the web
  entry, finish login in the normal Chrome window, then run
  `python refresh_login.py --export`.
- If `entry.error` starts with `geo_blocked`, change to an exit IP accepted by
  the site. A China/Hong Kong label does not guarantee that a cloud/VPN range is accepted.
- If `entry.error` starts with `entry_failed`, inspect `data\entry_failed_*.txt`
  or `data\fetch_entry_failed_*.txt`; the landing page did not expose a usable
  business-domain entry in that environment.
- If an agent needs every market for audit/debug, run `python fetch_full_odds.py --all` and consume the newest output file.
- `fetch_results.py` uses Leaguepedia Cargo as the main result source, falls back to GOL.gg when Leaguepedia is unavailable, and keeps source-platform IDs for cross-checking.
- Use `python fetch_results.py --date YYYY-MM-DD` when you need all results for a completed date, including matches no longer shown by the betting platform.
