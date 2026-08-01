# LPL/LCK Odds Scraper

Windows/Python collector for LPL and LCK esports odds and match results.

## Supported workflow

The maintained entry points are:

```text
fetch_full_odds.py  Fetch PANDA and IMDJ odds
fetch_results.py    Fetch series and per-game results
refresh_login.py    Open normal Chrome and export login cookies
stable_enter.py     Diagnose landing, login, and venue entry
```

Other root-level Python files are retained legacy experiments. Do not use them
for production collection unless you are intentionally debugging an old flow.

## Install

```powershell
cd D:\lol_scraper
python -m pip install -r requirements.txt
python -m playwright install chromium
```

Python 3.11 or newer is required. To run legacy experiments that use pandas or
PyYAML, install `requirements-legacy.txt` instead.

## Login and fetch

```powershell
python refresh_login.py --open
# Complete login/CAPTCHA in the normal Chrome window.
python refresh_login.py --export
python fetch_full_odds.py
python fetch_results.py --date YYYY-MM-DD
```

The target site can restrict regions and hosting/VPN IP ranges. A login or
entry failure is recorded as `failed`; a one-platform or incomplete fetch is
recorded as `partial` and returns exit code 3.

## Output safety

```text
lpl_lck_odds_deduped_*.json     Complete odds snapshot
lpl_lck_odds_partial_*.json     Usable but incomplete odds snapshot
lpl_lck_odds_failed_*.json      Failure diagnostic
lpl_lck_results_*.json          Complete results snapshot
lpl_lck_results_partial_*.json  Incomplete result coverage
lpl_lck_results_failed_*.json   Result-source failure diagnostic
```

Only complete `deduped` odds files should be selected automatically by betting
or model pipelines. Partial files require an explicit decision and are not
cross-platform confirmation. Files are written atomically and include
`schema_version`, `run_status`, quality counts, warnings, and source status.

Detailed JSON fields, proxy options, and agent integration notes are documented
in `USAGE_FOR_AGENTS.md`.

## Verify

```powershell
python -m unittest discover -s tests -v
python -m compileall -q .
python -m pip check
```
