"""Fetch and record LPL/LCK match results for tracked odds files.

This script does not modify odds outputs. It reads the latest valid
``lpl_lck_odds_deduped_*.json`` by default, matches its LPL/LCK games against
Leaguepedia Cargo data, and writes a separate timestamped results file.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin
from urllib.request import Request, urlopen


DATA_DIR = Path("data")
ODDS_PATTERN = "lpl_lck_odds_deduped_*.json"
RESULTS_PATTERN = "lpl_lck_results_{timestamp}.json"
FAILED_RESULTS_PATTERN = "lpl_lck_results_failed_{timestamp}.json"
LEAGUEPEDIA_API = "https://lol.fandom.com/api.php"
GOL_BASE = "https://gol.gg"
GOL_TOURNAMENTS = {
    "LPL": "LPL 2026 Split 2 Playoffs",
    "LCK": "LCK 2026 Road to MSI",
}
KST = timezone(timedelta(hours=9), "Asia/Seoul")
UTC = timezone.utc
LEAGUES = {"LPL", "LCK"}
REQUEST_INTERVAL_SECONDS = 2.0
RATE_LIMIT_SLEEP_SECONDS = 60.0
MAX_ATTEMPTS = 3


TEAM_ALIASES = {
    "al": "anyones legend",
    "anyoneslegend": "anyones legend",
    "anyone'slegend": "anyones legend",
    "anyone's legend": "anyones legend",
    "we": "team we",
    "teamwe": "team we",
    "西安we": "team we",
    "tt": "thundertalk gaming",
    "thundertalkgaming": "thundertalk gaming",
    "thunder talk gaming": "thundertalk gaming",
    "lgd": "lgd gaming",
    "lgdgaming": "lgd gaming",
    "edg": "edward gaming",
    "edwardgaming": "edward gaming",
    "edward gaming": "edward gaming",
    "blg": "bilibili gaming",
    "bilibili": "bilibili gaming",
    "bilibiligaming": "bilibili gaming",
    "bilibili gaming": "bilibili gaming",
    "blg星纪魅族": "bilibili gaming",
    "tes": "top esports",
    "topesports": "top esports",
    "top esports": "top esports",
    "dk": "dplus kia",
    "dpluskia": "dplus kia",
    "dplus kia": "dplus kia",
    "brion": "hanjin brion",
    "bro": "hanjin brion",
    "hanjinbrion": "hanjin brion",
    "hanjin brion": "hanjin brion",
    "hle": "hanwha life esports",
    "hanwhalifeesports": "hanwha life esports",
    "hanwha life esports": "hanwha life esports",
    "t1": "t1",
}

CANONICAL_TEAM_DISPLAY = {
    "anyones legend": "Anyone's Legend",
    "team we": "Team WE",
    "thundertalk gaming": "ThunderTalk Gaming",
    "lgd gaming": "LGD Gaming",
    "edward gaming": "EDward Gaming",
    "bilibili gaming": "Bilibili Gaming",
    "top esports": "Top Esports",
    "dplus kia": "Dplus KIA",
    "hanjin brion": "HANJIN BRION",
    "hanwha life esports": "Hanwha Life Esports",
    "t1": "T1",
}


@dataclass
class SourceMatch:
    platform: str
    match_id: str
    league: str
    teams: tuple[str, str]
    canonical_teams: frozenset[str]
    scheduled_utc: datetime | None
    bo: int | None
    tournament: str
    status: Any = ""


@dataclass
class TrackedMatch:
    league: str
    teams: tuple[str, str]
    canonical_teams: frozenset[str]
    scheduled_utc: datetime | None
    bo: int | None
    sources: list[SourceMatch] = field(default_factory=list)


@dataclass
class GolMatch:
    league: str
    tournament: str
    teams: tuple[str, str]
    canonical_teams: frozenset[str]
    date_text: str
    score: tuple[int, int] | None
    round_name: str
    patch: str
    base_game_id: str
    url: str
    team_ids: dict[str, str] = field(default_factory=dict)


class CargoClient:
    def __init__(self) -> None:
        self._last_request_at = 0.0
        self._cache: dict[str, dict[str, Any]] = {}

    def query(
        self,
        tables: str,
        fields: list[str],
        where: str,
        *,
        order_by: str = "",
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        params = {
            "action": "cargoquery",
            "format": "json",
            "tables": tables,
            "fields": ",".join(fields),
            "where": where,
            "limit": str(limit),
        }
        if order_by:
            params["order_by"] = order_by

        payload = self._request(params)
        return [item.get("title", {}) for item in payload.get("cargoquery", [])]

    def _request(self, params: dict[str, str]) -> dict[str, Any]:
        query = urlencode(params)
        if query in self._cache:
            return self._cache[query]

        url = f"{LEAGUEPEDIA_API}?{query}"
        last_error: str | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < REQUEST_INTERVAL_SECONDS:
                time.sleep(REQUEST_INTERVAL_SECONDS - elapsed)

            try:
                request = Request(
                    url,
                    headers={
                        "User-Agent": "lol_scraper_results/1.0 (local data collection)",
                        "Accept": "application/json",
                    },
                )
                with urlopen(request, timeout=30) as response:
                    self._last_request_at = time.monotonic()
                    data = json.loads(response.read().decode("utf-8"))
            except HTTPError as exc:
                self._last_request_at = time.monotonic()
                last_error = f"HTTP {exc.code}: {exc.reason}"
                if exc.code == 429 and attempt < MAX_ATTEMPTS:
                    time.sleep(RATE_LIMIT_SLEEP_SECONDS)
                    continue
                raise RuntimeError(last_error) from exc
            except (URLError, TimeoutError, json.JSONDecodeError) as exc:
                self._last_request_at = time.monotonic()
                last_error = str(exc)
                if attempt < MAX_ATTEMPTS:
                    time.sleep(REQUEST_INTERVAL_SECONDS * attempt)
                    continue
                raise RuntimeError(f"Leaguepedia request failed: {last_error}") from exc

            error = data.get("error") if isinstance(data, dict) else None
            if error:
                code = str(error.get("code", ""))
                info = str(error.get("info", error))
                last_error = f"{code}: {info}"
                if code == "ratelimited" and attempt < MAX_ATTEMPTS:
                    time.sleep(RATE_LIMIT_SLEEP_SECONDS)
                    continue
                raise RuntimeError(f"Leaguepedia API error: {last_error}")

            self._cache[query] = data
            return data

        raise RuntimeError(f"Leaguepedia request failed: {last_error}")


class GolClient:
    def __init__(self) -> None:
        self._last_request_at = 0.0
        self._cache: dict[str, str] = {}

    def fetch(self, url: str) -> str:
        if url in self._cache:
            return self._cache[url]

        last_error: str | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < REQUEST_INTERVAL_SECONDS:
                time.sleep(REQUEST_INTERVAL_SECONDS - elapsed)

            try:
                request = Request(
                    url,
                    headers={
                        "User-Agent": "lol_scraper_results/1.0 (local data collection)",
                        "Accept": "text/html,application/xhtml+xml",
                    },
                )
                with urlopen(request, timeout=30) as response:
                    self._last_request_at = time.monotonic()
                    text = response.read().decode("utf-8", errors="replace")
            except HTTPError as exc:
                self._last_request_at = time.monotonic()
                last_error = f"HTTP {exc.code}: {exc.reason}"
                if exc.code == 429 and attempt < MAX_ATTEMPTS:
                    time.sleep(RATE_LIMIT_SLEEP_SECONDS)
                    continue
                raise RuntimeError(f"GOL.gg request failed: {last_error}") from exc
            except (URLError, TimeoutError) as exc:
                self._last_request_at = time.monotonic()
                last_error = str(exc)
                if attempt < MAX_ATTEMPTS:
                    time.sleep(REQUEST_INTERVAL_SECONDS * attempt)
                    continue
                raise RuntimeError(f"GOL.gg request failed: {last_error}") from exc

            self._cache[url] = text
            return text

        raise RuntimeError(f"GOL.gg request failed: {last_error}")


def log(message: str) -> None:
    print(message, flush=True)


def clean_text(value: Any) -> str:
    return str(value or "").replace("\xa0", " ").strip()


def compact_name(value: Any) -> str:
    text = clean_text(value).lower()
    text = text.replace("'", "")
    return re.sub(r"[\s\-_.,:/()（）\[\]{}]+", "", text)


def canonical_team(value: Any) -> str:
    compact = compact_name(value)
    if compact in TEAM_ALIASES:
        return TEAM_ALIASES[compact]
    for key, alias in TEAM_ALIASES.items():
        if len(key) >= 4 and key in compact:
            return alias
        if len(key) >= 3 and compact.startswith(key):
            return alias
    return compact


def display_team(value: Any) -> str:
    canonical = canonical_team(value)
    return CANONICAL_TEAM_DISPLAY.get(canonical, clean_text(value))


def split_teams(value: Any) -> tuple[str, str] | None:
    text = clean_text(value)
    for separator in (",", " vs ", " VS ", " v ", " V "):
        if separator in text:
            parts = [clean_text(part) for part in text.split(separator, 1)]
            if len(parts) == 2 and all(parts):
                return parts[0], parts[1]
    return None


def parse_bo(value: Any) -> int | None:
    text = clean_text(value).upper().replace("BO", "")
    try:
        return int(text)
    except ValueError:
        return None


def parse_source_time(value: Any) -> datetime | None:
    if value in ("", None):
        return None
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 10**12:
            timestamp /= 1000
        return datetime.fromtimestamp(timestamp, UTC)

    text = clean_text(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except ValueError:
        return None


def parse_leaguepedia_time(value: Any) -> datetime | None:
    text = clean_text(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return parse_source_time(text)


def to_iso_z(value: datetime | None) -> str:
    if not value:
        return ""
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def to_iso_kst(value: datetime | None) -> str:
    if not value:
        return ""
    return value.astimezone(KST).isoformat(timespec="seconds")


def row_value(row: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in row:
            return row[name]
        spaced = name.replace("_", " ")
        if spaced in row:
            return row[spaced]
    return ""


def int_or_none(value: Any) -> int | None:
    text = clean_text(value)
    if text == "":
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def html_to_text(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def html_rows(table_html: str) -> list[str]:
    return re.findall(r"<tr\b[^>]*>(.*?)</tr>", table_html, flags=re.IGNORECASE | re.DOTALL)


def html_cells(row_html: str) -> list[str]:
    return re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row_html, flags=re.IGNORECASE | re.DOTALL)


def html_href(fragment: str) -> str:
    match = re.search(r"href=['\"]([^'\"]+)['\"]", fragment, flags=re.IGNORECASE)
    return html_lib.unescape(match.group(1)) if match else ""


def game_id_from_href(href: str) -> str:
    match = re.search(r"/game/stats/(\d+)/", href)
    return match.group(1) if match else ""


def absolute_gol_url(href: str) -> str:
    href = clean_text(href)
    if not href:
        return ""
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        return f"{GOL_BASE}{href}"
    if href.startswith("../"):
        return f"{GOL_BASE}/{href.lstrip('./')}"
    return urljoin(f"{GOL_BASE}/", href)


def parse_score_text(value: Any) -> tuple[int, int] | None:
    text = clean_text(value)
    match = re.search(r"(\d+)\s*-\s*(\d+)", text)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def latest_valid_odds_file() -> Path:
    candidates = sorted(DATA_DIR.glob(ODDS_PATTERN), key=lambda item: item.stat().st_mtime, reverse=True)
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if any(platform.get("matches") for platform in data.get("platforms", {}).values()):
            return path
    raise FileNotFoundError(f"no valid {ODDS_PATTERN} file found in {DATA_DIR}")


def load_odds(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def source_matches_from_odds(data: dict[str, Any]) -> list[SourceMatch]:
    matches: list[SourceMatch] = []
    for platform_code, platform in data.get("platforms", {}).items():
        if platform_code not in {"PANDA", "IMDJ"}:
            continue
        for match_id, item in platform.get("matches", {}).items():
            match = item.get("match", {})
            league = clean_text(match.get("league"))
            if league not in LEAGUES:
                continue

            if platform_code == "PANDA":
                teams = split_teams(match.get("teams_en")) or split_teams(match.get("teams"))
            else:
                teams = (
                    clean_text(match.get("team_home")),
                    clean_text(match.get("team_away")),
                )
                if not all(teams):
                    teams = split_teams(match.get("teams"))
            if not teams:
                continue

            canonical = frozenset(canonical_team(team) for team in teams)
            matches.append(
                SourceMatch(
                    platform=platform_code,
                    match_id=str(match_id),
                    league=league,
                    teams=teams,
                    canonical_teams=canonical,
                    scheduled_utc=parse_source_time(match.get("start_time")),
                    bo=parse_bo(match.get("bo")),
                    tournament=clean_text(match.get("tournament")),
                    status=match.get("status", ""),
                )
            )
    return matches


def matches_same_group(existing: TrackedMatch, candidate: SourceMatch) -> bool:
    if existing.league != candidate.league:
        return False
    if existing.canonical_teams != candidate.canonical_teams:
        return False
    if existing.scheduled_utc and candidate.scheduled_utc:
        diff = abs((existing.scheduled_utc - candidate.scheduled_utc).total_seconds())
        return diff <= 2 * 3600
    return True


def merge_source_matches(source_matches: list[SourceMatch]) -> list[TrackedMatch]:
    groups: list[TrackedMatch] = []
    source_matches = sorted(source_matches, key=lambda item: (item.scheduled_utc or datetime.min.replace(tzinfo=UTC), item.platform))
    for source in source_matches:
        group = next((item for item in groups if matches_same_group(item, source)), None)
        if not group:
            group = TrackedMatch(
                league=source.league,
                teams=source.teams,
                canonical_teams=source.canonical_teams,
                scheduled_utc=source.scheduled_utc,
                bo=source.bo,
                sources=[],
            )
            groups.append(group)
        group.sources.append(source)
        if group.bo is None and source.bo is not None:
            group.bo = source.bo
        if group.scheduled_utc is None and source.scheduled_utc is not None:
            group.scheduled_utc = source.scheduled_utc
    return groups


def filter_by_kst_date(groups: list[TrackedMatch], date_text: str | None) -> list[TrackedMatch]:
    if not date_text:
        return groups
    try:
        target_date = datetime.strptime(date_text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("--date must use YYYY-MM-DD") from exc
    return [
        group
        for group in groups
        if group.scheduled_utc and group.scheduled_utc.astimezone(KST).date() == target_date
    ]


def kst_date_range(date_text: str) -> tuple[datetime, datetime]:
    try:
        target_date = datetime.strptime(date_text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("--date must use YYYY-MM-DD") from exc
    start_kst = datetime.combine(target_date, datetime_time.min, tzinfo=KST)
    end_kst = start_kst + timedelta(days=1)
    return start_kst.astimezone(UTC), end_kst.astimezone(UTC)


def leaguepedia_range(groups: list[TrackedMatch]) -> tuple[datetime, datetime]:
    times = [group.scheduled_utc for group in groups if group.scheduled_utc]
    if not times:
        now = datetime.now(UTC)
        return now - timedelta(days=1), now + timedelta(days=1)
    return min(times) - timedelta(days=1), max(times) + timedelta(days=1)


def fetch_match_schedule(client: CargoClient, start: datetime, end: datetime) -> list[dict[str, Any]]:
    where = (
        "(OverviewPage LIKE 'LPL/2026%' OR OverviewPage LIKE 'LCK/2026%') "
        f"AND DateTime_UTC >= '{start.strftime('%Y-%m-%d %H:%M:%S')}' "
        f"AND DateTime_UTC < '{end.strftime('%Y-%m-%d %H:%M:%S')}'"
    )
    return client.query(
        "MatchSchedule",
        [
            "DateTime_UTC",
            "OverviewPage",
            "Team1",
            "Team2",
            "Team1Score",
            "Team2Score",
            "Winner",
            "BestOf",
            "MatchId",
            "Round",
            "Phase",
        ],
        where,
        order_by="DateTime_UTC ASC",
        limit=500,
    )


def groups_from_schedule_rows(rows: list[dict[str, Any]], source_groups: list[TrackedMatch]) -> list[TrackedMatch]:
    groups: list[TrackedMatch] = []
    for row in rows:
        league = league_from_overview(row_value(row, "OverviewPage"))
        if league not in LEAGUES:
            continue
        teams = (clean_text(row_value(row, "Team1")), clean_text(row_value(row, "Team2")))
        if not all(teams) or "TBD" in teams:
            continue
        canonical = frozenset(canonical_team(team) for team in teams)
        scheduled_utc = parse_leaguepedia_time(row_value(row, "DateTime_UTC"))

        attached_sources: list[SourceMatch] = []
        for group in source_groups:
            if group.league != league or group.canonical_teams != canonical:
                continue
            if group.scheduled_utc and scheduled_utc:
                diff = abs((group.scheduled_utc - scheduled_utc).total_seconds())
                if diff > 12 * 3600:
                    continue
            attached_sources.extend(group.sources)

        groups.append(
            TrackedMatch(
                league=league,
                teams=teams,
                canonical_teams=canonical,
                scheduled_utc=scheduled_utc,
                bo=int_or_none(row_value(row, "BestOf")),
                sources=attached_sources,
            )
        )
    return groups


def league_from_overview(value: Any) -> str:
    text = clean_text(value).upper()
    if text.startswith("LPL/"):
        return "LPL"
    if text.startswith("LCK/"):
        return "LCK"
    return ""


def match_schedule_row(group: TrackedMatch, rows: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str | None]:
    candidates: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        league = league_from_overview(row_value(row, "OverviewPage"))
        if league != group.league:
            continue
        team_set = frozenset(
            canonical_team(team)
            for team in (
                row_value(row, "Team1"),
                row_value(row, "Team2"),
            )
        )
        if team_set != group.canonical_teams:
            continue

        row_time = parse_leaguepedia_time(row_value(row, "DateTime_UTC"))
        if row_time and group.scheduled_utc:
            diff = abs((row_time - group.scheduled_utc).total_seconds())
            if diff > 12 * 3600:
                continue
        else:
            diff = 0.0
        candidates.append((diff, row))

    if not candidates:
        return None, "Leaguepedia MatchSchedule row not found"
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1], None


def fetch_scoreboard_games(client: CargoClient, match_id: str) -> tuple[list[dict[str, Any]], str | None]:
    if not match_id:
        return [], "Leaguepedia MatchId missing; cannot fetch ScoreboardGames"
    safe_match_id = match_id.replace("\\", "\\\\").replace("'", "\\'")
    try:
        rows = client.query(
            "ScoreboardGames",
            [
                "DateTime_UTC",
                "Tournament",
                "Team1",
                "Team2",
                "WinTeam",
                "LossTeam",
                "Winner",
                "Team1Score",
                "Team2Score",
                "Team1Kills",
                "Team2Kills",
                "Gamelength",
                "N_GameInMatch",
                "MatchId",
                "GameId",
            ],
            f"MatchId = '{safe_match_id}'",
            order_by="N_GameInMatch ASC",
            limit=10,
        )
        return rows, None
    except RuntimeError as exc:
        return [], str(exc)


def gol_tournament_matchlist_url(tournament: str) -> str:
    return f"{GOL_BASE}/tournament/tournament-matchlist/{quote(tournament, safe='')}/"


def gol_team_matchlist_url(team_id: str, tournament: str) -> str:
    return f"{GOL_BASE}/teams/team-matchlist/{team_id}/split-ALL/tournament-{quote(tournament, safe='')}/"


def gol_team_id_from_html(page_html: str, team: str) -> str:
    target = canonical_team(team)
    candidates: list[tuple[int, str]] = []
    for match in re.finditer(
        r"\{class:'team',value:\s*'t_(\d+)',name:\s*'([^']+)'\}",
        page_html,
        flags=re.IGNORECASE,
    ):
        team_id = match.group(1)
        raw_name = html_lib.unescape(match.group(2)).strip()
        season_match = re.search(r"\s+-\s+S(\d+)\s*$", raw_name)
        season = int(season_match.group(1)) if season_match else 0
        name = re.sub(r"\s+-\s+S\d+\s*$", "", raw_name).strip()
        if canonical_team(name) == target:
            candidates.append((season, team_id))
    if not candidates:
        return ""
    candidates.sort(reverse=True)
    return candidates[0][1]


def parse_gol_tournament_matchlist(page_html: str, league: str, tournament: str) -> list[GolMatch]:
    table_match = re.search(
        r"<caption>[^<]*results</caption>.*?<tbody>(.*?)</tbody>",
        page_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    table_html = table_match.group(1) if table_match else page_html
    matches: list[GolMatch] = []
    for row_html in html_rows(table_html):
        cells = html_cells(row_html)
        if len(cells) < 7:
            continue

        team1 = display_team(html_to_text(cells[1]))
        team2 = display_team(html_to_text(cells[3]))
        date_text = html_to_text(cells[6])
        if not team1 or not team2 or not re.match(r"\d{4}-\d{2}-\d{2}$", date_text):
            continue

        href = html_href(cells[0])
        url = absolute_gol_url(href)
        team_ids = {
            canonical_team(team1): gol_team_id_from_html(page_html, team1),
            canonical_team(team2): gol_team_id_from_html(page_html, team2),
        }
        matches.append(
            GolMatch(
                league=league,
                tournament=tournament,
                teams=(team1, team2),
                canonical_teams=frozenset(canonical_team(team) for team in (team1, team2)),
                date_text=date_text,
                score=parse_score_text(html_to_text(cells[2])),
                round_name=html_to_text(cells[4]),
                patch=html_to_text(cells[5]),
                base_game_id=game_id_from_href(href),
                url=url,
                team_ids={key: value for key, value in team_ids.items() if value},
            )
        )
    return matches


def fetch_gol_matches_for_leagues(
    client: GolClient,
    leagues: set[str],
    date_text: str | None,
) -> tuple[list[GolMatch], list[str]]:
    matches: list[GolMatch] = []
    errors: list[str] = []
    for league in sorted(leagues):
        tournament = GOL_TOURNAMENTS.get(league)
        if not tournament:
            errors.append(f"GOL.gg tournament is not configured for {league}")
            continue
        url = gol_tournament_matchlist_url(tournament)
        try:
            page_html = client.fetch(url)
        except RuntimeError as exc:
            errors.append(str(exc))
            continue
        matches.extend(parse_gol_tournament_matchlist(page_html, league, tournament))

    if date_text:
        matches = [match for match in matches if match.date_text == date_text]
    return matches, errors


def groups_from_gol_matches(matches: list[GolMatch], source_groups: list[TrackedMatch]) -> list[TrackedMatch]:
    groups: list[TrackedMatch] = []
    for match in matches:
        attached_sources: list[SourceMatch] = []
        for group in source_groups:
            if group.league != match.league or group.canonical_teams != match.canonical_teams:
                continue
            if group.scheduled_utc and group.scheduled_utc.astimezone(KST).strftime("%Y-%m-%d") != match.date_text:
                continue
            attached_sources.extend(group.sources)

        scheduled_utc = next((source.scheduled_utc for source in attached_sources if source.scheduled_utc), None)
        bo = sum(match.score) if match.score else None
        groups.append(
            TrackedMatch(
                league=match.league,
                teams=match.teams,
                canonical_teams=match.canonical_teams,
                scheduled_utc=scheduled_utc,
                bo=bo,
                sources=attached_sources,
            )
        )
    return groups


def gol_match_for_group(group: TrackedMatch, matches: list[GolMatch]) -> GolMatch | None:
    candidates: list[GolMatch] = []
    for match in matches:
        if match.league != group.league or match.canonical_teams != group.canonical_teams:
            continue
        if group.scheduled_utc:
            group_date = group.scheduled_utc.astimezone(KST).strftime("%Y-%m-%d")
            if match.date_text != group_date:
                continue
        candidates.append(match)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item.date_text)
    return candidates[0]


def display_for_canonical(teams: tuple[str, str], canonical: str) -> str:
    for team in teams:
        if canonical_team(team) == canonical:
            return team
    return CANONICAL_TEAM_DISPLAY.get(canonical, canonical)


def fetch_gol_games(client: GolClient, match: GolMatch) -> tuple[list[dict[str, Any]], str | None]:
    if not match.score:
        return [], None
    view_team = ""
    team_id = ""
    for team in match.teams:
        canonical = canonical_team(team)
        if canonical in match.team_ids:
            view_team = team
            team_id = match.team_ids[canonical]
            break
    if not team_id:
        return [], f"GOL.gg team id not found for {match.teams}"

    try:
        page_html = client.fetch(gol_team_matchlist_url(team_id, match.tournament))
    except RuntimeError as exc:
        return [], str(exc)

    expected_ids: set[str] = set()
    if match.base_game_id and match.base_game_id.isdigit():
        first_id = int(match.base_game_id)
        expected_ids = {str(first_id + offset) for offset in range(sum(match.score))}

    games: list[dict[str, Any]] = []
    view_canonical = canonical_team(view_team)
    team1_canonical = canonical_team(match.teams[0])
    team2_canonical = canonical_team(match.teams[1])
    for row_html in html_rows(page_html):
        cells = html_cells(row_html)
        if len(cells) < 17:
            continue
        href = html_href(cells[13])
        game_id = game_id_from_href(href)
        if expected_ids and game_id not in expected_ids:
            continue

        game_text = html_to_text(cells[13])
        title = re.sub(r"\s*\(\d+\)\s*$", "", game_text)
        teams_from_title = split_teams(title)
        if teams_from_title:
            title_set = frozenset(canonical_team(team) for team in teams_from_title)
            if title_set != match.canonical_teams:
                continue
        elif not expected_ids:
            continue

        game_number_match = re.search(r"\((\d+)\)", game_text)
        game_number = int(game_number_match.group(1)) if game_number_match else len(games) + 1
        view_result = html_to_text(cells[0]).upper()
        view_kills = int_or_none(html_to_text(cells[3]))
        opponent_kills = int_or_none(html_to_text(cells[8]))
        opponent_canonical = team2_canonical if view_canonical == team1_canonical else team1_canonical
        winner_canonical = view_canonical if view_result == "WIN" else opponent_canonical

        if view_canonical == team1_canonical:
            team1_kills = view_kills
            team2_kills = opponent_kills
        else:
            team1_kills = opponent_kills
            team2_kills = view_kills

        games.append(
            {
                "game": game_number,
                "winner": display_for_canonical(match.teams, winner_canonical),
                "team1_kills": team1_kills,
                "team2_kills": team2_kills,
                "duration": html_to_text(cells[12]),
                "game_id": game_id,
            }
        )

    games.sort(key=lambda item: item["game"])
    if not games:
        return [], f"GOL.gg game rows not found for {match.teams}"
    return games, None


def status_from_schedule(row: dict[str, Any] | None, scheduled_utc: datetime | None) -> str:
    if row:
        team1_score = int_or_none(row_value(row, "Team1Score"))
        team2_score = int_or_none(row_value(row, "Team2Score"))
        winner = int_or_none(row_value(row, "Winner"))
        if winner in (1, 2) or (team1_score is not None and team2_score is not None and max(team1_score, team2_score) > 0):
            return "final"

    if scheduled_utc is None:
        return "unknown"
    now = datetime.now(UTC)
    if scheduled_utc <= now <= scheduled_utc + timedelta(hours=6):
        return "live"
    if scheduled_utc > now:
        return "scheduled"
    return "unknown"


def status_from_gol(match: GolMatch, scheduled_utc: datetime | None) -> str:
    if match.score:
        return "final"
    if scheduled_utc:
        return status_from_schedule(None, scheduled_utc)
    try:
        match_date = datetime.strptime(match.date_text, "%Y-%m-%d").date()
    except ValueError:
        return "unknown"
    today_kst = datetime.now(KST).date()
    if match_date >= today_kst:
        return "scheduled"
    return "unknown"


def source_ids_for_group(group: TrackedMatch, leaguepedia_match_id: str) -> dict[str, str]:
    ids = {
        "leaguepedia_match_id": leaguepedia_match_id,
        "panda_match_id": "",
        "imdj_match_id": "",
    }
    for source in group.sources:
        if source.platform == "PANDA":
            ids["panda_match_id"] = source.match_id
        elif source.platform == "IMDJ":
            ids["imdj_match_id"] = source.match_id
    return ids


def source_warnings(group: TrackedMatch, scheduled_utc: datetime | None, teams: tuple[str, str]) -> list[str]:
    warnings: list[str] = []
    expected_set = frozenset(canonical_team(team) for team in teams)
    for source in group.sources:
        if source.canonical_teams != expected_set:
            warnings.append(f"{source.platform} team set differs from Leaguepedia: {source.teams}")
        if scheduled_utc and source.scheduled_utc:
            diff = abs((scheduled_utc - source.scheduled_utc).total_seconds())
            if diff > 10 * 60:
                warnings.append(f"{source.platform} scheduled time differs by {int(diff // 60)} minutes")
    statuses = [f"{source.platform}:{source.status}" for source in group.sources if source.status not in ("", None)]
    if statuses:
        warnings.append(f"source statuses: {', '.join(statuses)}")
    return warnings


def game_rows_to_output(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    games = []
    for index, row in enumerate(rows, start=1):
        game_number = int_or_none(row_value(row, "N_GameInMatch")) or index
        winner_number = int_or_none(row_value(row, "Winner"))
        win_team = clean_text(row_value(row, "WinTeam"))
        if not win_team and winner_number == 1:
            win_team = clean_text(row_value(row, "Team1"))
        elif not win_team and winner_number == 2:
            win_team = clean_text(row_value(row, "Team2"))
        games.append(
            {
                "game": game_number,
                "winner": win_team,
                "team1_kills": int_or_none(row_value(row, "Team1Kills")),
                "team2_kills": int_or_none(row_value(row, "Team2Kills")),
                "duration": clean_text(row_value(row, "Gamelength")),
                "game_id": clean_text(row_value(row, "GameId")),
            }
        )
    return games


def build_match_output(group: TrackedMatch, row: dict[str, Any] | None, client: CargoClient) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if row:
        teams = (clean_text(row_value(row, "Team1")), clean_text(row_value(row, "Team2")))
        scheduled_utc = parse_leaguepedia_time(row_value(row, "DateTime_UTC")) or group.scheduled_utc
        bo = int_or_none(row_value(row, "BestOf")) or group.bo
        leaguepedia_match_id = clean_text(row_value(row, "MatchId"))
    else:
        teams = group.teams
        scheduled_utc = group.scheduled_utc
        bo = group.bo
        leaguepedia_match_id = ""

    status = status_from_schedule(row, scheduled_utc)
    team1_score = int_or_none(row_value(row or {}, "Team1Score"))
    team2_score = int_or_none(row_value(row or {}, "Team2Score"))
    winner_number = int_or_none(row_value(row or {}, "Winner"))
    winner = ""
    if winner_number == 1:
        winner = teams[0]
    elif winner_number == 2:
        winner = teams[1]
    elif team1_score is not None and team2_score is not None and team1_score != team2_score:
        winner = teams[0] if team1_score > team2_score else teams[1]

    games: list[dict[str, Any]] = []
    if status == "final":
        game_rows, game_error = fetch_scoreboard_games(client, leaguepedia_match_id)
        if game_error:
            warnings.append(game_error)
            errors.append(game_error)
        else:
            games = game_rows_to_output(game_rows)

    warnings.extend(source_warnings(group, scheduled_utc, teams))

    return (
        {
            "league": group.league,
            "status": status,
            "teams": {"team1": teams[0], "team2": teams[1]},
            "score": {"team1": team1_score, "team2": team2_score} if status == "final" else {},
            "winner": winner if status == "final" else "",
            "scheduled_utc": to_iso_z(scheduled_utc),
            "scheduled_kst": to_iso_kst(scheduled_utc),
            "bo": bo,
            "source_ids": source_ids_for_group(group, leaguepedia_match_id),
            "games": games if status == "final" else [],
            "warnings": warnings,
        },
        errors,
    )


def build_gol_match_output(group: TrackedMatch, match: GolMatch, client: GolClient) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    teams = match.teams
    scheduled_utc = group.scheduled_utc
    bo = group.bo or (sum(match.score) if match.score else None)
    status = status_from_gol(match, scheduled_utc)
    score = match.score if status == "final" else None
    winner = ""
    if score and score[0] != score[1]:
        winner = teams[0] if score[0] > score[1] else teams[1]

    games: list[dict[str, Any]] = []
    if status == "final":
        games, game_error = fetch_gol_games(client, match)
        if game_error:
            warnings.append(game_error)
            errors.append(game_error)

    warnings.append(f"result source fallback: GOL.gg {match.url}")
    if match.base_game_id:
        warnings.append(f"GOL.gg base game id: {match.base_game_id}")
    if not scheduled_utc:
        warnings.append("GOL.gg provided match date only; exact start time unavailable")
    warnings.extend(source_warnings(group, scheduled_utc, teams))

    return (
        {
            "league": match.league,
            "status": status,
            "teams": {"team1": teams[0], "team2": teams[1]},
            "score": {"team1": score[0], "team2": score[1]} if score else {},
            "winner": winner if status == "final" else "",
            "scheduled_utc": to_iso_z(scheduled_utc),
            "scheduled_kst": to_iso_kst(scheduled_utc),
            "bo": bo,
            "source_ids": source_ids_for_group(group, ""),
            "games": games if status == "final" else [],
            "warnings": warnings,
        },
        errors,
    )


def build_summary(matches: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "match_count": len(matches),
        "final_count": sum(1 for item in matches if item.get("status") == "final"),
        "pending_count": sum(1 for item in matches if item.get("status") != "final"),
        "league_counts": {
            "LPL": sum(1 for item in matches if item.get("league") == "LPL"),
            "LCK": sum(1 for item in matches if item.get("league") == "LCK"),
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch LPL/LCK results for a tracked odds snapshot")
    parser.add_argument("--odds", help="odds JSON to use as the tracked match list; defaults to latest valid file")
    parser.add_argument("--date", help="filter tracked matches by KST date, format YYYY-MM-DD")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    odds_path = Path(args.odds) if args.odds else latest_valid_odds_file()
    odds_data = load_odds(odds_path)
    source_matches = source_matches_from_odds(odds_data)
    source_groups = merge_source_matches(source_matches)
    groups = filter_by_kst_date(source_groups, args.date)

    client = CargoClient()
    errors: list[str] = []
    schedule_rows: list[dict[str, Any]] = []
    if args.date:
        start, end = kst_date_range(args.date)
    elif groups:
        start, end = leaguepedia_range(groups)
    else:
        start = end = None

    schedule_query_failed = False
    if start and end:
        try:
            schedule_rows = fetch_match_schedule(client, start, end)
        except RuntimeError as exc:
            schedule_query_failed = True
            errors.append(str(exc))
            log(f"WARN: {exc}")

    if args.date and schedule_rows:
        groups = groups_from_schedule_rows(schedule_rows, source_groups)

    gol_client = GolClient()
    gol_matches: list[GolMatch] = []
    need_gol_fallback = schedule_query_failed or (args.date and not schedule_rows)
    if need_gol_fallback:
        leagues_for_gol = set(LEAGUES if args.date else {group.league for group in groups})
        gol_matches, gol_errors = fetch_gol_matches_for_leagues(gol_client, leagues_for_gol, args.date)
        errors.extend(gol_errors)
        for error in gol_errors:
            log(f"WARN: {error}")
        if args.date and not schedule_rows and gol_matches:
            groups = groups_from_gol_matches(gol_matches, source_groups)

    output_matches: list[dict[str, Any]] = []
    for group in groups:
        row, warning = match_schedule_row(group, schedule_rows)
        gol_match = None if row else gol_match_for_group(group, gol_matches)
        if row or not gol_match:
            match_output, match_errors = build_match_output(group, row, client)
        else:
            match_output, match_errors = build_gol_match_output(group, gol_match, gol_client)
        if warning:
            match_output["warnings"].append(warning)
        errors.extend(match_errors)
        output_matches.append(match_output)

    output_matches.sort(key=lambda item: (item.get("scheduled_utc") or "", item.get("league") or ""))
    out = {
        "scraped_at": datetime.now().isoformat(timespec="seconds"),
        "source_odds_file": str(odds_path.resolve()),
        "timezone": "Asia/Seoul",
        "summary": build_summary(output_matches),
        "matches": output_matches,
        "errors": errors,
    }

    DATA_DIR.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    gol_fallback_succeeded = False
    if need_gol_fallback:
        configured_gol_leagues = [league for league in leagues_for_gol if GOL_TOURNAMENTS.get(league)]
        gol_fallback_succeeded = len(gol_errors) < len(configured_gol_leagues)
    output_is_failure = (
        schedule_query_failed
        and not schedule_rows
        and not output_matches
        and not gol_fallback_succeeded
    )
    pattern = FAILED_RESULTS_PATTERN if output_is_failure else RESULTS_PATTERN
    out_path = DATA_DIR / pattern.format(timestamp=timestamp)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Saved: {out_path}")
    log(json.dumps(out["summary"], ensure_ascii=False))
    return 2 if output_is_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
