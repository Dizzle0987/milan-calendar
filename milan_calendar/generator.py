from __future__ import annotations

import hashlib
import html as html_module
import json
import logging
import os
import re
import tempfile
import unicodedata
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, urlencode, urljoin, urlparse
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import requests
from icalendar import Alarm, Calendar, Event
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .qazsport import ALMATY, parse_qazsport_epg, qazsport_fixture_start

LOGGER = logging.getLogger(__name__)
ROME = ZoneInfo("Europe/Rome")
MILAN_ALIASES = {"ac milan", "milan", "milan fc"}
EXCLUDED_SQUADS = (
    "women", "femminile", "primavera", "next gen", "futuro",
    "under 23", "u23", "under 20", "u20", "under 19", "u19",
)
TEAM_EQUIVALENTS = {
    "internazionale": "inter",
    "inter-milan": "inter",
    "manchester-utd": "manchester-united",
    "man-utd": "manchester-united",
    "psg": "paris-saint-germain",
    "rb-salzburg": "salzburg",
    "red-bull-salzburg": "salzburg",
}
OFFICIAL_URL = "https://www.acmilan.com/en/season/{season}/schedule/all"
ESPN_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/"
    "{competition}/teams/103/schedule?season={season}"
)
ESPN_STANDINGS_URL = (
    "https://site.api.espn.com/apis/v2/sports/soccer/ita.1/standings?season={season}"
)
ESPN_SERIE_A_SCOREBOARD_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/ita.1/scoreboard"
    "?dates={start_date}-{end_date}&limit=1000"
)
LEGA_STANDINGS_PAGE_URL = "https://www.legaseriea.it/serie-a/classifica"
LEGA_SDP_BASE_URL = "https://api-sdp.legaseriea.it/v1/serie-a/football"
LEGA_SERIE_A_COMPETITION_ID = (
    "serie-a::Football_Competition::ec93b94f74294dc98ab5bcfd67fc0d88"
)
UEFA_DRAW_URLS = {
    "champions-league": (
        "UEFA Champions League",
        "https://www.uefa.com/uefachampionsleague/draws/",
    ),
    "europa-league": (
        "UEFA Europa League",
        "https://www.uefa.com/uefaeuropaleague/draws/",
    ),
    "conference-league": (
        "UEFA Conference League",
        "https://www.uefa.com/uefaconferenceleague/draws/",
    ),
}
THESPORTSDB_URL = "https://www.thesportsdb.com/api/v1/json/123/eventsnext.php?id=133667"
NOW_MILAN_URL = "https://www.nowtv.it/sport/calcio/milan"
DAZN_SCHEDULE_URL = "https://www.dazn.com/it-IT/schedule"
GAZZETTA_FRIENDLIES_URL = (
    "https://www.gazzetta.it/Calcio/Serie-A/Milan/"
)
SKY_SERIE_A_URL = "https://sport.sky.it/calcio/serie-a"
MEDIASET_SPORT_URL = "https://mediasetinfinity.mediaset.it/sport"
PRIME_SPORT_URL = "https://www.primevideo.com/sports"
LEGA_NEWS_URL = "https://www.legaseriea.it/serie-a/news"
TIME_SOURCE_PRIORITY = {
    "AC Milan": 10,
    "Gazzetta dello Sport": 20,
    "DAZN": 60,
    "Sky Sport": 40,
    "Mediaset": 40,
    "Prime Video": 40,
    "NOW": 50,
}
ESPN_COMPETITIONS = {
    "ita.1": "Serie A",
    "ita.2": "Serie B",
    "ita.coppa_italia": "Coppa Italia",
    "ita.super_cup": "Supercoppa Italiana",
    "uefa.champions": "UEFA Champions League",
    "uefa.europa": "UEFA Europa League",
    "uefa.europa.conf": "UEFA Conference League",
    "uefa.super_cup": "Supercoppa UEFA",
    "fifa.cwc": "Coppa del Mondo per Club FIFA",
    "fifa.intercontinental_cup": "Coppa Intercontinentale FIFA",
    "global.club_challenge": "UEFA-CONMEBOL Club Challenge",
    "club.friendly": "Amichevole",
}
BROADCAST_CONFIG_PATH = Path(__file__).parents[1] / "data" / "broadcast_sources.json"
INTERNATIONAL_COMPETITION_FAMILIES = {
    "champions-league",
    "europa-league",
    "conference-league",
    "supercoppa-uefa",
    "coppa-mondo-club-fifa",
    "coppa-intercontinentale-fifa",
    "uefa-conmebol-club-challenge",
}
BROADCAST_EVIDENCE_MARKERS = {
    "diretta", "live", "streaming", "tv", "televisione", "canale",
    "channel", "watch", "guarda", "vederla", "palinsesto", "programma",
    "programmazione", "broadcast", "ubertragung", "transmissao", "ao-vivo",
}
BROADCAST_GUIDE_HORIZON_DAYS = 21
BROADCAST_FIXTURE_LIMIT = 3
TV8_PROGRAMMING_API = "https://www.tv8.it/api/programmingCarousel"
TEAM_COUNTRY_LOOKUP_URL = (
    "https://www.thesportsdb.com/api/v1/json/123/searchteams.php"
)
BROADCAST_CONFIDENCE_THRESHOLD = 80
BROADCAST_GUIDE_SOURCE_TYPES = {"guide", "wordpress_search"}
BROADCAST_ACCESS_SOURCE_TYPES = {"access_guide"}
BROADCAST_QUERY_LIMIT = 6
MONTH_NAMES = {
    1: ("gennaio", "january", "januar", "janvier", "enero", "janeiro"),
    2: ("febbraio", "february", "februar", "fevrier", "febrero", "fevereiro"),
    3: ("marzo", "march", "marz", "mars", "marzo", "marco"),
    4: ("aprile", "april", "avril", "abril"),
    5: ("maggio", "may", "mai", "mayo", "maio"),
    6: ("giugno", "june", "juni", "juin", "junio", "junho"),
    7: ("luglio", "july", "juli", "juillet", "julio", "julho"),
    8: ("agosto", "august", "aout", "agosto"),
    9: (
        "settembre", "september", "septembre", "septiembre", "setembro",
        "eylul", "sentyabr",
    ),
    10: ("ottobre", "october", "oktober", "octobre", "octubre", "outubro"),
    11: ("novembre", "november", "noviembre"),
    12: ("dicembre", "december", "dezember", "decembre", "diciembre", "dezembro"),
}


class UpdateError(RuntimeError):
    """Raised when every remote source fails and existing output must be kept."""


@dataclass
class FetchResult:
    events: list[dict[str, Any]]
    successful_sources: list[str]
    errors: list[str]
    serie_a_standing: dict[str, Any] | None = None
    calendar_events: list[dict[str, Any]] | None = None


def build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.8,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers.update(
        {
            "User-Agent": "milan-calendar/1.0 (+https://github.com/Dizzle0987/milan-calendar)",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        }
    )
    return session


def season_start(today: date) -> int:
    return today.year if today.month >= 7 else today.year - 1


def _normalize(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value or "")
    ascii_value = "".join(char for char in plain if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "-", ascii_value.lower()).strip("-")


def _competition_family(name: str) -> str:
    value = _normalize(name)
    mappings = (
        (("serie-a", "italian-serie-a"), "serie-a"),
        (("serie-b", "italian-serie-b"), "serie-b"),
        (("coppa-italia", "italian-coppa-italia"), "coppa-italia"),
        (("supercoppa", "italian-supercoppa"), "supercoppa-italiana"),
        (("champions",), "champions-league"),
        (("europa-conference", "conference-league"), "conference-league"),
        (("europa",), "europa-league"),
        (("uefa-super-cup", "supercoppa-uefa"), "supercoppa-uefa"),
        (("club-world-cup", "coppa-del-mondo-per-club"), "coppa-mondo-club-fifa"),
        (("intercontinental",), "coppa-intercontinentale-fifa"),
        (("club-challenge",), "uefa-conmebol-club-challenge"),
        (("friendly", "amichevole", "friendlies"), "amichevole"),
    )
    for needles, family in mappings:
        if any(needle in value for needle in needles):
            return family
    return value or "altra-competizione"


def _is_milan(team: str) -> bool:
    return _normalize(team).replace("-", " ") in MILAN_ALIASES


def _team_match_key(team: str) -> str:
    if _is_milan(team):
        return "milan"
    tokens = _normalize(team).split("-")
    ignored = {"afc", "cf", "fc", "football", "club"}
    key = "-".join(token for token in tokens if token not in ignored)
    return TEAM_EQUIVALENTS.get(key, key)


def _is_official_international_match(event: dict[str, Any]) -> bool:
    if str(event.get("event_kind") or "match") != "match":
        return False
    searchable = _normalize(
        " ".join(
            str(event.get(key) or "")
            for key in ("competition", "round", "title", "organizer", "source_url")
        )
    )
    if any(marker in searchable for marker in ("friendly", "friendlies", "amichevole", "tournee", "pre-season")):
        return False
    family = _competition_family(str(event.get("competition") or ""))
    if family in INTERNATIONAL_COMPETITION_FAMILIES:
        return True
    if family in {"serie-a", "serie-b", "coppa-italia", "supercoppa-italiana", "amichevole"}:
        return False
    return any(
        marker in searchable
        for marker in ("uefa", "fifa", "conmebol", "intercontinental", "international-club", "world-club")
    )


def load_broadcast_sources(path: Path) -> list[dict[str, Any]]:
    payload = load_json(path, {"sources": []})
    sources = payload.get("sources", []) if isinstance(payload, dict) else []
    if not isinstance(sources, list):
        raise ValueError("data/broadcast_sources.json deve contenere una lista 'sources'")
    required = {"country", "country_code", "broadcaster", "access", "url"}
    normalized: list[dict[str, Any]] = []
    for index, source in enumerate(sources):
        if not isinstance(source, dict) or required - source.keys():
            raise ValueError(f"Fonte broadcast #{index + 1} non valida")
        if source.get("access") not in {"free", "included", "paid", "unknown"}:
            raise ValueError(f"Fonte broadcast #{index + 1}: access non valido")
        item = deepcopy(source)
        tiers = payload.get("market_tiers") or {}
        country_code = str(item.get("country_code") or "").upper()
        if not item.get("market_tier"):
            for tier, countries in tiers.items():
                if country_code in {str(code).upper() for code in countries or []}:
                    item["market_tier"] = int(tier)
                    break
        normalized.append(item)
    return normalized


def _fixture_date_markers(
    value: datetime, timezone_name: str = "Europe/Rome"
) -> set[str]:
    try:
        local = value.astimezone(ZoneInfo(timezone_name))
    except (KeyError, ValueError):
        local = value.astimezone(ROME)
    markers = {
        local.strftime("%Y-%m-%d"),
        local.strftime("%Y%m%d"),
        local.strftime("%d-%m-%Y"),
        local.strftime("%m-%d-%Y"),
        local.strftime("%d-%m"),
        local.strftime("%d.%m.%Y"),
        local.strftime("%d/%m/%Y"),
    }
    for month in MONTH_NAMES[local.month]:
        markers.add(_normalize(f"{local.day} {month} {local.year}"))
        markers.add(_normalize(f"{local.day} {month}"))
    return markers


def _fixture_time_markers(
    value: datetime, timezone_name: str = "Europe/Rome"
) -> set[str]:
    """Return normalised local kick-off spellings for match-specific pages."""
    try:
        local = value.astimezone(ZoneInfo(timezone_name))
    except (KeyError, ValueError):
        local = value.astimezone(ROME)
    return {
        _normalize(local.strftime("%H:%M")),
        _normalize(f"{local.hour}:{local.minute:02d}"),
        _normalize(local.strftime("%H.%M")),
    }


def _team_broadcast_aliases(
    team: str, configured_aliases: dict[str, Any] | None = None
) -> set[str]:
    key = _team_match_key(team)
    aliases = {key}
    for canonical, values in (configured_aliases or {}).items():
        normalized_values = {_team_match_key(str(value)) for value in values or []}
        canonical_key = _team_match_key(str(canonical))
        if key == canonical_key or key in normalized_values:
            aliases.update(normalized_values)
            aliases.add(canonical_key)
    return aliases


def _fixture_windows(
    html: str,
    event: dict[str, Any],
    timezone_name: str = "Europe/Rome",
    team_aliases: dict[str, Any] | None = None,
) -> list[str]:
    text = _normalize(html_module.unescape(re.sub(r"<[^>]+>", " ", html)))
    ignored = {"club", "calcio", "football", "futbol", "sporting", "team"}
    home_tokens = {
        token
        for alias in _team_broadcast_aliases(
            str(event.get("home_team") or ""), team_aliases
        )
        for token in alias.split("-")
        if len(token) >= 3 and token not in ignored
    }
    away_tokens = {
        token
        for alias in _team_broadcast_aliases(
            str(event.get("away_team") or ""), team_aliases
        )
        for token in alias.split("-")
        if len(token) >= 3 and token not in ignored
    }
    if not home_tokens or not away_tokens:
        return []
    date_markers = _fixture_date_markers(_event_datetime(event), timezone_name)
    windows: list[str] = []
    anchors, counterparts = (
        (away_tokens, home_tokens)
        if max(map(len, away_tokens)) >= max(map(len, home_tokens))
        else (home_tokens, away_tokens)
    )
    for anchor in sorted(anchors, key=len, reverse=True):
        for match in re.finditer(re.escape(anchor), text):
            window = text[max(0, match.start() - 900) : match.end() + 900]
            if (
                any(token in window for token in counterparts)
                and any(marker in window for marker in date_markers)
                and window not in windows
            ):
                windows.append(window)
    return windows


def page_confirms_fixture(
    html: str,
    event: dict[str, Any],
    broadcaster: str,
    timezone_name: str = "Europe/Rome",
    require_kickoff_time: bool = False,
    team_aliases: dict[str, Any] | None = None,
    *,
    strict_programme: bool = False,
) -> bool:
    """Require teams, exact date and viewing language in one nearby page fragment."""
    if strict_programme:
        return _cbc_fixture_state(html, event, timezone_name, team_aliases or {}) == "confirmed"
    broadcaster_marker = _normalize(broadcaster)
    time_markers = _fixture_time_markers(_event_datetime(event), timezone_name)
    for window in _fixture_windows(html, event, timezone_name, team_aliases):
        if require_kickoff_time and not any(marker in window for marker in time_markers):
            continue
        has_viewing_evidence = any(marker in window for marker in BROADCAST_EVIDENCE_MARKERS)
        distinctive_broadcaster_tokens = [
            token
            for token in broadcaster_marker.split("-")
            if len(token) >= 3 and token not in {"sport", "sports", "video", "tv", "play"}
        ]
        if has_viewing_evidence and (
            broadcaster_marker in window
            or any(token in window for token in distinctive_broadcaster_tokens)
        ):
            return True
    return False


class _CBCProgrammeBlocks(HTMLParser):
    """Keep leaf programme records separate; never combine a whole timetable.

    Semantic rows/articles or explicitly labelled programme items are accepted.
    Unsupported markup fails closed until the real accessible source is known.
    """
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[dict[str, Any]] = []
        self.blocks: list[str] = []
        self.ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag in {"script", "style", "noscript"}:
            self.ignored += 1
        if self.ignored:
            return
        classes = set(str(attributes.get("class") or "").split())
        record = tag in {"tr", "article"} or bool(classes & {
            "programme", "program-item", "programme-item", "schedule-item"})
        if record:
            for frame in self.stack:
                frame["nested"] = True
            self.stack.append({"tag": tag, "depth": 0, "text": [], "nested": False})
        for frame in self.stack:
            if tag == frame["tag"]:
                frame["depth"] += 1
            if tag in {"td", "th", "p", "div", "h1", "h2", "h3", "h4", "br", "time"}:
                frame["text"].append("\n")
            if tag == "time" and attributes.get("datetime"):
                frame["text"].extend([str(attributes["datetime"]), "\n"])

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self.ignored = max(0, self.ignored - 1)
            return
        if self.ignored:
            return
        for frame in self.stack[:]:
            if tag in {"td", "th", "p", "div", "h1", "h2", "h3", "h4", "time"}:
                frame["text"].append("\n")
            if tag == frame["tag"]:
                frame["depth"] -= 1
                if frame["depth"] == 0:
                    if not frame["nested"]:
                        self.blocks.append("".join(frame["text"]))
                    self.stack.remove(frame)

    def handle_data(self, data: str) -> None:
        if not self.ignored:
            for frame in self.stack:
                frame["text"].append(re.sub(r"\s+", " ", data))


def _cbc_fixture_state(html: str, event: dict[str, Any], timezone_name: str,
                       aliases: dict[str, Any]) -> str | None:
    """CBC opt-in: same record, exact team sides, full date and competition.

    Missing clocks yield a candidate, never match confirmation. This does not
    verify streaming access and does not use historical availability evidence.
    """
    try:
        zone = ZoneInfo(timezone_name)
        kickoff = _event_datetime(event)
        if kickoff.tzinfo is None:
            return None
        local = kickoff.astimezone(zone)
    except (ValueError, KeyError):
        return None
    parser = _CBCProgrammeBlocks()
    parser.feed(html)
    family = _competition_family(str(event.get("competition") or ""))
    competitions = {
        "champions-league": ("UEFA Champions League", "UEFA Çempionlar Liqası"),
        "europa-league": ("UEFA Europa League", "UEFA Avropa Liqası"),
        "conference-league": ("UEFA Conference League", "UEFA Konfrans Liqası"),
    }
    home = _team_broadcast_aliases(str(event.get("home_team") or ""), aliases)
    away = _team_broadcast_aliases(str(event.get("away_team") or ""), aliases)
    if not home or not away or home & away:
        return None
    pending = False
    for block in parser.blocks:
        def local_timestamp(match: re.Match[str]) -> str:
            value = datetime.fromisoformat(match.group().replace("Z", "+00:00"))
            if value.tzinfo is None:
                value = value.replace(tzinfo=zone)
            return value.astimezone(zone).strftime("%Y-%m-%d %H:%M")

        try:
            block = re.sub(
                r"\b20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?",
                local_timestamp, block)
        except ValueError:
            continue
        normalized = _normalize(block)
        if re.search(r"(?:^|-)(?:u-?\d{1,2}|under-\d{1,2})(?:-|$)", normalized) or any(
            re.search(r"(?:^|-)" + re.escape(_normalize(marker)) + r"(?:-|$)", normalized)
            for marker in (*EXCLUDED_SQUADS, "youth", "ladies", "qadinlar", "qadin", "qadınlar", "qadın",
                           "replay", "repeat", "highlights", "icmal", "təkrar")):
            continue
        families = {key for key, terms in competitions.items()
                    if any(_normalize(term) in normalized for term in terms)}
        if families != {family}:
            continue
        pair_found = False
        for field in block.splitlines():
            sides = re.split(r"\s*(?:[–—]|\s-\s|\s+vs\.?\s+)\s*", field.strip(), flags=re.I)
            if len(sides) != 2:
                continue
            left, right = (_team_match_key(re.sub(r"\([^()]*\)", "", side).strip()) for side in sides)
            if (left in home and right in away) or (left in away and right in home):
                pair_found = True
        if not pair_found:
            continue
        dates: set[date] = set()
        try:
            for year, month, day in re.findall(r"\b(20\d{2})-(\d{2})-(\d{2})\b", block):
                dates.add(date(int(year), int(month), int(day)))
            for day, month, year in re.findall(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d{2})\b", block):
                dates.add(date(int(year), int(month), int(day)))
            months = {"yanvar": 1, "fevral": 2, "mart": 3, "aprel": 4,
                      "may": 5, "iyun": 6, "iyul": 7, "avqust": 8,
                      "sentyabr": 9, "oktyabr": 10, "noyabr": 11, "dekabr": 12}
            for day, month, year in re.findall(r"\b(\d{1,2})\s+([a-z]+)\s+(20\d{2})\b", block.casefold()):
                if month in months:
                    dates.add(date(int(year), months[month], int(day)))
        except ValueError:
            continue
        if dates != {local.date()}:
            continue
        # Mask numeric dates before reading clocks, so 22.10 is never 22:10.
        clocks_text = re.sub(r"\b\d{1,4}[./-]\d{1,2}[./-]\d{1,4}\b", " ", block)
        clocks = set(re.findall(r"(?<![\d:])([01]?\d|2[0-3])[:.]([0-5]\d)(?!\d)", clocks_text))
        if not clocks or event.get("all_day"):
            pending = True
            continue
        if {(int(hour), int(minute)) for hour, minute in clocks} == {(local.hour, local.minute)}:
            return "confirmed"
    return "pending" if pending else None


def parse_servus_epg(html: str) -> list[dict[str, Any]]:
    """Extract the official server-rendered ServusTV EPG cards."""
    pattern = re.compile(
        r'\\"title\\":\\"(?P<title>(?:[^\\]|\\.)*?)\\"(?:(?!\},\{).)*?'
        r'\\"start_time\\":\\"(?P<start>[^\\"]+)\\"(?:(?!\},\{).)*?'
        r'\\"end_time\\":\\"(?P<end>[^\\"]+)\\"',
        re.DOTALL,
    )
    rows: list[dict[str, Any]] = []
    for match in pattern.finditer(html):
        try:
            title = json.loads('"' + match["title"] + '"')
        except json.JSONDecodeError:
            title = html_module.unescape(match["title"].replace('\\"', '"'))
        rows.append(
            {"title": title, "start": match["start"], "end": match["end"]}
        )
    return rows


def parse_tv8_epg(payload: dict[str, Any], event_date: date) -> list[dict[str, Any]]:
    """Normalise TV8's structured schedule into dated programme intervals."""
    rows: list[dict[str, Any]] = []
    range_pattern = re.compile(r"^(\d{2}):(\d{2})\s*-\s*(\d{2}):(\d{2})$")
    for programme in payload.get("programs") or []:
        badge = str(
            ((programme.get("badge") or {}).get("label") or {}).get("text") or ""
        )
        match = range_pattern.match(badge)
        if not match:
            continue
        start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
        start = datetime.combine(event_date, time(start_hour, start_minute), ROME)
        end = datetime.combine(event_date, time(end_hour, end_minute), ROME)
        if end <= start:
            end += timedelta(days=1)
        title = str(((programme.get("title") or {}).get("text")) or "")
        description = str(((programme.get("description") or {}).get("text")) or "")
        rows.append(
            {
                "title": " ".join((title, description)).strip(),
                "start": start.isoformat(),
                "end": end.isoformat(),
            }
        )
    return rows


def _programme_confirms_fixture(
    programme: dict[str, Any], event: dict[str, Any]
) -> datetime | None:
    """Accept only a live-sized EPG block containing both clubs around kick-off."""
    title = _normalize(str(programme.get("title") or ""))
    if "milan" not in title:
        return None
    opponent = (
        str(event.get("away_team") or "")
        if _is_milan(str(event.get("home_team") or ""))
        else str(event.get("home_team") or "")
    )
    opponent_tokens = {
        token
        for token in _team_match_key(opponent).split("-")
        if len(token) >= 4 and token not in {"club", "calcio"}
    }
    if not opponent_tokens or not any(token in title for token in opponent_tokens):
        return None
    try:
        programme_start = datetime.fromisoformat(
            str(programme["start"]).replace("Z", "+00:00")
        ).astimezone(ROME)
        programme_end = datetime.fromisoformat(
            str(programme["end"]).replace("Z", "+00:00")
        ).astimezone(ROME)
    except (KeyError, TypeError, ValueError):
        return None
    kick_off = _event_datetime(event).astimezone(ROME)
    if programme_start.date() != kick_off.date():
        return None
    if not kick_off - timedelta(hours=2) <= programme_start <= kick_off + timedelta(minutes=10):
        return None
    # Requiring a long block rejects news, previews and highlights near kick-off.
    if programme_end < kick_off + timedelta(minutes=75):
        return None
    return programme_start


def _fixture_source_url(source: dict[str, Any], event: dict[str, Any]) -> str:
    family = _competition_family(str(event.get("competition") or ""))
    templates = source.get("url_templates") or {}
    template = str(templates.get(family) or source.get("url_template") or source["url"])
    slugs = source.get("team_slugs") or {}
    home = _team_match_key(str(event.get("home_team") or ""))
    away = _team_match_key(str(event.get("away_team") or ""))
    event_date = _event_datetime(event).date().isoformat()
    values = {
        "home": str(slugs.get(home) or home),
        "away": str(slugs.get(away) or away),
        "date": event_date,
    }
    return template.format(**values)


def _configured_team_search_names(
    team: str, aliases: dict[str, Any] | None = None
) -> list[str]:
    """Return stable, de-duplicated source-specific names for one club."""
    team_key = _team_match_key(team)
    names = [team]
    for canonical, configured in (aliases or {}).items():
        group = [str(canonical), *(str(value) for value in configured or [])]
        keys = {_team_match_key(value) for value in group}
        if team_key in keys:
            names.extend(group)
    result: list[str] = []
    seen: set[str] = set()
    for name in names:
        marker = _normalize(name)
        if marker and marker not in seen:
            seen.add(marker)
            result.append(name)
    return result


def _configured_team_search_key(
    team: str, aliases: dict[str, Any] | None = None
) -> str:
    """Map a localised alias back to its configured canonical search key."""
    team_key = _team_match_key(team)
    for canonical, configured in (aliases or {}).items():
        values = [str(canonical), *(str(value) for value in configured or [])]
        if team_key in {_team_match_key(value) for value in values}:
            return _team_match_key(str(canonical))
    return team_key


def _fixture_query_urls(
    source: dict[str, Any], event: dict[str, Any]
) -> list[str]:
    """Build bounded fixture queries in both team orders and localised aliases."""
    template = str(source.get("query_url_template") or "")
    if not template:
        return [_fixture_source_url(source, event)]

    aliases = source.get("team_aliases") or {}
    home_names = _configured_team_search_names(
        str(event.get("home_team") or ""), aliases
    )
    away_names = _configured_team_search_names(
        str(event.get("away_team") or ""), aliases
    )
    pairs: list[tuple[str, str]] = []
    for home in home_names:
        for away in away_names:
            pairs.extend(((home, away), (away, home)))

    slugs = source.get("team_slugs") or {}
    limit = max(1, min(int(source.get("query_limit") or BROADCAST_QUERY_LIMIT), 12))
    event_date = _event_datetime(event).date().isoformat()
    urls: list[str] = []
    for home, away in pairs:
        home_key = _configured_team_search_key(home, aliases)
        away_key = _configured_team_search_key(away, aliases)
        values = {
            "home": str(slugs.get(home_key) or home_key),
            "away": str(slugs.get(away_key) or away_key),
            "home_slug": str(slugs.get(home_key) or home_key),
            "away_slug": str(slugs.get(away_key) or away_key),
            "home_query": quote(home.strip(), safe=""),
            "away_query": quote(away.strip(), safe=""),
            "date": event_date,
        }
        url = template.format(**values)
        if url not in urls:
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def _verified_official_url(source: dict[str, Any], field: str) -> str | None:
    """Accept configured user links only when they use an allow-listed official host."""
    value = str(source.get(field) or "").strip()
    if not value:
        return None
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    allowed = {
        str(domain).lower().lstrip(".")
        for domain in source.get("official_domains") or []
    }
    if parsed.scheme != "https" or not host or not allowed:
        return None
    if not any(host == domain or host.endswith(f".{domain}") for domain in allowed):
        return None
    return value


def _source_with_page_channels(source: dict[str, Any], html: str) -> dict[str, Any]:
    """Refine a confirmed source with channels explicitly named on its page."""
    channel_pattern = str(source.get("channel_pattern") or "")
    if not channel_pattern:
        return source
    visible = html_module.unescape(re.sub(r"<[^>]+>", " ", html))
    channels = list(
        dict.fromkeys(
            match.group(0)
            for match in re.finditer(channel_pattern, visible, re.IGNORECASE)
        )
    )
    normalized_visible = visible.lower()
    for additional in source.get("additional_channels") or []:
        marker = str(additional.get("marker") or "").lower()
        label = str(additional.get("label") or "").strip()
        if marker and label and marker in normalized_visible:
            channels.append(label)
    if not channels:
        return source
    refined = deepcopy(source)
    refined["broadcaster"] = " / ".join(channels)
    return refined


def _broadcast_option(
    source: dict[str, Any],
    checked_at: str,
    *,
    source_url: str | None = None,
    programme_start: datetime | None = None,
) -> dict[str, Any]:
    option = {
        "country": str(source["country"]),
        "country_code": str(source["country_code"]).upper(),
        "broadcaster": str(source["broadcaster"]),
        "access": str(source["access"]),
        "platforms": str(source.get("platforms") or "streaming"),
        "language": str(source.get("language") or ""),
        "registration_required": bool(source.get("registration_required")),
        "url": str(source.get("public_url") or source_url or source["url"]),
        "source_url": str(source_url or source["url"]),
        "status": "confirmed",
        "broadcast_type": "diretta",
        "verified_at": checked_at,
        "priority": int(source.get("priority") or 0),
    }
    if source.get("replaces_broadcasters"):
        option["_replaces_broadcasters"] = [
            _normalize(str(value)) for value in source["replaces_broadcasters"]
        ]
    if programme_start is not None:
        option["broadcast_start"] = programme_start.astimezone(ROME).isoformat()
        option["broadcast_start_rome"] = programme_start.astimezone(ROME).strftime("%H:%M")
    return option


class _M4Programmes(HTMLParser):
    """Only programme rows for the configured channel; ignore hidden labels."""
    def __init__(self, source: dict[str, Any]) -> None:
        super().__init__()
        self.code = str(source["channel_code"])
        self.prefix = "pg" + str(source["channel_id"]) + "d"
        self.row: dict[str, Any] | None = None
        self.field: str | None = None
        self.hidden = 0
        self.rows: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs = dict(attrs)
        if tag == "li":
            classes = set(str(attrs.get("class") or "").split())
            self.row = ({"start": attrs.get("data-from"), "end": attrs.get("data-till"),
                         "title": "", "teams": ""}
                        if {"program_body", self.code} <= classes else None)
            self.field, self.hidden = None, 0
        if self.row is None:
            return
        if tag == "span":
            self.hidden += 1
        if tag in {"h1", "p"} and str(attrs.get("id") or "").startswith(self.prefix):
            self.field = "title" if tag == "h1" else "teams"

    def handle_endtag(self, tag: str) -> None:
        if tag == "span":
            self.hidden = max(0, self.hidden - 1)
        if tag in {"h1", "p"}:
            self.field = None
        if tag == "li" and self.row is not None:
            self.rows.append(self.row)
            self.row, self.field = None, None

    def handle_data(self, data: str) -> None:
        if self.row is not None and self.field and not self.hidden:
            self.row[self.field] += data


def parse_m4_epg(html: str, event: dict[str, Any], source: dict[str, Any]) -> list[dict[str, Any]]:
    parser = _M4Programmes(source)
    parser.feed(html)
    if _competition_family(str(event.get("competition") or "")) != "europa-league":
        return []
    aliases = source.get("team_aliases") or {}
    home = _team_broadcast_aliases(str(event.get("home_team") or ""), aliases)
    away = _team_broadcast_aliases(str(event.get("away_team") or ""), aliases)
    if not home or not away or home & away or event.get("all_day"):
        return []
    kickoff = _event_datetime(event).astimezone(ROME)
    matches = []
    for row in parser.rows:
        title = _normalize(row["title"])
        text = _normalize(row["title"] + " " + row["teams"])
        if "uefa-labdarugo-europa-liga" not in title:
            continue
        if any(word in text for word in ["osszefoglalo", "ismetles", "-ism", "noi", "u19", "u-19", "u21", "u23"]):
            continue
        teams = re.sub(r"\s+mérkőzés\s*$", "", row["teams"].strip(), flags=re.I)
        sides = re.split(r"\s*[-–—]\s*", teams)
        if len(sides) != 2:
            continue
        left, right = map(_team_match_key, sides)
        if not ((left in home and right in away) or (left in away and right in home)):
            continue
        try:
            start = datetime.fromisoformat(str(row["start"]))
            end = datetime.fromisoformat(str(row["end"]))
            if start.tzinfo is None or end.tzinfo is None or end <= start:
                continue
            # Explicit source offsets must agree with the broadcaster's zone.
            if any(t.utcoffset() != t.astimezone(ZoneInfo(source["timezone"])).utcoffset() for t in (start, end)):
                continue
        except (ValueError, KeyError):
            continue
        matches.append((start.astimezone(ROME), end.astimezone(ROME)))
    merged: list[list[datetime]] = []
    for start, end in sorted(set(matches)):
        if merged and merged[-1][0] <= start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [{"title": f"{event['home_team']} - {event['away_team']}",
             "start": start.isoformat(), "end": end.isoformat()}
            for start, end in merged
            if kickoff - timedelta(minutes=20) <= start <= kickoff + timedelta(minutes=10)]


def _fetch_epg_rows(
    requester: Any,
    source: dict[str, Any],
    relevant: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    source_type = str(source.get("source_type") or "page")
    url = str(source.get("endpoint") or source["url"])
    if source_type == "m4_epg":
        robots = requester.get("https://m4sport.hu/robots.txt", timeout=10, allow_redirects=False)
        robots.raise_for_status()
        if robots.status_code != 200 or "<" in robots.text:
            raise ValueError("M4 robots.txt non verificabile")
        policy = RobotFileParser()
        policy.parse(robots.text.splitlines())
        if not policy.can_fetch("milan-calendar", url):
            raise ValueError("M4 guida esclusa da robots.txt")
        response = requester.get(url, timeout=10, allow_redirects=False)
        response.raise_for_status()
        response.encoding = "utf-8"
        if response.status_code != 200:
            raise ValueError("M4 guida non disponibile senza redirect")
        match = re.search(r"programGuideController\s*=\s*programGuide\(", response.text)
        if not match:
            return [], url
        settings, _ = json.JSONDecoder().raw_decode(response.text[match.end():])
        endpoint = str(settings.get("programGuideInterfaceUrl") or "")
        parsed = urlparse(endpoint)
        if (parsed.scheme != "https" or parsed.hostname != "m4sport.hu"
                or parsed.path != "/wp-content/plugins/hms-global-widgets/widgets/programGuide/programGuideInterface.php"
                or parsed.query or parsed.fragment or not policy.can_fetch("milan-calendar", endpoint)):
            raise ValueError("M4 endpoint non approvato")
        rows = []
        for event in relevant:
            day = _event_datetime(event).astimezone(ZoneInfo(source["timezone"])).date()
            response = requester.post(endpoint, data={
                "ChannelIds": str(source["channel_id"]) + ",",
                "ShortCodes": str(source["channel_code"]) + ",",
                "Names": str(source["broadcaster"]) + ",", "Date": day.isoformat(),
                "Type": "0", "buttonType": "text_type", "videoPageUrl": "https://m4sport.hu/videok", "newDesign": "1",
            }, timeout=10, allow_redirects=False)
            response.raise_for_status()
            response.encoding = "utf-8"
            if response.status_code != 200:
                raise ValueError("M4 palinsesto non disponibile senza redirect")
            rows.extend(parse_m4_epg(response.text, event, source))
        return rows, url
    if source_type == "qazsport_epg":
        # Public dated GET pages contain the schedule as embedded JSON. Do not
        # call Livewire POST endpoints, fetch players or follow redirects.
        robots = requester.get("https://qazsporttv.kz/robots.txt", timeout=10,
                               allow_redirects=False)
        robots.raise_for_status()
        if robots.status_code != 200 or "<" in robots.text:
            raise ValueError("Qazsport robots.txt non verificabile")
        policy = RobotFileParser()
        policy.parse(robots.text.splitlines())
        rows: list[dict[str, Any]] = []
        urls: list[str] = []
        days = set()
        for event in relevant:
            local = _event_datetime(event).astimezone(ALMATY)
            days.add(local.date())
            if local.hour < 6:
                days.add(local.date() - timedelta(days=1))
        for day in sorted(days):
            page_url = f"https://qazsporttv.kz/kz/program/{day.isoformat()}"
            if not policy.can_fetch("milan-calendar", page_url):
                raise ValueError("Qazsport palinsesto escluso da robots.txt")
            response = requester.get(page_url, timeout=10, allow_redirects=False)
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError("Qazsport palinsesto non disponibile senza redirect")
            rows.extend({**row, "source_url": page_url}
                        for row in parse_qazsport_epg(response.text, day))
            urls.append(page_url)
        return rows, urls[0]
    if source_type == "servus_epg":
        if source.get("epg_identity_verified") is not True:
            raise ValueError("Identità del palinsesto ServusTV Austria non verificata")
        response = requester.get(url, timeout=10)
        response.raise_for_status()
        return parse_servus_epg(response.text), url
    if source_type == "tv8_api":
        rows: list[dict[str, Any]] = []
        for event_date in sorted({_event_datetime(event).astimezone(ROME).date() for event in relevant}):
            local_start = datetime.combine(event_date, time.min, ROME)
            local_end = datetime.combine(event_date, time.max, ROME)
            query = urlencode(
                {
                    "from": local_start.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                    "to": local_end.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                }
            )
            response = requester.get(f"{url}?{query}", timeout=10)
            response.raise_for_status()
            rows.extend(parse_tv8_epg(response.json(), event_date))
        return rows, str(source.get("public_url") or source["url"])
    raise ValueError(f"tipo palinsesto non supportato: {source_type}")


def next_international_match(
    events: list[dict[str, Any]], now: datetime
) -> dict[str, Any] | None:
    """Return only the next future official international Milan fixture."""
    future = [
        event
        for event in events
        if _is_official_international_match(event)
        and _event_datetime(event).astimezone(timezone.utc) > now.astimezone(timezone.utc)
        and _normalize(str(event.get("status") or ""))
        not in {"played", "final", "full-time", "ft", "completed", "status-final"}
    ]
    return min(future, key=_event_datetime) if future else None


def _opponent_name(event: dict[str, Any]) -> str:
    return (
        str(event.get("away_team") or "")
        if _is_milan(str(event.get("home_team") or ""))
        else str(event.get("home_team") or "")
    )


def _country_from_registry(
    opponent: str, sources: list[dict[str, Any]]
) -> dict[str, str] | None:
    opponent_key = _team_match_key(opponent)
    for source in sources:
        if str(source.get("country_code") or "").upper() == "IT":
            continue
        if any(
            _normalize(str(keyword)) in opponent_key
            for keyword in source.get("team_keywords") or []
        ):
            return {
                "country": str(source["country"]),
                "country_code": str(source["country_code"]).upper(),
                "source": "broadcast source registry",
            }
    return None


def identify_opponent_country(
    requester: Any,
    event: dict[str, Any],
    sources: list[dict[str, Any]],
) -> tuple[dict[str, str] | None, str | None]:
    """Resolve the opponent country through structured team data, with registry fallback."""
    opponent = _opponent_name(event)
    url = f"{TEAM_COUNTRY_LOOKUP_URL}?{urlencode({'t': opponent})}"
    try:
        response = requester.get(url, timeout=10)
        response.raise_for_status()
        teams = response.json().get("teams") or []
        opponent_key = _team_match_key(opponent)
        ordered = sorted(
            teams,
            key=lambda team: _team_match_key(str(team.get("strTeam") or ""))
            != opponent_key,
        )
        for team in ordered:
            country_name = str(team.get("strCountry") or "").strip()
            if not country_name:
                continue
            country_key = _normalize(country_name)
            for source in sources:
                aliases = {
                    _normalize(str(source.get("country") or "")),
                    *(
                        _normalize(str(alias))
                        for alias in source.get("country_aliases") or []
                    ),
                }
                if country_key in aliases:
                    return {
                        "country": str(source["country"]),
                        "country_code": str(source["country_code"]).upper(),
                        "source": "TheSportsDB team lookup",
                        "source_url": url,
                    }, None
    except (
        requests.RequestException,
        ValueError,
        json.JSONDecodeError,
        AttributeError,
        TypeError,
    ) as exc:
        fallback = _country_from_registry(opponent, sources)
        return fallback, f"Paese avversaria ({opponent}): {exc}"
    fallback = _country_from_registry(opponent, sources)
    return fallback, None if fallback else f"Paese avversaria non identificato: {opponent}"


def _guide_broadcasters(
    html: str,
    event: dict[str, Any],
    broadcaster_sources: list[dict[str, Any]],
    timezone_name: str,
    require_kickoff_time: bool = False,
    team_aliases: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Discover known broadcasters named next to the exact fixture in a TV guide."""
    windows = _fixture_windows(html, event, timezone_name, team_aliases)
    windows = [window for window in windows if "canal-a-confirmar" not in window]
    if require_kickoff_time:
        time_markers = _fixture_time_markers(_event_datetime(event), timezone_name)
        windows = [
            window for window in windows
            if any(marker in window for marker in time_markers)
        ]
    if not windows:
        return []
    found: list[dict[str, Any]] = []
    for broadcaster in broadcaster_sources:
        marker = _normalize(str(broadcaster.get("broadcaster") or ""))
        terms = {
            marker,
            *(
                _normalize(str(term))
                for term in broadcaster.get("match_terms") or []
            ),
        }
        if any(term and term in window for term in terms for window in windows):
            found.append(broadcaster)
    return found


def _guide_document_confirms_fixture(
    html: str,
    event: dict[str, Any],
    source: dict[str, Any],
) -> bool:
    """Verify that a guide document contains the exact dated fixture."""
    if source.get("guide_parser") == "sporekrani":
        return bool(parse_sporekrani_guide(html, event, source))
    timezone_name = str(source.get("timezone") or "Europe/Rome")
    windows = _fixture_windows(
        html, event, timezone_name, source.get("team_aliases") or {}
    )
    if not source.get("require_kickoff_time"):
        return bool(windows)
    time_markers = _fixture_time_markers(_event_datetime(event), timezone_name)
    return any(
        any(marker in window for marker in time_markers) for window in windows
    )


def parse_sporekrani_guide(
    html: str, event: dict[str, Any], source: dict[str, Any]
) -> list[dict[str, Any]]:
    """Read only the current structured football event, never navigation names."""
    marker = re.search(r"window\.__INITIAL_STATE__\s*=\s*", html)
    if not marker:
        return []
    try:
        state, _ = json.JSONDecoder().raw_decode(html[marker.end():])
        current = state["common"]["curr"]["event"]
        if (not isinstance(current, dict) or current.get("sport_id") != 1
                or current.get("event_type_name") != "match"):
            return []
        home, away = str(current["home_name"]), str(current["away_name"])
        if not _valid_first_team_fixture(home, away):
            # Localised aliases are checked below; squad qualifiers must still
            # be rejected even when names differ from the canonical club name.
            if any(marker in f"{home} {away}".lower() for marker in EXCLUDED_SQUADS):
                return []
        aliases = source.get("team_aliases") or {}
        wanted_home = _team_broadcast_aliases(str(event.get("home_team") or ""), aliases)
        wanted_away = _team_broadcast_aliases(str(event.get("away_team") or ""), aliases)
        if not ((_team_match_key(home) in wanted_home and _team_match_key(away) in wanted_away)
                or (_team_match_key(away) in wanted_home and _team_match_key(home) in wanted_away)):
            return []
        family = _competition_family(str(event.get("competition") or ""))
        terms = (source.get("competition_terms") or {}).get(family) or []
        if _normalize(str(current.get("league_name") or "")) not in {_normalize(str(t)) for t in terms}:
            return []
        if event.get("all_day") or not source.get("timezone"):
            return []
        listed = datetime.fromisoformat(str(current["date_time"]))
        zone = ZoneInfo(source["timezone"])
        if listed.tzinfo is None:
            listed = listed.replace(tzinfo=zone)
        if listed.astimezone(ROME) != _event_datetime(event).astimezone(ROME):
            return []
        channels = current["channels"]
        if not isinstance(channels, list):
            return []
        return [{"broadcaster": str(c["name"]).strip(), "country_code": "ZZ",
                 "programme_start": listed.astimezone(ROME).isoformat()}
                for c in channels if isinstance(c, dict) and c.get("active") == 1
                and isinstance(c.get("name"), str) and c["name"].strip()]
    except (KeyError, TypeError, ValueError):
        return []


def _guide_permalink_matches_teams(url: str, event: dict[str, Any], source: dict[str, Any]) -> bool:
    """Prefilter real links before the request cap; never a confirmation itself."""
    path = urlparse(url).path
    dated = re.search(r"/(20\d{2})/(\d{2})/(\d{2})/", path)
    if dated:
        expected = _event_datetime(event).astimezone(ZoneInfo(source.get("timezone") or "Europe/Rome"))
        if "-".join(dated.groups()) != expected.date().isoformat():
            return False
    slug = _normalize(path)
    return all(any(re.search(r"(?:^|-)" + re.escape(alias) + r"(?:-|$)", slug)
                   for alias in _team_broadcast_aliases(str(event.get(key) or ""), source.get("team_aliases") or {}))
               for key in ("home_team", "away_team"))


def _match_permalink_candidates(
    html: str,
    document_url: str,
    source: dict[str, Any],
) -> list[str]:
    """Extract same-provider match permalinks without trusting them as evidence yet."""
    pattern = str(source.get("match_url_pattern") or "")
    if not pattern:
        return []
    configured_domains = {
        str(domain).lower().lstrip(".")
        for domain in source.get("permalink_domains") or []
    }
    document_host = (urlparse(document_url).hostname or "").lower()
    if not configured_domains and document_host:
        configured_domains.add(document_host)

    raw_values = re.findall(r'(?:href|content)=["\']([^"\']+)["\']', html, re.I)
    raw_values.extend(re.findall(r'https?://[^"\'<>\\\s]+', html))
    result: list[str] = []
    for raw in raw_values:
        absolute = urljoin(document_url, html_module.unescape(raw))
        parsed = urlparse(absolute)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host:
            continue
        if configured_domains and not any(
            host == domain or host.endswith(f".{domain}")
            for domain in configured_domains
        ):
            continue
        permalink = parsed._replace(fragment="", query="").geturl()
        if not re.search(pattern, permalink) or permalink in result:
            continue
        result.append(permalink)
    return result


def _macekran_permalink_matches_fixture(
    permalink: str,
    event: dict[str, Any],
    source: dict[str, Any],
) -> bool:
    """Cheaply filter MacEkran links before fetching and fully parsing them."""
    parsed = urlparse(permalink)
    match = re.search(
        r"/mac/(?P<slug>.+)-(?P<date>\d{4}-\d{2}-\d{2})/?$",
        parsed.path,
    )
    if not match:
        return False
    try:
        local_zone = ZoneInfo(str(source.get("timezone") or "Europe/Istanbul"))
    except (KeyError, ValueError):
        local_zone = ZoneInfo("Europe/Istanbul")
    expected_date = _event_datetime(event).astimezone(local_zone).date().isoformat()
    if match.group("date") != expected_date:
        return False

    ignored = {"afc", "ac", "cf", "fc", "football", "club", "team"}

    def tokens(team: str) -> set[str]:
        return {
            token
            for alias in _team_broadcast_aliases(
                team, source.get("team_aliases") or {}
            )
            for token in alias.split("-")
            if len(token) >= 3 and token not in ignored
        }

    slug_tokens = set(_normalize(match.group("slug")).split("-"))
    home_tokens = tokens(str(event.get("home_team") or ""))
    away_tokens = tokens(str(event.get("away_team") or ""))
    return bool(home_tokens & slug_tokens) and bool(away_tokens & slug_tokens)


def _macekran_listing_urls(
    source: dict[str, Any], event: dict[str, Any]
) -> list[str]:
    """Build the small, configured set of public MacEkran discovery pages."""
    templates = source.get("listing_url_templates") or []
    if not isinstance(templates, list):
        return []
    try:
        local_zone = ZoneInfo(str(source.get("timezone") or "Europe/Istanbul"))
    except (KeyError, ValueError):
        local_zone = ZoneInfo("Europe/Istanbul")
    event_date = _event_datetime(event).astimezone(local_zone).date().isoformat()
    team_slugs = source.get("team_slugs") or {}
    milan_slug = str(team_slugs.get("milan") or "ac-milan")
    result: list[str] = []
    for template in templates:
        url = str(template).format(date=event_date, milan_slug=milan_slug)
        if url and url not in result:
            result.append(url)
    return result


def _fetch_macekran_availability(
    requester: Any,
    source: dict[str, Any],
    event: dict[str, Any],
) -> list[dict[str, Any]]:
    """Discover and verify one MacEkran match page with bounded HTTP requests."""
    limit = max(1, min(int(source.get("permalink_limit") or 4), 6))
    timeout = max(1, min(int(source.get("request_timeout") or 10), 20))
    seen_permalinks: set[str] = set()
    fetched_permalinks = 0
    successful_listing = False
    last_error: requests.RequestException | None = None

    def try_permalink(permalink: str) -> list[dict[str, Any]]:
        nonlocal fetched_permalinks, last_error
        if permalink in seen_permalinks or fetched_permalinks >= limit:
            return []
        seen_permalinks.add(permalink)
        fetched_permalinks += 1
        try:
            response = requester.get(permalink, timeout=timeout)
            response.raise_for_status()
        except requests.RequestException as exc:
            last_error = exc
            return []
        return parse_macekran_access_guide(
            response.text,
            event,
            permalink,
            source.get("team_aliases") or {},
        )

    for listing_url in _macekran_listing_urls(source, event):
        try:
            response = requester.get(listing_url, timeout=timeout)
            response.raise_for_status()
        except requests.RequestException as exc:
            last_error = exc
            continue
        successful_listing = True
        for permalink in _match_permalink_candidates(
            response.text, listing_url, source
        ):
            if not _macekran_permalink_matches_fixture(
                permalink, event, source
            ):
                continue
            availability = try_permalink(permalink)
            if availability:
                return availability
            if fetched_permalinks >= limit:
                break
        if fetched_permalinks >= limit:
            break

    fallback = _fixture_source_url(source, event)
    if (
        fetched_permalinks < limit
        and fallback not in seen_permalinks
        and _macekran_permalink_matches_fixture(fallback, event, source)
    ):
        availability = try_permalink(fallback)
        if availability:
            return availability

    if not successful_listing and last_error is not None:
        raise last_error
    return []


def _fetch_guide_documents(
    requester: Any,
    source: dict[str, Any],
    event: dict[str, Any],
) -> list[tuple[str, str]]:
    """Fetch a bounded set of variants, stopping this source on an exact match."""
    source_type = str(source.get("source_type"))
    query_urls = _fixture_query_urls(source, event)
    uses_variants = bool(source.get("query_url_template"))

    # Preserve the established behaviour for all sources outside this first rollout.
    if not uses_variants:
        url = query_urls[0]
        response = requester.get(url, timeout=10)
        response.raise_for_status()
        if source_type != "wordpress_search":
            return [(response.text, url)]
        results = response.json()
        if not isinstance(results, list):
            raise ValueError("risposta ricerca WordPress non valida")
        documents: list[tuple[str, str]] = []
        for item in results[:5]:
            article_url = str(item.get("url") or "") if isinstance(item, dict) else ""
            if not article_url:
                continue
            try:
                article = requester.get(article_url, timeout=10)
                article.raise_for_status()
            except requests.RequestException:
                continue
            documents.append((article.text, article_url))
        return documents

    last_query_error: requests.RequestException | None = None
    last_match_error: requests.RequestException | None = None
    successful_query = False
    seen_permalinks: set[str] = set()
    fetched_permalinks = 0
    permalink_limit = max(1, min(int(source.get("permalink_limit") or 3), 6))
    for query_url in query_urls:
        try:
            response = requester.get(query_url, timeout=10)
            response.raise_for_status()
        except requests.RequestException as exc:
            if exc.response is not None and exc.response.status_code in {403, 429}:
                raise
            last_query_error = exc
            continue
        successful_query = True
        if source_type == "wordpress_search":
            results = response.json()
            if not isinstance(results, list):
                raise ValueError("risposta ricerca WordPress non valida")
            for item in results[:5]:
                article_url = (
                    str(item.get("url") or "") if isinstance(item, dict) else ""
                )
                if not article_url:
                    continue
                try:
                    article = requester.get(article_url, timeout=10)
                    article.raise_for_status()
                except requests.RequestException:
                    continue
                if _guide_document_confirms_fixture(article.text, event, source):
                    return [(article.text, article_url)]
            continue

        listing_confirms_fixture = _guide_document_confirms_fixture(
            response.text, event, source
        )
        permalinks = _match_permalink_candidates(response.text, query_url, source)
        if source.get("filter_fixture_permalinks"):
            permalinks = [url for url in permalinks if _guide_permalink_matches_teams(url, event, source)]
        if not listing_confirms_fixture and not source.get("discover_match_permalinks"):
            continue
        for permalink in permalinks:
            if permalink in seen_permalinks or fetched_permalinks >= permalink_limit:
                continue
            seen_permalinks.add(permalink)
            if permalink == query_url:
                if listing_confirms_fixture:
                    return [(response.text, query_url)]
                continue
            try:
                fetched_permalinks += 1
                match_page = requester.get(permalink, timeout=10)
                match_page.raise_for_status()
            except requests.RequestException as exc:
                if exc.response is not None and exc.response.status_code in {403, 429}:
                    raise
                last_match_error = exc
                continue
            if _guide_document_confirms_fixture(match_page.text, event, source):
                return [(match_page.text, permalink)]
            if source.get("guide_parser") == "sporekrani" and "window.__INITIAL_STATE__" not in match_page.text:
                raise ValueError("pagina partita Spor Ekranı priva dei dati strutturati attesi")
        # The listing itself is still exact evidence, but an unverified link is not.
        if listing_confirms_fixture:
            return [(response.text, query_url)]
    if not successful_query and last_query_error is not None:
        raise last_query_error
    if last_match_error is not None:
        raise last_match_error
    return []


def _walk_json_objects(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json_objects(child)


def parse_structured_broadcast_guide(
    html: str,
    event: dict[str, Any],
    team_aliases: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Discover match-specific broadcasters from schema.org JSON-LD."""
    expected_start = _event_datetime(event).astimezone(timezone.utc)
    home_aliases = _team_broadcast_aliases(
        str(event.get("home_team") or ""), team_aliases
    )
    away_aliases = _team_broadcast_aliases(
        str(event.get("away_team") or ""), team_aliases
    )
    discovered: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    scripts = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.DOTALL | re.IGNORECASE,
    )
    for raw in scripts:
        try:
            payload = json.loads(html_module.unescape(raw))
        except (json.JSONDecodeError, TypeError):
            continue
        for item in _walk_json_objects(payload):
            if item.get("@type") != "BroadcastEvent":
                continue
            fixture = item.get("broadcastOfEvent") or {}
            if not isinstance(fixture, dict):
                continue
            home = _team_match_key(str((fixture.get("homeTeam") or {}).get("name") or ""))
            away = _team_match_key(str((fixture.get("awayTeam") or {}).get("name") or ""))
            if home not in home_aliases or away not in away_aliases:
                continue
            try:
                listed_start = datetime.fromisoformat(
                    str(fixture.get("startDate") or item.get("startDate") or "")
                    .replace("Z", "+00:00")
                ).astimezone(timezone.utc)
            except ValueError:
                continue
            if abs((listed_start - expected_start).total_seconds()) > 15 * 60:
                continue
            services = item.get("publishedOn") or []
            if isinstance(services, dict):
                services = [services]
            for service in services:
                if not isinstance(service, dict):
                    continue
                name = str(service.get("name") or "").strip()
                source_url = str(service.get("sameAs") or "").strip()
                if not name:
                    continue
                key = (_normalize(name), source_url)
                if key in seen:
                    continue
                seen.add(key)
                area = service.get("areaServed") or {}
                country = str(area.get("name") or "") if isinstance(area, dict) else ""
                discovered.append(
                    {
                        "broadcaster": name,
                        "source_url": source_url,
                        "country": country,
                        "programme_start": listed_start.isoformat(),
                    }
                )
    return discovered


def parse_sport_tv_guide(
    html: str,
    event: dict[str, Any],
    source_schedule: str,
    team_aliases: dict[str, Any] | None = None,
    timezone_name: str = "Europe/Rome",
) -> list[dict[str, Any]]:
    """Parse broadcasters from one verified Sport TV Guide match page."""
    parsed_schedule = urlparse(source_schedule)
    if (
        parsed_schedule.scheme != "https"
        or not parsed_schedule.hostname
        or not re.search(r"/(?:[a-z]{2}/)?event/.+/\d+/?$", parsed_schedule.path)
    ):
        return []

    windows = _fixture_windows(html, event, timezone_name, team_aliases)
    time_markers = _fixture_time_markers(_event_datetime(event), timezone_name)
    if not any(
        any(marker in window for marker in time_markers) for window in windows
    ):
        return []

    active_name = ""
    programme_start: datetime | None = None
    channel_info = re.search(
        r'<div[^>]+id=["\']channelInfo["\'][^>]*>(.*?)</div>\s*<h3',
        html,
        re.DOTALL | re.IGNORECASE,
    )
    if channel_info:
        details = channel_info.group(1)
        station_match = re.search(
            r'<div[^>]+class=["\'][^"\']*\bstation\s+full\b[^"\']*["\'][^>]*>'
            r"(.*?)</div>",
            details,
            re.DOTALL | re.IGNORECASE,
        )
        time_match = re.search(
            r'<div[^>]+class=["\'][^"\']*\btime\s+full\b[^"\']*["\'][^>]*>'
            r".*?(\d{1,2}:\d{2}).*?</div>",
            details,
            re.DOTALL | re.IGNORECASE,
        )
        date_match = re.search(
            r'<div[^>]+class=["\'][^"\']*\bdate\s+full\b[^"\']*["\'][^>]*>'
            r"(.*?)</div>",
            details,
            re.DOTALL | re.IGNORECASE,
        )
        if station_match:
            station_text = html_module.unescape(
                re.sub(r"<[^>]+>", " ", station_match.group(1))
            )
            active_name = _normalize(station_text.split("/")[0].strip())
        if time_match and date_match:
            date_text = html_module.unescape(
                re.sub(r"<[^>]+>", " ", date_match.group(1))
            )
            date_value = re.search(
                r"(\d{1,2}[-./]\d{1,2}[-./]\d{4})", date_text
            )
            if date_value:
                for date_format in ("%m-%d-%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y"):
                    try:
                        local_date = datetime.strptime(
                            date_value.group(1), date_format
                        ).date()
                        local_time = datetime.strptime(
                            time_match.group(1), "%H:%M"
                        ).time()
                        programme_start = datetime.combine(
                            local_date, local_time, ZoneInfo(timezone_name)
                        )
                        break
                    except ValueError:
                        continue

    station_pattern = re.compile(
        r'<div\b(?P<attrs>[^>]*\bclass=["\'][^"\']*\bstationLive\b[^"\']*["\'][^>]*)>'
        r"(?P<label>.*?)</div>",
        re.DOTALL | re.IGNORECASE,
    )
    discovered: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for station in station_pattern.finditer(html):
        attrs = {
            key.lower(): html_module.unescape(value)
            for key, value in re.findall(
                r'([\w-]+)=["\']([^"\']*)["\']', station.group("attrs")
            )
        }
        label = html_module.unescape(
            re.sub(r"<[^>]+>", " ", station.group("label"))
        ).strip()
        channel = re.match(r"\s*(.*?)\s*\[([A-Za-z]{2})\]", label)
        if not channel:
            channel = re.match(
                r"\s*(.*?)\s*\[([A-Za-z]{2})\]", attrs.get("title", "")
            )
        if not channel:
            continue
        broadcaster = channel.group(1).strip()
        country_code = channel.group(2).upper()
        key = (_normalize(broadcaster), country_code)
        if not broadcaster or key in seen:
            continue
        seen.add(key)
        item: dict[str, Any] = {
            "broadcaster": broadcaster,
            "country": "",
            "country_code": country_code,
            "source_schedule": source_schedule,
        }
        class_names = attrs.get("class", "").split()
        if programme_start is not None and (
            "active" in class_names and key[0] == active_name
        ):
            item["programme_start"] = programme_start.isoformat()
        discovered.append(item)
    return discovered


def parse_macekran_access_guide(
    html: str,
    event: dict[str, Any],
    source_schedule: str,
    team_aliases: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Parse explicit per-broadcaster access claims from a verified match page."""
    parsed_schedule = urlparse(source_schedule)
    if (
        parsed_schedule.scheme != "https"
        or not parsed_schedule.hostname
        or not re.search(r"/mac/.+-\d{4}-\d{2}-\d{2}/?$", parsed_schedule.path)
    ):
        return []

    expected_start = _event_datetime(event).astimezone(timezone.utc)
    home_aliases = _team_broadcast_aliases(
        str(event.get("home_team") or ""), team_aliases
    )
    away_aliases = _team_broadcast_aliases(
        str(event.get("away_team") or ""), team_aliases
    )
    objects: list[dict[str, Any]] = []
    for raw in re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.DOTALL | re.IGNORECASE,
    ):
        try:
            objects.extend(_walk_json_objects(json.loads(html_module.unescape(raw))))
        except (json.JSONDecodeError, TypeError):
            continue

    event_ids: set[str] = set()
    for item in objects:
        if item.get("@type") != "SportsEvent":
            continue
        home = _team_match_key(str((item.get("homeTeam") or {}).get("name") or ""))
        away = _team_match_key(str((item.get("awayTeam") or {}).get("name") or ""))
        if home not in home_aliases or away not in away_aliases:
            continue
        try:
            listed_start = datetime.fromisoformat(
                str(item.get("startDate") or "").replace("Z", "+00:00")
            ).astimezone(timezone.utc)
        except ValueError:
            continue
        if abs((listed_start - expected_start).total_seconds()) > 15 * 60:
            continue
        event_id = str(item.get("@id") or "")
        if event_id:
            event_ids.add(event_id)
    if not event_ids:
        return []

    confirmed_broadcasters: set[str] = set()
    for item in objects:
        if item.get("@type") != "BroadcastEvent":
            continue
        broadcast_event = item.get("broadcastOfEvent") or {}
        if not isinstance(broadcast_event, dict):
            continue
        if str(broadcast_event.get("@id") or "") not in event_ids:
            continue
        service = item.get("publishedOn") or {}
        services = service if isinstance(service, list) else [service]
        for broadcaster in services:
            if isinstance(broadcaster, dict) and broadcaster.get("name"):
                confirmed_broadcasters.add(
                    _normalize(str(broadcaster["name"]))
                )
    if not confirmed_broadcasters:
        return []

    table = re.search(
        r"<table[^>]*>.*?<th[^>]*>\s*Kanal\s*</th>.*?<tbody>(.*?)</tbody>",
        html,
        re.DOTALL | re.IGNORECASE,
    )
    if not table:
        return []

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table.group(1), re.DOTALL | re.I):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.DOTALL | re.I)
        if len(cells) < 4:
            continue
        title = re.search(r'\btitle=["\']([^"\']+)["\']', cells[0], re.I)
        if not title:
            continue
        broadcaster = html_module.unescape(title.group(1)).strip()
        broadcaster_key = _normalize(broadcaster)
        if broadcaster_key not in confirmed_broadcasters or broadcaster_key in seen:
            continue

        values = [
            " ".join(
                html_module.unescape(re.sub(r"<[^>]+>", " ", cell)).split()
            )
            for cell in cells[1:4]
        ]
        access_type, platforms, price = values
        access_text = f"{access_type} {price}".casefold()
        free_claim = "ücretsiz" in access_text or "ucretsiz" in access_text
        paid_claim = bool(
            re.search(r"(?:₺|€|\$|£|/\s*(?:ay|month)|\bsubscription\b)", access_text)
        ) or "ücretli" in access_text
        if free_claim == paid_claim:
            continue

        platform_key = _normalize(platforms)
        has_web = "web" in platform_key
        has_tv = any(
            marker in platform_key
            for marker in ("uydu", "satellite", "tv", "televizyon")
        )
        item: dict[str, Any] = {
            "broadcaster": broadcaster,
            "source_url": source_schedule,
            "subscription_required": paid_claim,
        }
        if free_claim:
            item["broadcast_free"] = has_tv
            item["web_stream_free"] = True if has_web else "unknown"
        else:
            item["broadcast_free"] = False
            item["web_stream_free"] = False if has_web else "unknown"
        seen.add(broadcaster_key)
        result.append(item)
    return result


def score_broadcast_evidence(
    evidence: list[dict[str, Any]], rights_confirmed: bool = False
) -> int:
    """Score independent evidence without turning generic rights into match proof."""
    types = {str(item.get("source_type") or "") for item in evidence}
    if "official_match" in types:
        return 100
    if "official_epg" in types:
        return 95
    guide_sources = {
        str(item.get("source_url") or "")
        for item in evidence
        if item.get("source_type") == "guide"
    }
    if len(guide_sources) >= 2:
        return 90
    if guide_sources and rights_confirmed:
        # Generic territorial rights add context, but do not confirm that this
        # particular fixture was selected by the broadcaster.
        return 75
    if guide_sources:
        return 70
    if rights_confirmed:
        return 60
    return 0


def classify_broadcast_candidate(
    access: str,
    confidence: int,
    *,
    rights_confirmed: bool,
    match_confirmed: bool,
) -> str:
    """Keep territorial rights separate from proof of the individual fixture."""
    if match_confirmed and confidence >= BROADCAST_CONFIDENCE_THRESHOLD:
        if access == "free":
            return "CONFIRMED_FREE"
        if access in {"paid", "included"}:
            return "CONFIRMED_PAY"
    if access == "free" and rights_confirmed:
        return "POSSIBLE_FREE"
    return "UNKNOWN"


def _broadcast_season(event: dict[str, Any]) -> tuple[int, str]:
    explicit = str(event.get("season") or "").strip()
    range_match = re.search(r"(20\d{2})\s*[/\-]\s*(?:20)?(\d{2})", explicit)
    if range_match:
        start = int(range_match.group(1))
        return start, f"{start}/{range_match.group(2)}"
    year_match = re.fullmatch(r"20\d{2}", explicit)
    if year_match:
        start = int(explicit)
        return start, explicit
    start = season_start(_event_datetime(event).astimezone(ROME).date())
    return start, f"{start}/{str(start + 1)[-2:]}"


def _source_temporal_scope(
    source: dict[str, Any], event: dict[str, Any]
) -> tuple[bool, bool]:
    """Return (source active, generic rights are season/date bounded)."""
    event_start = _event_datetime(event).astimezone(timezone.utc)
    event_season, _ = _broadcast_season(event)
    from_season = source.get("rights_from_season")
    through_season = source.get("rights_through_season")
    valid_from = source.get("rights_valid_from")
    valid_to = source.get("rights_valid_to")
    has_temporal_bounds = any(
        value not in (None, "")
        for value in (from_season, through_season, valid_from, valid_to)
    )
    if from_season not in (None, "") and event_season < int(from_season):
        return False, has_temporal_bounds
    if through_season not in (None, "") and event_season > int(through_season):
        return False, has_temporal_bounds
    for raw, is_start in ((valid_from, True), (valid_to, False)):
        if raw in (None, ""):
            continue
        try:
            boundary = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if boundary.tzinfo is None:
                boundary = boundary.replace(tzinfo=timezone.utc)
            boundary = boundary.astimezone(timezone.utc)
        except ValueError:
            return True, False
        if is_start and event_start < boundary:
            return False, has_temporal_bounds
        if not is_start and event_start > boundary:
            return False, has_temporal_bounds
    return True, has_temporal_bounds


def _broadcast_cache_keys(
    event: dict[str, Any], country_code: str
) -> tuple[str, str]:
    _, season_key = _broadcast_season(event)
    competition = _competition_family(str(event.get("competition") or ""))
    date_key = _event_datetime(event).astimezone(ROME).date().isoformat()
    teams = "|".join(
        (
            _team_match_key(str(event.get("home_team") or "")),
            _team_match_key(str(event.get("away_team") or "")),
        )
    )
    return (
        f"{competition}|{season_key}|{country_code.upper()}",
        f"{competition}|{season_key}|{date_key}|{teams}",
    )


class _BroadcastRequestCache:
    """Run-local cache of read-only guide requests, including HTTP failures.

    POST is used only by existing read-only EPG adapters. Its body is part of
    the key, so dates/channels never share responses accidentally.
    """
    def __init__(self, requester: Any) -> None:
        self.requester = requester
        self.cache: dict[str, Any] = {}

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        key = json.dumps([method, url, kwargs], sort_keys=True, default=str)
        if key not in self.cache:
            try:
                response = getattr(self.requester, method)(url, **kwargs)
                LOGGER.info("Broadcast HTTP %s %s -> %s", method.upper(), url,
                            getattr(response, "status_code", "unknown"))
                self.cache[key] = response
            except requests.RequestException as exc:
                LOGGER.warning("Broadcast HTTP %s %s -> %s", method.upper(), url, exc)
                self.cache[key] = exc
        cached = self.cache[key]
        if isinstance(cached, requests.RequestException):
            raise cached
        return cached

    def get(self, url: str, **kwargs: Any) -> Any:
        return self._request("get", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        return self._request("post", url, **kwargs)


def apply_verified_broadcasts(
    session: requests.Session,
    events: list[dict[str, Any]],
    previous: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    checked_at: str,
    now: datetime,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Recheck up to three upcoming international fixtures within 21 days.

    Source-specific (shorter) horizons still apply. Cache lifetime is one run,
    never a permanent negative result: new schedules are retried on every run.
    """
    result = deepcopy(events)
    for event in result:
        if not _is_official_international_match(event):
            continue
        old = next((item for item in previous if _same_long_range_fixture(item, event)), None) or next(
            (item for item in previous if _same_fixture(item, event, unordered=True)), None)
        if old:
            for key, value in old.items():
                if (key.startswith(("broadcast_", "opponent_country")) or key in {
                    "primary_italian_broadcast", "free_italian_broadcasts",
                    "foreign_free_broadcasts", "foreign_possible_broadcasts", "foreign_tv_broadcasts",
                }):
                    event.setdefault(key, deepcopy(value))
    pending = sorted((i for i, event in enumerate(result)
                      if next_international_match([event], now) is not None
                      and _event_datetime(event).astimezone(ROME).date()
                      <= now.astimezone(ROME).date() + timedelta(days=BROADCAST_GUIDE_HORIZON_DAYS)),
                     key=lambda i: _event_datetime(result[i]))[:BROADCAST_FIXTURE_LIMIT]
    optional = requests.Session() if isinstance(session, requests.Session) else None
    if optional is not None:
        optional.headers.update(session.headers)
    requester = _BroadcastRequestCache(optional if optional is not None else session)
    errors: list[str] = []
    try:
        for index in pending:
            result, fixture_errors = _apply_verified_broadcast_fixture(
                requester, result, previous, sources, checked_at, now, index)
            errors.extend(fixture_errors)
            target = result[index]
            label = target.get("title") or f"{target.get('home_team', '')} - {target.get('away_team', '')}"
            confirmed = [c["broadcaster"] for c in target.get("broadcast_candidates", []) if c.get("match_confirmed")]
            LOGGER.info("Broadcast result %s [%s]: confirmed_tv=%s; source_errors=%d",
                        label, target.get("start"), confirmed or "none", len(fixture_errors))
            for error in fixture_errors:
                LOGGER.warning("Broadcast source error [%s]: %s", label, error)
    finally:
        if optional is not None:
            optional.close()
    return result, errors


def _apply_verified_broadcast_fixture(
    session: requests.Session,
    events: list[dict[str, Any]],
    previous: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    checked_at: str,
    now: datetime,
    target_index: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Existing resolver, unchanged scoring, applied to one selected fixture."""
    result = deepcopy(events)
    target = result[target_index]
    label = target.get("title") or f"{target.get('home_team', '')} - {target.get('away_team', '')}"

    # Presentation only, for newly resolved international fixtures. Historical
    # entries and domestic competitions retain their existing descriptions.
    target["broadcast_notes_compact"] = True
    # Opt in only freshly resolved international fixtures, preserving old notes.
    target["broadcast_show_possible"] = True

    errors: list[str] = []
    evidence_by_broadcaster: dict[tuple[str, str], dict[str, Any]] = {}
    availability_by_broadcaster: dict[
        tuple[str, str], list[dict[str, Any]]
    ] = {}
    failed_broadcasters: set[tuple[str, str]] = set()
    optional_session: requests.Session | None = None
    requester: Any = session
    if isinstance(session, requests.Session):
        optional_session = requests.Session()
        optional_session.headers.update(session.headers)
        requester = optional_session
    try:
        opponent_country, country_error = identify_opponent_country(
            requester, target, sources
        )
        if country_error:
            errors.append(country_error)
        if opponent_country:
            target["opponent_country"] = opponent_country["country"]
            target["opponent_country_code"] = opponent_country["country_code"]
            target["opponent_country_source"] = opponent_country["source"]
            if opponent_country.get("source_url"):
                target["opponent_country_source_url"] = opponent_country["source_url"]

        opponent_code = str((opponent_country or {}).get("country_code") or "").upper()
        configured_countries = {
            str(source.get("country_code") or "").upper() for source in sources
        }
        # The registry is intentionally finite. Query every configured free source,
        # while foreign pay sources are useful only for the opponent's market.
        allowed_countries = {
            country for country in configured_countries
            if country == "IT"
            or country == opponent_code
            or any(
                str(source.get("country_code") or "").upper() == country
                and (
                    source.get("access") == "free"
                    or str(source.get("source_type") or "")
                    in BROADCAST_GUIDE_SOURCE_TYPES | BROADCAST_ACCESS_SOURCE_TYPES
                )
                for source in sources
            )
        }
        broadcaster_sources = [
            source
            for source in sources
            if str(source.get("source_type") or "page")
            not in BROADCAST_GUIDE_SOURCE_TYPES | BROADCAST_ACCESS_SOURCE_TYPES
            and (str(source.get("country_code") or "").upper() in allowed_countries
                 or source.get("monitor_international") is True)
        ]

        def add_evidence(
            broadcaster: dict[str, Any], item: dict[str, Any]
        ) -> None:
            key = (
                str(broadcaster["country_code"]).upper(),
                _normalize(str(broadcaster["broadcaster"])),
            )
            bucket = evidence_by_broadcaster.setdefault(
                key, {"source": deepcopy(broadcaster), "evidence": []}
            )
            if not any(
                existing.get("source_url") == item.get("source_url")
                and existing.get("source_type") == item.get("source_type")
                for existing in bucket["evidence"]
            ):
                bucket["evidence"].append(item)

        ordered_sources = sorted(
            sources,
            key=lambda item: (
                int(item.get("market_tier") or 3),
                -int(item.get("priority") or 0),
            ),
        )
        for source in ordered_sources:
            country_code = str(source.get("country_code") or "").upper()
            if country_code not in allowed_countries and source.get("monitor_international") is not True:
                continue
            competition_families = {
                _normalize(str(item)) for item in source.get("competition_families") or []
            }
            horizon = int(source.get("lookahead_days") or BROADCAST_GUIDE_HORIZON_DAYS)
            event_date = _event_datetime(target).astimezone(ROME).date()
            source_active, rights_temporally_valid = _source_temporal_scope(
                source, target
            )
            if (
                event_date > now.astimezone(ROME).date() + timedelta(days=horizon)
                or not source_active
                or (
                    competition_families
                    and _competition_family(str(target.get("competition") or ""))
                    not in competition_families
                )
            ):
                LOGGER.info("Broadcast source %s [%s]: skipped (date/season/competition outside scope)",
                            source["broadcaster"], label)
                continue
            source_type = str(source.get("source_type") or "page")
            if source_type == "registry_only":
                # Identity/link metadata for guide reconciliation, not a schedule.
                continue
            LOGGER.info("Broadcast source %s [%s]: checking %s", source["broadcaster"],
                        label, source_type)
            source_key = (country_code, _normalize(str(source["broadcaster"])))
            if (
                source.get("rights_confirmed")
                and rights_temporally_valid
                and source_type
                not in BROADCAST_GUIDE_SOURCE_TYPES | BROADCAST_ACCESS_SOURCE_TYPES
            ):
                evidence_by_broadcaster.setdefault(
                    source_key, {"source": deepcopy(source), "evidence": []}
                )
            if source_type in {"servus_epg", "tv8_api", "qazsport_epg", "m4_epg"}:
                try:
                    programmes, guide_url = _fetch_epg_rows(
                        requester, source, [target]
                    )
                except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
                    errors.append(f"{source['broadcaster']}: {exc}")
                    failed_broadcasters.add(source_key)
                    continue
                if source_type == "qazsport_epg":
                    for programme in programmes:
                        start = qazsport_fixture_start(
                            programme, target, source,
                            _competition_family(str(target.get("competition") or "")))
                        if start:
                            add_evidence(source, {
                                "source_type": "official_epg",
                                "source_url": programme["source_url"],
                                "verified_at": checked_at,
                                "programme_start": start.isoformat(),
                                "schedule_date": programme["schedule_date"],
                            })
                    continue
                starts = [
                    start
                    for programme in programmes
                    if (start := _programme_confirms_fixture(programme, target))
                ]
                if starts:
                    add_evidence(
                        source,
                        {
                            "source_type": "official_epg",
                            "source_url": guide_url,
                            "verified_at": checked_at,
                            "programme_start": min(starts).isoformat(),
                        },
                    )
                LOGGER.info("Broadcast EPG %s [%s]: %d programmes; match_confirmed=%s",
                            source["broadcaster"], label, len(programmes), bool(starts))
                continue

            if source_type in BROADCAST_ACCESS_SOURCE_TYPES:
                try:
                    availabilities = _fetch_macekran_availability(
                        requester, source, target
                    )
                except requests.RequestException as exc:
                    errors.append(
                        f"{source['broadcaster']} ({label}): {exc}"
                    )
                    continue
                for availability in availabilities:
                    discovered_name = _normalize(availability["broadcaster"])
                    matching_keys: set[tuple[str, str]] = set()
                    for broadcaster in broadcaster_sources:
                        names = {
                            _normalize(str(broadcaster.get("broadcaster") or "")),
                            *(
                                _normalize(str(term))
                                for term in broadcaster.get("match_terms") or []
                            ),
                        }
                        if discovered_name in names:
                            matching_keys.add((
                                str(broadcaster.get("country_code") or "").upper(),
                                _normalize(str(broadcaster.get("broadcaster") or "")),
                            ))
                    for key, bucket in evidence_by_broadcaster.items():
                        names = {
                            _normalize(str(bucket["source"].get("broadcaster") or "")),
                            *(
                                _normalize(str(term))
                                for term in bucket["source"].get("match_terms") or []
                            ),
                        }
                        if discovered_name in names:
                            matching_keys.add(key)
                    if len(matching_keys) != 1:
                        continue
                    key = next(iter(matching_keys))
                    availability_by_broadcaster.setdefault(key, []).append({
                        **availability,
                        "verified_at": checked_at,
                        "guide": str(source["broadcaster"]),
                    })
                continue

            if source_type in BROADCAST_GUIDE_SOURCE_TYPES:
                try:
                    documents = _fetch_guide_documents(requester, source, target)
                    LOGGER.info("Broadcast guide %s [%s]: %d documents (not necessarily match-confirmed)",
                                source["broadcaster"], label, len(documents))
                except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
                    errors.append(f"{source['broadcaster']} ({label}): {exc}")
                    continue
                timezone_name = str(source.get("timezone") or "Europe/Rome")
                for html, document_url in documents:
                    if source.get("discover_broadcasters"):
                        if source.get("guide_parser") == "sporekrani":
                            discovered_broadcasters = parse_sporekrani_guide(html, target, source)
                        elif source.get("guide_parser") == "sport_tv_guide":
                            discovered_broadcasters = parse_sport_tv_guide(
                                html,
                                target,
                                document_url,
                                source.get("team_aliases") or {},
                                timezone_name,
                            )
                        else:
                            discovered_broadcasters = parse_structured_broadcast_guide(
                                html, target, source.get("team_aliases") or {}
                            )
                        for discovered in discovered_broadcasters:
                            discovered_name = _normalize(discovered["broadcaster"])
                            discovered_country_code = str(
                                discovered.get("country_code") or ""
                            ).upper()
                            known = next(
                                (
                                    item for item in broadcaster_sources
                                    if discovered_name
                                    in {
                                        _normalize(str(item.get("broadcaster") or "")),
                                        *(
                                            _normalize(str(term))
                                            for term in item.get("match_terms") or []
                                        ),
                                    }
                                    and (
                                        not discovered_country_code
                                        or discovered_country_code == "ZZ"
                                        or str(item.get("country_code") or "").upper()
                                        == discovered_country_code
                                    )
                                ),
                                None,
                            )
                            broadcaster = known or {
                                "country": (
                                    discovered.get("country")
                                    or discovered_country_code
                                    or "Da determinare"
                                ),
                                "country_code": discovered_country_code or "ZZ",
                                "broadcaster": discovered["broadcaster"],
                                "access": "unknown",
                                "platforms": "TV/streaming da verificare",
                                "url": document_url,
                                "priority": 0,
                                "market_tier": 3,
                                "discovered_dynamically": True,
                            }
                            add_evidence(
                                broadcaster,
                                {
                                    "source_type": "guide",
                                    "source_url": document_url,
                                    "broadcaster_page": discovered.get("source_url"),
                                    "verified_at": checked_at,
                                    "guide": str(source["broadcaster"]),
                                    "programme_start": discovered.get("programme_start"),
                                },
                            )
                    if source.get("guide_parser") not in {"sport_tv_guide", "sporekrani"}:
                        for broadcaster in _guide_broadcasters(
                            html,
                            target,
                            [
                                item for item in broadcaster_sources
                                if source.get("country_scope") == "*"
                                or str(item.get("country_code") or "").upper()
                                == country_code
                            ],
                            timezone_name,
                            bool(source.get("require_kickoff_time")),
                            source.get("team_aliases") or {},
                        ):
                            add_evidence(
                                broadcaster,
                                {
                                    "source_type": "guide",
                                    "source_url": document_url,
                                    "verified_at": checked_at,
                                    "guide": str(source["broadcaster"]),
                                },
                            )
                continue

            url = _fixture_source_url(source, target)
            try:
                response = requester.get(url, timeout=10)
                response.raise_for_status()
            except requests.RequestException as exc:
                errors.append(f"{source['broadcaster']} ({label}): {exc}")
                failed_broadcasters.add(source_key)
                continue

            timezone_name = str(source.get("timezone") or "Europe/Rome")
            strict_programme = source.get("fixture_validation") == "cbc_programme"
            if strict_programme and _cbc_fixture_state(
                response.text, target, timezone_name, source.get("team_aliases") or {}
            ) == "pending":
                evidence_by_broadcaster.setdefault(
                    source_key, {"source": deepcopy(source), "evidence": []})
            if page_confirms_fixture(
                response.text,
                target,
                str(source["broadcaster"]),
                timezone_name,
                bool(source.get("require_kickoff_time")),
                source.get("team_aliases") or {},
                strict_programme=strict_programme,
            ):
                refined = _source_with_page_channels(source, response.text)
                add_evidence(
                    refined,
                    {
                        "source_type": "official_match",
                        "source_url": url,
                        "verified_at": checked_at,
                    },
                )
    finally:
        if optional_session is not None:
            optional_session.close()

    previous_target = next(
        (item for item in previous if _same_long_range_fixture(item, target)), None
    ) or next(
        (item for item in previous if _same_fixture(item, target, unordered=True)), None
    )
    candidates: list[dict[str, Any]] = []
    for broadcaster_key, bucket in evidence_by_broadcaster.items():
        source = bucket["source"]
        evidence = bucket["evidence"]
        availability_evidence = availability_by_broadcaster.get(
            broadcaster_key, []
        )

        def resolved_availability(field: str, default: Any) -> Any:
            values: list[Any] = []
            for item in availability_evidence:
                value = item.get(field)
                if value in (None, "unknown") or value in values:
                    continue
                values.append(value)
            return values[0] if len(values) == 1 else default

        _, rights_temporally_valid = _source_temporal_scope(source, target)
        rights_confirmed = bool(
            source.get("rights_confirmed") and rights_temporally_valid
        )
        match_confirmed = bool(evidence)
        confidence = score_broadcast_evidence(evidence, rights_confirmed)
        best = (
            max(
                evidence,
                key=lambda item: {
                    "official_match": 3, "official_epg": 2, "guide": 1
                }.get(str(item.get("source_type")), 0),
            )
            if evidence else {}
        )
        access = str(source["access"])
        status = classify_broadcast_candidate(
            access,
            confidence,
            rights_confirmed=rights_confirmed,
            match_confirmed=match_confirmed,
        )
        watch_url = _verified_official_url(source, "watch_url")
        broadcaster_home_url = _verified_official_url(
            source, "broadcaster_home_url"
        )
        source_schedule = str(best.get("source_url") or "") or None
        season_start_year, season_key = _broadcast_season(target)
        rights_cycle = str(source.get("rights_cycle") or "") or None
        if rights_cycle is None and source.get("rights_from_season") not in (None, ""):
            first = int(source["rights_from_season"])
            last = int(source.get("rights_through_season") or first)
            rights_cycle = (
                f"{first}/{str(first + 1)[-2:]}"
                if first == last
                else f"{first}/{str(first + 1)[-2:]}-{last}/{str(last + 1)[-2:]}"
            )
        rights_cache_key, fixture_cache_key = _broadcast_cache_keys(
            target, str(source["country_code"])
        )
        broadcast_free = resolved_availability(
            "broadcast_free",
            # A Qazsport TV listing proves carriage, not free TV access.
            # In particular, bool("unknown") must not turn this into True.
            source.get("broadcast_free", "unknown")
            if source.get("source_type") in {"qazsport_epg", "m4_epg"}
            else bool(source.get("broadcast_free", access == "free"))
        )
        web_stream_free = resolved_availability(
            "web_stream_free", source.get("web_stream_free", "unknown")
        )
        registration_required = resolved_availability(
            "subscription_required", bool(source.get("registration_required"))
        )
        candidate = {
            "match": str(
                target.get("title")
                or f"{target.get('home_team', '')} - {target.get('away_team', '')}"
            ),
            "competition": str(target.get("competition") or ""),
            "date": _event_datetime(target).astimezone(ROME).date().isoformat(),
            "season": season_key,
            "season_start": season_start_year,
            "rights_cycle": rights_cycle,
            "rights_valid_from": source.get("rights_valid_from"),
            "rights_valid_to": source.get("rights_valid_to"),
            "rights_cache_key": rights_cache_key,
            "fixture_cache_key": fixture_cache_key,
            "country": str(source["country"]),
            "country_code": str(source["country_code"]).upper(),
            "broadcaster": str(source["broadcaster"]),
            "source_type": str(best.get("source_type") or "rights"),
            "source_url": str(
                source_schedule or source.get("rights_source_url") or source["url"]
            ),
            "source_rights": str(source.get("rights_source_url") or "") or None,
            "source_schedule": source_schedule,
            "evidence": evidence,
            "verified_at": checked_at,
            "confidence": confidence,
            "status": status,
            "rights_confirmed": rights_confirmed,
            "match_confirmed": match_confirmed,
            "broadcast_free": broadcast_free,
            "web_stream_free": web_stream_free,
            "availability_evidence": availability_evidence,
            "reason": (
                "exact fixture found in match-specific schedule"
                if match_confirmed
                else "competition rights found; no match-specific confirmation"
            ),
            "free_or_pay": access,
            "language": str(source.get("language") or ""),
            "platforms": str(source.get("platforms") or "streaming"),
            "requires_registration": registration_required,
            "registration": (
                "required" if registration_required else "not_required"
            ),
            "watch_url": watch_url,
            "watch_url_type": (
                str(source.get("watch_url_type") or "unknown") if watch_url else None
            ),
            "broadcaster_home_url": broadcaster_home_url,
            "url": str(
                watch_url
                or broadcaster_home_url
                or source.get("public_url")
                or source_schedule
                or source["url"]
            ),
            "priority": int(source.get("priority") or 0),
            "market_tier": int(source.get("market_tier") or 3),
            "italian_primary": bool(source.get("italian_primary")),
            "discovered_dynamically": bool(source.get("discovered_dynamically")),
        }
        candidate["availability_label"] = _broadcast_availability_text(candidate)
        if best.get("programme_start"):
            start = datetime.fromisoformat(str(best["programme_start"]))
            candidate["broadcast_start"] = start.astimezone(ROME).isoformat()
            candidate["broadcast_start_rome"] = start.astimezone(ROME).strftime("%H:%M")
        candidates.append(candidate)

    def without_verification_time(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: without_verification_time(item)
                for key, item in value.items()
                if key != "verified_at"
            }
        if isinstance(value, list):
            return [without_verification_time(item) for item in value]
        return value

    if previous_target:
        previous_candidates = previous_target.get("broadcast_candidates") or []
        stable_candidates: list[dict[str, Any]] = []
        for candidate in candidates:
            old_candidate = next(
                (
                    item
                    for item in previous_candidates
                    if item.get("country_code") == candidate.get("country_code")
                    and item.get("broadcaster") == candidate.get("broadcaster")
                    and without_verification_time(item)
                    == without_verification_time(candidate)
                ),
                None,
            )
            stable_candidates.append(deepcopy(old_candidate or candidate))
        candidates = stable_candidates

        by_key = {
            (
                str(item.get("country_code") or ""),
                _normalize(str(item.get("broadcaster") or "")),
            ): item
            for item in candidates
        }
        for old_candidate in previous_candidates:
            key = (
                str(old_candidate.get("country_code") or ""),
                _normalize(str(old_candidate.get("broadcaster") or "")),
            )
            if key not in failed_broadcasters:
                continue
            current = by_key.get(key)
            if old_candidate.get("match_confirmed") and not (
                current and current.get("match_confirmed")
            ):
                if current in candidates:
                    candidates.remove(current)
                candidates.append(deepcopy(old_candidate))

    _, target_fixture_cache_key = _broadcast_cache_keys(target, "")

    def same_fixture_cache(item: dict[str, Any]) -> bool:
        cached = str(item.get("fixture_cache_key") or "")
        return not cached or cached == target_fixture_cache_key

    if not candidates and previous_target and errors:
        candidates = [
            deepcopy(item)
            for item in previous_target.get("broadcast_candidates") or []
            if same_fixture_cache(item)
        ]
    target["broadcast_candidates"] = candidates

    access_order = {"free": 0, "included": 1, "paid": 2}
    eligible = [
        candidate
        for candidate in candidates
        if candidate.get("status") in {"CONFIRMED_FREE", "CONFIRMED_PAY"}
        and int(candidate.get("confidence") or 0) >= BROADCAST_CONFIDENCE_THRESHOLD
    ]
    italian_candidates = sorted(
        (item for item in eligible if item["country_code"] == "IT"),
        key=lambda item: (
            0 if item.get("italian_primary") else 1,
            -int(item["confidence"]),
            -int(item["priority"]),
            access_order.get(str(item["free_or_pay"]), 9),
        ),
    )
    foreign_free_candidates = sorted(
        (
            item for item in eligible
            if item["country_code"] != "IT" and item["free_or_pay"] == "free"
        ),
        key=lambda item: (-int(item["confidence"]), -int(item["priority"])),
    )[:3]

    def candidate_option(candidate: dict[str, Any]) -> dict[str, Any]:
        option = {
            "country": candidate["country"],
            "country_code": candidate["country_code"],
            "broadcaster": candidate["broadcaster"],
            "access": candidate["free_or_pay"],
            "platforms": candidate["platforms"],
            "language": candidate["language"],
            "registration_required": candidate["requires_registration"],
            "url": candidate["url"],
            "source_url": candidate["source_url"],
            "source_type": candidate["source_type"],
            "source_schedule": candidate.get("source_schedule"),
            "source_rights": candidate.get("source_rights"),
            "confidence": candidate["confidence"],
            "candidate_status": candidate["status"],
            "rights_confirmed": candidate["rights_confirmed"],
            "match_confirmed": candidate["match_confirmed"],
            "broadcast_free": candidate["broadcast_free"],
            "web_stream_free": candidate["web_stream_free"],
            "availability_label": candidate["availability_label"],
            "availability_evidence": candidate["availability_evidence"],
            "watch_url": candidate.get("watch_url"),
            "watch_url_type": candidate.get("watch_url_type"),
            "broadcaster_home_url": candidate.get("broadcaster_home_url"),
            "status": "confirmed",
            "broadcast_type": "diretta",
            "verified_at": candidate["verified_at"],
            "priority": candidate["priority"],
            "season": candidate.get("season"),
            "rights_cycle": candidate.get("rights_cycle"),
            "rights_cache_key": candidate.get("rights_cache_key"),
            "fixture_cache_key": candidate.get("fixture_cache_key"),
        }
        for key in ("broadcast_start", "broadcast_start_rome"):
            if candidate.get(key):
                option[key] = candidate[key]
        return option

    selected_options = [
        candidate_option(item)
        for item in italian_candidates + foreign_free_candidates
    ]
    if not selected_options and previous_target and errors:
        selected_options = [
            deepcopy(item)
            for item in previous_target.get("broadcast_options") or []
            if same_fixture_cache(item)
        ]
    target["broadcast_options"] = selected_options
    target["primary_italian_broadcast"] = (
        candidate_option(italian_candidates[0]) if italian_candidates else None
    )
    target["free_italian_broadcasts"] = [
        candidate_option(item)
        for item in italian_candidates if item.get("free_or_pay") == "free"
    ]
    target["foreign_free_broadcasts"] = [
        candidate_option(item) for item in foreign_free_candidates
    ]
    target["foreign_possible_broadcasts"] = [
        deepcopy(item)
        for item in candidates
        if item.get("country_code") != "IT"
        and item.get("status") == "POSSIBLE_FREE"
    ]
    target["broadcast_italy_tbc"] = not any(
        option.get("country_code") == "IT" for option in selected_options
    )
    target["broadcast_international_tbc"] = not bool(foreign_free_candidates)
    return result, errors


def _valid_first_team_fixture(home: str, away: str, *labels: str) -> bool:
    combined = " ".join((home, away, *labels)).lower()
    return (_is_milan(home) or _is_milan(away)) and not any(
        marker in combined for marker in EXCLUDED_SQUADS
    )


def _parse_flight_chunks(html: str) -> Iterable[str]:
    for script in re.findall(r"<script[^>]*>(.*?)</script>", html, re.DOTALL):
        marker = "self.__next_f.push("
        position = script.find(marker)
        if position < 0:
            continue
        raw = script[position + len(marker) :].strip()
        if raw.endswith(")"):
            raw = raw[:-1]
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        if len(payload) > 1 and isinstance(payload[1], str):
            yield payload[1]


def parse_official_html(html: str, source_url: str) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    decoder = json.JSONDecoder()
    key = '"initialMatches":'
    for chunk in _parse_flight_chunks(html):
        cursor = 0
        while True:
            position = chunk.find(key, cursor)
            if position < 0:
                break
            start = chunk.find("[", position + len(key))
            if start < 0:
                break
            try:
                parsed, consumed = decoder.raw_decode(chunk[start:])
            except json.JSONDecodeError:
                cursor = position + len(key)
                continue
            if isinstance(parsed, list):
                matches.extend(item for item in parsed if isinstance(item, dict))
            cursor = start + consumed

    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for match in matches:
        home = str((match.get("homeTeam") or {}).get("name") or "").strip()
        away = str((match.get("awayTeam") or {}).get("name") or "").strip()
        if not home or not away or not _valid_first_team_fixture(
            home,
            away,
            str(match.get("teamCategory") or ""),
            str(match.get("category") or ""),
            str((match.get("competition") or {}).get("name") or ""),
        ):
            continue
        source_id = str(match.get("providerId") or match.get("id") or "")
        if source_id and source_id in seen_ids:
            continue
        seen_ids.add(source_id)
        raw_start = str(match.get("datetime") or "")
        if not raw_start:
            continue
        is_tbc = bool(str(match.get("datetimeTBC") or "").strip())
        parsed_start = datetime.fromisoformat(raw_start.replace("Z", "+00:00"))
        competition = str((match.get("competition") or {}).get("name") or "Partita")
        events.append(
            {
                "source_id": source_id,
                "source": "AC Milan",
                "source_url": source_url,
                "home_team": home,
                "away_team": away,
                "competition": competition,
                "round": str(match.get("matchDay") or (match.get("stage") or {}).get("name") or ""),
                "venue": str(match.get("stadiumName") or ""),
                "location": str(match.get("stadiumCity") or match.get("city") or ""),
                "neutral": bool(match.get("neutralVenue") or match.get("isNeutralVenue")),
                "start": parsed_start.astimezone(ROME).date().isoformat() if is_tbc else parsed_start.isoformat(),
                "all_day": is_tbc,
                "status": str(match.get("status") or "scheduled"),
                "time_source": "" if is_tbc else "AC Milan",
                "time_source_url": "" if is_tbc else source_url,
            }
        )
    return events


def parse_espn_json(payload: dict[str, Any], default_competition: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for item in payload.get("events", []):
        competition_entry = ((item.get("competitions") or [{}])[0])
        competitors = competition_entry.get("competitors") or []
        home_entry = next((entry for entry in competitors if entry.get("homeAway") == "home"), None)
        away_entry = next((entry for entry in competitors if entry.get("homeAway") == "away"), None)
        if not home_entry or not away_entry:
            continue
        home = str((home_entry.get("team") or {}).get("displayName") or "").strip()
        away = str((away_entry.get("team") or {}).get("displayName") or "").strip()
        raw_start = str(item.get("date") or "")
        if not raw_start:
            continue
        parsed_start = datetime.fromisoformat(raw_start.replace("Z", "+00:00"))
        status_type = (item.get("status") or {}).get("type") or {}
        time_valid = status_type.get("detail") not in {"TBD", "TBA"}
        venue = (competition_entry.get("venue") or {}).get("fullName") or ""
        league = (item.get("league") or {}).get("name") or default_competition
        if not _valid_first_team_fixture(home, away, str(league)):
            continue
        address = (competition_entry.get("venue") or {}).get("address") or {}
        event_url = str(
            (item.get("links") or [{}])[0].get("href")
            or "https://www.espn.com/soccer/team/fixtures/_/id/103/ac-milan"
        )
        events.append(
            {
                "source_id": str(item.get("id") or ""),
                "source": "ESPN",
                "source_url": event_url,
                "home_team": home,
                "away_team": away,
                "competition": str(league),
                "round": str(competition_entry.get("round") or ""),
                "venue": str(venue),
                "location": str(address.get("city") or ""),
                "neutral": bool(competition_entry.get("neutralSite")),
                "start": parsed_start.isoformat() if time_valid else parsed_start.astimezone(ROME).date().isoformat(),
                "all_day": not time_valid,
                "status": str(status_type.get("name") or "scheduled"),
                "time_source": "ESPN" if time_valid else "",
                "time_source_url": event_url if time_valid else "",
            }
        )
    return events


def parse_espn_standings_json(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Extract Milan and its nearest Serie A neighbours from ESPN standings."""
    entries: list[dict[str, Any]] = []
    for child in payload.get("children") or []:
        entries.extend(((child.get("standings") or {}).get("entries") or []))
    entries.extend(((payload.get("standings") or {}).get("entries") or []))

    rows: list[dict[str, Any]] = []
    milan_row: dict[str, Any] | None = None
    seen_teams: set[str] = set()
    for entry in entries:
        team = entry.get("team") or {}
        team_names = {
            _normalize(str(team.get(key) or ""))
            for key in ("displayName", "shortDisplayName", "name", "abbreviation")
        }
        is_milan = str(team.get("id") or "") == "103" or bool(
            {"ac-milan", "milan"} & team_names
        )

        stats: dict[str, Any] = {}
        for stat in entry.get("stats") or []:
            value = stat.get("value")
            if value is None:
                value = stat.get("displayValue")
            for key in (stat.get("name"), stat.get("abbreviation"), stat.get("shortDisplayName")):
                if key:
                    stats[_normalize(str(key))] = value

        def number(*names: str) -> int | None:
            for name in names:
                value = stats.get(_normalize(name))
                if value not in (None, ""):
                    try:
                        return int(float(str(value).replace(",", ".")))
                    except ValueError:
                        continue
            return None

        position = number("rank", "position", "rk")
        points = number("points", "pts")
        played = number("gamesPlayed", "games played", "gp")
        if position is None or points is None or played is None:
            continue
        team_name = str(
            team.get("shortDisplayName")
            or team.get("displayName")
            or team.get("name")
            or ""
        ).strip()
        team_key = str(team.get("id") or _normalize(team_name))
        if not team_name or team_key in seen_teams:
            continue
        seen_teams.add(team_key)
        row = {
            "team": "Milan" if is_milan else team_name,
            "position": position,
            "points": points,
            "played": played,
            "wins": number("wins", "w"),
            "draws": number("ties", "draws", "d"),
            "losses": number("losses", "l"),
            "goal_difference": number("pointDifferential", "goalDifference", "goal difference", "gd"),
        }
        rows.append(row)
        if is_milan:
            milan_row = row

    if not milan_row:
        return None
    rows.sort(key=lambda row: int(row["position"]))
    milan_index = rows.index(milan_row)
    window_start = max(0, min(milan_index - 2, len(rows) - 5))
    result = deepcopy(milan_row)
    result["context"] = [
        {
            "team": row["team"],
            "position": row["position"],
            "points": row["points"],
            "played": row["played"],
        }
        for row in rows[window_start : window_start + 5]
    ]
    result.pop("team", None)
    result["provisional"] = len({int(row["played"]) for row in rows}) > 1
    result["source"] = "ESPN"
    return result


def parse_lega_standings_json(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Extract Milan and its neighbours from the official Lega Serie A SDP feed."""
    tables = payload.get("standings") or []
    teams = (tables[0].get("teams") or []) if tables else []
    rows: list[dict[str, Any]] = []
    milan_row: dict[str, Any] | None = None
    for team in teams:
        stats = {
            str(item.get("statsId") or ""): item.get("statsValue")
            for item in team.get("stats") or []
        }

        def number(name: str) -> int | None:
            value = stats.get(name)
            try:
                return int(value) if value is not None else None
            except (TypeError, ValueError):
                return None

        position = number("rank")
        points = number("points")
        played = number("matches-played")
        name = str(
            team.get("shortName")
            or team.get("mediaName")
            or team.get("officialName")
            or ""
        ).strip()
        if not name or position is None or points is None or played is None:
            continue
        is_milan = _is_milan(name) or _normalize(str(team.get("officialName") or "")) == "ac-milan"
        row = {
            "team": "Milan" if is_milan else name,
            "position": position,
            "points": points,
            "played": played,
            "wins": number("win"),
            "draws": number("draw"),
            "losses": number("lose"),
            "goal_difference": number("goal-difference"),
        }
        rows.append(row)
        if is_milan:
            milan_row = row
    if not milan_row:
        return None
    rows.sort(key=lambda row: int(row["position"]))
    milan_index = rows.index(milan_row)
    window_start = max(0, min(milan_index - 2, len(rows) - 5))
    result = deepcopy(milan_row)
    result["context"] = [
        {
            "team": row["team"],
            "position": row["position"],
            "points": row["points"],
            "played": row["played"],
        }
        for row in rows[window_start : window_start + 5]
    ]
    result.pop("team", None)
    result["provisional"] = len({int(row["played"]) for row in rows}) > 1
    result["source"] = "Lega Serie A"
    result["source_url"] = LEGA_STANDINGS_PAGE_URL
    return result


def parse_espn_pending_recoveries_json(payload: dict[str, Any]) -> list[str]:
    """Return postponed or suspended Serie A fixtures still awaiting completion."""
    recoveries: list[str] = []
    for event in payload.get("events") or []:
        status = (event.get("status") or {}).get("type") or {}
        normalized_status = _normalize(
            " ".join(
                str(status.get(key) or "")
                for key in ("name", "description", "detail", "shortDetail")
            )
        )
        if not any(
            marker in normalized_status
            for marker in ("postponed", "suspended", "abandoned", "rinviat", "sospes")
        ):
            continue
        competitions = event.get("competitions") or []
        competitors = (competitions[0].get("competitors") or []) if competitions else []
        names: dict[str, str] = {}
        for competitor in competitors:
            team = competitor.get("team") or {}
            name = str(
                team.get("shortDisplayName")
                or team.get("displayName")
                or team.get("name")
                or ""
            ).strip()
            if name:
                names[str(competitor.get("homeAway") or "")] = (
                    "Milan" if _is_milan(name) else name
                )
        home, away = names.get("home"), names.get("away")
        if home and away:
            title = f"{home}–{away}"
            if title not in recoveries:
                recoveries.append(title)
    return recoveries


def parse_uefa_draw_html(
    html: str, competition: str, source_url: str
) -> list[dict[str, Any]]:
    """Parse the current official UEFA draw from structured page metadata."""
    decoded_html = html_module.unescape(html)
    target_dates = re.findall(r'targetDate"\s*:\s*"([^"}]+)', decoded_html)
    structured_events: list[dict[str, Any]] = []
    for raw in re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.IGNORECASE | re.DOTALL,
    ):
        try:
            value = json.loads(html_module.unescape(raw))
        except (json.JSONDecodeError, TypeError):
            continue
        values = value if isinstance(value, list) else [value]
        structured_events.extend(
            item
            for item in values
            if isinstance(item, dict) and str(item.get("@type") or "") == "SportsEvent"
        )

    results: list[dict[str, Any]] = []
    for index, item in enumerate(structured_events):
        name = str(item.get("name") or item.get("description") or "").strip()
        if "draw" not in name.lower():
            continue
        raw_start = target_dates[index] if index < len(target_dates) else str(item.get("startDate") or "")
        if not raw_start:
            continue
        try:
            start = datetime.fromisoformat(raw_start.replace("Z", "+00:00")).astimezone(ROME)
        except ValueError:
            continue
        page_title = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        season_match = re.search(
            r"(20\d{2})[/\\-](\d{2,4})", html_module.unescape(page_title.group(1) if page_title else "")
        )
        season = (
            f"{season_match.group(1)}/{season_match.group(2)[-2:]}"
            if season_match
            else f"{season_start(start.date())}/{str(season_start(start.date()) + 1)[-2:]}"
        )
        phase = re.sub(r"^UEFA\s+.+?\s+-\s+", "", name, flags=re.IGNORECASE)
        phase = re.sub(r"\s+draw$", "", phase, flags=re.IGNORECASE).strip()
        phase_it = {
            "league phase": "fase campionato",
            "knockout phase play-off": "play-off fase a eliminazione diretta",
            "round of 16": "ottavi di finale",
        }.get(phase.lower(), phase)
        location = item.get("location") or []
        places = location if isinstance(location, list) else [location]
        place = next(
            (
                value
                for value in places
                if isinstance(value, dict) and str(value.get("@type") or "") == "Place"
            ),
            {},
        )
        source_id = str(item.get("@id") or "").rsplit("#", 1)[-1]
        results.append(
            {
                "source_id": source_id or f"uefa-draw-{_normalize(competition)}-{season}-{_normalize(phase)}",
                "source": "UEFA",
                "source_url": source_url,
                "event_kind": "draw",
                "title": f"Sorteggio {phase_it} {competition} {season}",
                "competition": competition,
                "start": start.isoformat(),
                "all_day": False,
                "venue": str(place.get("name") or ""),
                "location": str(place.get("address") or place.get("name") or ""),
                "status": "scheduled",
                "reminder_minutes": 30,
                "notes": "Data e orario recuperati automaticamente dalla pagina ufficiale UEFA.",
            }
        )
    return results


def find_lega_calendar_articles(html: str, source_url: str = LEGA_NEWS_URL) -> list[str]:
    """Find recent official Lega articles that may announce a calendar event."""
    links: list[str] = []
    for href in re.findall(r'href=["\']([^"\']+)["\']', html, re.IGNORECASE):
        url = urljoin(source_url, html_module.unescape(href))
        slug = _normalize(url.rsplit("/", 1)[-1])
        if "/serie-a/news/" not in url or not any(
            word in slug for word in ("sorteggio", "calendario", "tabellone")
        ):
            continue
        if url not in links:
            links.append(url)
    return links


def parse_lega_calendar_article(html: str, source_url: str) -> list[dict[str, Any]]:
    """Parse only explicit dates from an official Lega calendar/draw article."""
    headline = ""
    published_year: int | None = None
    for raw in re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.IGNORECASE | re.DOTALL,
    ):
        try:
            value = json.loads(html_module.unescape(raw))
        except (json.JSONDecodeError, TypeError):
            continue
        values = value if isinstance(value, list) else [value]
        article = next(
            (
                item
                for item in values
                if isinstance(item, dict) and str(item.get("@type") or "") == "NewsArticle"
            ),
            None,
        )
        if not article:
            continue
        headline = str(article.get("headline") or "")
        published = str(article.get("datePublished") or "")
        if published[:4].isdigit():
            published_year = int(published[:4])
        break
    normalized_headline = _normalize(headline)
    if not headline or not any(
        word in normalized_headline for word in ("sorteggio", "calendario", "tabellone")
    ):
        return []
    if "coppa-italia" in normalized_headline:
        competition = "Coppa Italia"
    elif "supercoppa" in normalized_headline:
        competition = "Supercoppa Italiana"
    elif "serie-a" in normalized_headline:
        competition = "Serie A"
    else:
        return []

    text = html_module.unescape(re.sub(r"<[^>]+>", " ", html))
    text = re.sub(r"\s+", " ", text)
    months = {
        "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4,
        "maggio": 5, "giugno": 6, "luglio": 7, "agosto": 8,
        "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
    }
    match = re.search(
        rf"(?P<day>\d{{1,2}})\s+(?P<month>{'|'.join(months)})"
        r"(?:\s+(?P<year>20\d{2}))?"
        r"(?:.{0,45}?(?:alle\s+ore|ore)\s*(?P<hour>\d{1,2})[.:](?P<minute>\d{2}))?",
        text,
        re.IGNORECASE,
    )
    if not match:
        return []
    year = int(match.group("year") or published_year or 0)
    if not year:
        return []
    month = months[match.group("month").lower()]
    if match.group("hour") is not None:
        start = datetime(
            year, month, int(match.group("day")),
            int(match.group("hour")), int(match.group("minute")), tzinfo=ROME,
        )
        start_value = start.isoformat()
        all_day = False
    else:
        start_value = date(year, month, int(match.group("day"))).isoformat()
        all_day = True
    season_match = re.search(r"(20\d{2})[/\\-](\d{2,4})", headline)
    season = (
        f"{season_match.group(1)}/{season_match.group(2)[-2:]}" if season_match else str(year)
    )
    if "sorteggio" in normalized_headline:
        kind = "draw"
        title = f"Sorteggio {competition} {season}"
    else:
        kind = "calendar_publication"
        title = (
            f"Presentazione calendario {competition} {season}"
            if competition == "Serie A"
            else f"Pubblicazione tabellone {competition} {season}"
        )
    return [{
        "source_id": f"lega-{_normalize(source_url.rsplit('/', 1)[-1])}",
        "source": "Lega Serie A",
        "source_url": source_url,
        "event_kind": kind,
        "title": title,
        "competition": competition,
        "start": start_value,
        "all_day": all_day,
        "venue": "",
        "location": "",
        "status": "scheduled",
        "reminder_minutes": 30,
        "notes": "Data e orario recuperati automaticamente da un annuncio ufficiale Lega Serie A.",
    }]


def parse_thesportsdb_json(payload: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for item in payload.get("events") or []:
        home = str(item.get("strHomeTeam") or "").strip()
        away = str(item.get("strAwayTeam") or "").strip()
        if not home or not away or not _valid_first_team_fixture(
            home, away, str(item.get("strLeague") or ""), str(item.get("strSeason") or "")
        ):
            continue

        raw_timestamp = str(item.get("strTimestamp") or "").strip()
        if raw_timestamp:
            parsed_start = datetime.fromisoformat(raw_timestamp.replace("Z", "+00:00"))
            if parsed_start.tzinfo is None:
                parsed_start = parsed_start.replace(tzinfo=timezone.utc)
            start = parsed_start.isoformat()
            all_day = False
        else:
            raw_date = str(item.get("dateEvent") or "").strip()
            if not raw_date:
                continue
            start = raw_date
            all_day = True

        event_id = str(item.get("idEvent") or "")
        events.append(
            {
                "source_id": event_id,
                "source": "TheSportsDB",
                "source_url": f"https://www.thesportsdb.com/event/{event_id}" if event_id else "https://www.thesportsdb.com/",
                "home_team": home,
                "away_team": away,
                "competition": str(item.get("strLeague") or "Partita"),
                "round": str(item.get("intRound") or ""),
                "venue": str(item.get("strVenue") or ""),
                "location": ", ".join(
                    value
                    for value in (str(item.get("strCity") or ""), str(item.get("strCountry") or ""))
                    if value
                ),
                "neutral": False,
                "start": start,
                "all_day": all_day,
                "status": str(item.get("strStatus") or "scheduled"),
                "time_source": "TheSportsDB" if not all_day else "",
                "time_source_url": (
                    f"https://www.thesportsdb.com/event/{event_id}" if not all_day and event_id else ""
                ),
            }
        )
    return events


def _json_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _json_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _json_strings(child)


def parse_schedule_html(
    html: str,
    source: str,
    source_url: str,
    year: int,
    priority: int | None = None,
    broadcaster: str = "",
) -> list[dict[str, Any]]:
    """Read explicit Milan kick-off times from structured broadcaster/editorial pages."""
    fragments: list[str] = []
    for raw in re.findall(
        r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        html,
        re.IGNORECASE | re.DOTALL,
    ):
        try:
            fragments.extend(_json_strings(json.loads(html_module.unescape(raw))))
        except (json.JSONDecodeError, TypeError):
            continue

    # Some publishers embed the same structured copy in application state
    # rather than JSON-LD. Tags are removed only as a fallback; match parsing
    # still requires a full date, explicit time and both teams.
    fragments.append(html_module.unescape(re.sub(r"<[^>]+>", " ", html)))
    text = " ".join(re.sub(r"\s+", " ", item) for item in fragments)
    months = {
        "gennaio": 1,
        "febbraio": 2,
        "marzo": 3,
        "aprile": 4,
        "maggio": 5,
        "giugno": 6,
        "luglio": 7,
        "agosto": 8,
        "settembre": 9,
        "ottobre": 10,
        "novembre": 11,
        "dicembre": 12,
    }
    weekday = r"(?:lun(?:ed[iì])?|mar(?:ted[iì])?|mer(?:coled[iì])?|gio(?:ved[iì])?|ven(?:erd[iì])?|sab(?:ato)?|dom(?:enica)?)"
    date_then_match = re.compile(
        rf"(?:{weekday}\s+)?(?P<day>\d{{1,2}})\s+(?P<month>{'|'.join(months)})"
        r"\s*[,\-]?\s*(?:ore\s*)?(?P<hour>\d{1,2})[:.](?P<minute>\d{2})"
        r"\s*[-–:]\s*(?P<home>[A-Za-zÀ-ÿ .']+?)\s+(?:vs|[-–])\s+(?P<away>[A-Za-zÀ-ÿ .']+?)(?=[.;]|\s{2,}|$)",
        re.IGNORECASE,
    )
    match_then_date = re.compile(
        rf"(?P<home>[A-Za-zÀ-ÿ .']+?)\s+(?:vs|[-–])\s+(?P<away>[A-Za-zÀ-ÿ .']+?)"
        rf"\s*[:,\-]\s*(?:{weekday}\s+)?(?P<day>\d{{1,2}})\s+(?P<month>{'|'.join(months)})"
        r"\s*[,\-]?\s*(?:ore\s*)?(?P<hour>\d{1,2})[:.](?P<minute>\d{2})",
        re.IGNORECASE,
    )

    events: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for pattern in (date_then_match, match_then_date):
        for match in pattern.finditer(text):
            home = match.group("home").strip(" .,-–")
            away = match.group("away").strip(" .,-–")
            if not _valid_first_team_fixture(home, away):
                continue
            month = months[match.group("month").lower()]
            start = datetime(
                year,
                month,
                int(match.group("day")),
                int(match.group("hour")),
                int(match.group("minute")),
                tzinfo=ROME,
            )
            key = (_team_match_key(home), _team_match_key(away), start.isoformat())
            if key in seen:
                continue
            seen.add(key)
            event = {
                "source_id": f"{_normalize(source)}-{start.date()}-{_team_match_key(home)}-{_team_match_key(away)}",
                "source": source,
                "source_url": source_url,
                "home_team": home,
                "away_team": away,
                "competition": "Partita",
                "round": "",
                "venue": "",
                "start": start.isoformat(),
                "all_day": False,
                "status": "scheduled",
                "_time_overlay": True,
                "_time_priority": TIME_SOURCE_PRIORITY.get(source, 0) if priority is None else priority,
            }
            inferred_broadcaster = broadcaster or {
                "NOW": "Sky Sport e NOW",
                "Sky Sport": "Sky Sport e NOW",
                "DAZN": "DAZN",
                "Mediaset": "Mediaset e Mediaset Infinity",
                "Prime Video": "Prime Video",
            }.get(source, "")
            if inferred_broadcaster:
                event.update(
                    {"broadcast_it": inferred_broadcaster, "broadcast_source_url": source_url}
                )
            events.append(event)
    return events


def fetch_remote_events(session: requests.Session, today: date) -> FetchResult:
    events: list[dict[str, Any]] = []
    successful: list[str] = []
    errors: list[str] = []
    start_year = season_start(today)
    serie_a_standing: dict[str, Any] | None = None
    calendar_events: list[dict[str, Any]] = []

    official_url = OFFICIAL_URL.format(season=start_year)
    try:
        response = session.get(official_url, timeout=30)
        response.raise_for_status()
        official_events = parse_official_html(response.text, official_url)
        if not official_events:
            raise ValueError("nessun evento valido nella risposta")
        events.extend(official_events)
        successful.append("AC Milan")
    except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"AC Milan: {exc}")
        LOGGER.warning("Fonte ufficiale non disponibile: %s", exc)

    # ESPN labels a season by its ending year. Query both the active season and
    # the preceding label because summer friendlies may be attached to either.
    espn_ok = False
    for competition, default_name in ESPN_COMPETITIONS.items():
        for season in (start_year, start_year + 1):
            url = ESPN_URL.format(competition=competition, season=season)
            try:
                response = session.get(url, timeout=20)
                response.raise_for_status()
                payload = response.json()
                parsed = parse_espn_json(payload, default_name)
                events.extend(parsed)
                espn_ok = espn_ok or bool(parsed)
            except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"ESPN {competition}/{season}: {exc}")
    if espn_ok:
        successful.append("ESPN")

    standings_url = ESPN_STANDINGS_URL.format(season=start_year)
    try:
        response = session.get(standings_url, timeout=20)
        response.raise_for_status()
        serie_a_standing = parse_espn_standings_json(response.json())
        if not serie_a_standing:
            raise ValueError("classifica Milan non presente nella risposta")
        serie_a_standing["source_url"] = standings_url
        successful.append("ESPN classifica")
    except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"ESPN classifica: {exc}")
        LOGGER.info("Classifica ESPN non disponibile: %s", exc)

    # The public SDP feed powers the official Lega Serie A standings page.
    # Prefer it when available; ESPN remains the fast fallback.
    try:
        seasons_url = (
            f"{LEGA_SDP_BASE_URL}/competitions/"
            f"{quote(LEGA_SERIE_A_COMPETITION_ID, safe='')}/seasons?locale=it-IT"
        )
        response = session.get(seasons_url, timeout=20)
        response.raise_for_status()
        season_name = f"{start_year}/{start_year + 1}"
        season = next(
            (
                item
                for item in response.json().get("seasons") or []
                if str(item.get("seasonName") or "") == season_name
            ),
            None,
        )
        if not season or not season.get("seasonId"):
            raise ValueError(f"stagione ufficiale {season_name} non trovata")
        official_standings_url = (
            f"{LEGA_SDP_BASE_URL}/seasons/"
            f"{quote(str(season['seasonId']), safe='')}/standings/overall?locale=it-IT"
        )
        response = session.get(official_standings_url, timeout=20)
        response.raise_for_status()
        official_standing = parse_lega_standings_json(response.json())
        if not official_standing:
            raise ValueError("classifica Milan non presente nella risposta ufficiale")
        serie_a_standing = official_standing
        successful.append("Lega Serie A classifica")
    except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"Lega Serie A classifica: {exc}")
        LOGGER.info("Classifica ufficiale Lega Serie A non disponibile: %s", exc)

    if serie_a_standing and serie_a_standing.get("provisional") is True:
        scoreboard_url = ESPN_SERIE_A_SCOREBOARD_URL.format(
            start_date=f"{start_year}0801", end_date=f"{start_year + 1}0630"
        )
        try:
            response = session.get(scoreboard_url, timeout=20)
            response.raise_for_status()
            serie_a_standing["pending_recoveries"] = parse_espn_pending_recoveries_json(
                response.json()
            )
            successful.append("ESPN recuperi Serie A")
        except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"ESPN recuperi Serie A: {exc}")
            LOGGER.info("Recuperi Serie A ESPN non disponibili: %s", exc)

    try:
        response = session.get(THESPORTSDB_URL, timeout=20)
        response.raise_for_status()
        parsed = parse_thesportsdb_json(response.json())
        if not parsed:
            raise ValueError("nessun evento valido nella risposta")
        events.extend(parsed)
        successful.append("TheSportsDB")
    except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"TheSportsDB: {exc}")
        LOGGER.warning("Fonte TheSportsDB non disponibile: %s", exc)

    time_sources = (
        ("AC Milan", official_url, 10, ""),
        ("Gazzetta dello Sport", GAZZETTA_FRIENDLIES_URL, 20, ""),
        ("DAZN", DAZN_SCHEDULE_URL, 60, "DAZN"),
        ("Sky Sport", SKY_SERIE_A_URL, 40, "Sky Sport e NOW"),
        ("Mediaset", MEDIASET_SPORT_URL, 40, "Mediaset e Mediaset Infinity"),
        ("Prime Video", PRIME_SPORT_URL, 40, "Prime Video"),
        ("NOW", NOW_MILAN_URL, 50, "Sky Sport e NOW"),
    )
    for source, url, source_priority, broadcaster in time_sources:
        try:
            response = session.get(url, timeout=20)
            response.raise_for_status()
            schedule_events = parse_schedule_html(
                response.text, source, url, start_year, source_priority, broadcaster
            )
            if not schedule_events:
                raise ValueError("nessun orario esplicito per il Milan")
            events.extend(schedule_events)
            successful.append(source)
        except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"{source}: {exc}")
            LOGGER.info("Fonte orari %s non disponibile: %s", source, exc)

    uefa_draws_ok = False
    for competition, url in UEFA_DRAW_URLS.values():
        try:
            response = session.get(url, timeout=20)
            response.raise_for_status()
            parsed_draws = parse_uefa_draw_html(response.text, competition, url)
            if not parsed_draws:
                raise ValueError("nessun sorteggio strutturato disponibile")
            calendar_events.extend(parsed_draws)
            uefa_draws_ok = True
        except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"UEFA sorteggi {competition}: {exc}")
            LOGGER.info("Fonte sorteggi UEFA %s non disponibile: %s", competition, exc)
    if uefa_draws_ok:
        successful.append("UEFA sorteggi")

    try:
        response = session.get(LEGA_NEWS_URL, timeout=20)
        response.raise_for_status()
        lega_events: list[dict[str, Any]] = []
        for article_url in find_lega_calendar_articles(response.text)[:8]:
            try:
                article = session.get(article_url, timeout=20)
                article.raise_for_status()
                lega_events.extend(parse_lega_calendar_article(article.text, article_url))
            except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"Lega calendario {article_url}: {exc}")
        if lega_events:
            calendar_events.extend(lega_events)
            successful.append("Lega calendario")
    except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
        errors.append(f"Lega calendario: {exc}")
        LOGGER.info("Fonte calendario Lega Serie A non disponibile: %s", exc)

    if (
        serie_a_standing
        and serie_a_standing.get("provisional") is True
        and "pending_recoveries" not in serie_a_standing
    ):
        fallback_recoveries: list[str] = []
        for event in events:
            if (
                _competition_family(str(event.get("competition") or "")) == "serie-a"
                and _is_postponed(event)
            ):
                home = str(event.get("home_team") or "").strip()
                away = str(event.get("away_team") or "").strip()
                if home and away:
                    title = f"{home}–{away}"
                    if title not in fallback_recoveries:
                        fallback_recoveries.append(title)
        serie_a_standing["pending_recoveries"] = fallback_recoveries

    return FetchResult(
        events=events,
        successful_sources=successful,
        errors=errors,
        serie_a_standing=serie_a_standing,
        calendar_events=calendar_events,
    )


def _event_datetime(event: dict[str, Any]) -> datetime:
    raw = str(event["start"])
    if event.get("all_day"):
        return datetime.combine(date.fromisoformat(raw[:10]), time.min, tzinfo=ROME)
    value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=ROME)


def _event_time_priority(event: dict[str, Any]) -> int:
    explicit = event.get("_time_priority")
    if explicit is not None:
        return int(explicit)
    source = str(event.get("time_source") or event.get("source") or "")
    return TIME_SOURCE_PRIORITY.get(source, 0)


def _semantic_base(event: dict[str, Any]) -> str:
    start = _event_datetime(event).astimezone(ROME)
    active_season = start.year if start.month >= 7 else start.year - 1
    if str(event.get("event_kind") or "match") != "match":
        parts = (
            str(active_season),
            str(event.get("event_kind") or "calendar-event"),
            _normalize(str(event.get("source_id") or event.get("id") or event.get("title") or "")),
            _competition_family(str(event.get("competition") or "")),
        )
        return "|".join(parts)
    parts = (
        str(active_season),
        _team_match_key(str(event.get("home_team") or "")),
        _team_match_key(str(event.get("away_team") or "")),
        _competition_family(str(event.get("competition") or "")),
    )
    return "|".join(parts)


def _uid_for(event: dict[str, Any]) -> str:
    explicit = str(event.get("uid") or "").strip()
    if explicit:
        return explicit if "@" in explicit else f"{explicit}@milan-calendar"
    digest = hashlib.sha256(_semantic_base(event).encode()).hexdigest()[:24]
    return f"{digest}@milan-calendar"


def _configured_broadcast_default(event: dict[str, Any]) -> dict[str, Any] | None:
    payload = load_json(BROADCAST_CONFIG_PATH, {"italian_defaults": []})
    family = _competition_family(str(event.get("competition") or ""))
    matching = []
    for item in payload.get("italian_defaults") or []:
        if _normalize(str(item.get("competition_family") or "")) != family:
            continue
        active, _ = _source_temporal_scope(item, event)
        if active:
            matching.append(item)
    return max(matching, key=lambda item: int(item.get("priority") or 0), default=None)


def _add_italian_broadcaster(event: dict[str, Any]) -> None:
    if str(event.get("event_kind") or "match") != "match":
        return
    if event.get("broadcast_it"):
        return
    configured = _configured_broadcast_default(event)
    event["broadcast_it"] = str((configured or {}).get("broadcaster") or "Da definire")
    event.setdefault("broadcast_source_url", str((configured or {}).get("source_url") or ""))


def _merge_broadcaster_overlay(event: dict[str, Any], overlay: dict[str, Any]) -> None:
    configured = _configured_broadcast_default(event)
    if configured and not event.get("broadcast_it"):
        event["broadcast_it"] = str(configured["broadcaster"])
        event["broadcast_source_url"] = str(configured.get("source_url") or "")

    candidate = str(overlay.get("broadcast_it") or "").strip()
    existing = str(event.get("broadcast_it") or "").strip()
    if candidate:
        if not existing:
            event["broadcast_it"] = candidate
        elif candidate.lower() not in existing.lower() and existing.lower() not in candidate.lower():
            event["broadcast_it"] = f"{existing}; {candidate}"

    source_urls = [
        str(value)
        for value in (
            event.get("broadcast_source_url"),
            overlay.get("broadcast_source_url"),
        )
        if value
    ]
    if source_urls:
        event["broadcast_source_urls"] = list(dict.fromkeys(source_urls))
        event["broadcast_source_url"] = event["broadcast_source_urls"][-1]


def _same_source_id(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return bool(
        left.get("source")
        and left.get("source") == right.get("source")
        and left.get("source_id")
        and str(left.get("source_id")) == str(right.get("source_id"))
    )


def _is_postponed(event: dict[str, Any]) -> bool:
    if event.get("postponed") is True:
        return True
    status = _normalize(str(event.get("status") or ""))
    return status in {"pst", "ppd"} or any(
        marker in status for marker in ("postponed", "rinviat", "suspended")
    )


def _same_fixture(
    left: dict[str, Any], right: dict[str, Any], *, unordered: bool = False
) -> bool:
    if any(str(event.get("event_kind") or "match") != "match" for event in (left, right)):
        return False
    left_teams = (
        _team_match_key(str(left.get("home_team") or "")),
        _team_match_key(str(left.get("away_team") or "")),
    )
    right_teams = (
        _team_match_key(str(right.get("home_team") or "")),
        _team_match_key(str(right.get("away_team") or "")),
    )
    if (sorted(left_teams) if unordered else left_teams) != (
        sorted(right_teams) if unordered else right_teams
    ):
        return False
    left_family = _competition_family(str(left.get("competition") or ""))
    right_family = _competition_family(str(right.get("competition") or ""))
    generic = {"partita", "altra-competizione"}
    if left_family != right_family and not ({left_family, right_family} & generic):
        return False
    return abs((_event_datetime(left) - _event_datetime(right)).total_seconds()) <= 60 * 60 * 72


def _same_long_range_fixture(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Recognize a uniquely identifiable postponement even across season boundaries."""
    if any(str(event.get("event_kind") or "match") != "match" for event in (left, right)):
        return False
    left_teams = tuple(
        _team_match_key(str(left.get(key) or "")) for key in ("home_team", "away_team")
    )
    right_teams = tuple(
        _team_match_key(str(right.get(key) or "")) for key in ("home_team", "away_team")
    )
    if left_teams != right_teams:
        return False
    left_family = _competition_family(str(left.get("competition") or ""))
    right_family = _competition_family(str(right.get("competition") or ""))
    if left_family != right_family or left_family in {"partita", "altra-competizione"}:
        return False
    left_round = _normalize(str(left.get("round") or ""))
    right_round = _normalize(str(right.get("round") or ""))
    if left_round and right_round and left_round != right_round:
        return False
    return abs((_event_datetime(left) - _event_datetime(right)).total_seconds()) <= 60 * 60 * 24 * 240


def merge_remote_events(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates = list(events)
    merged: list[dict[str, Any]] = []
    # Official data wins; ESPN still contributes competitions and friendlies
    # missing from the official page.
    priority = {"AC Milan": 0, "ESPN": 1, "TheSportsDB": 2}
    base_events = [event for event in candidates if not event.get("_time_overlay")]
    time_overlays = [event for event in candidates if event.get("_time_overlay")]
    for candidate in sorted(base_events, key=lambda item: priority.get(str(item.get("source")), 9)):
        existing = next(
            (
                event
                for event in merged
                if _same_source_id(event, candidate) or _same_fixture(event, candidate)
            ),
            None,
        )
        if existing is None:
            long_range_matches = [
                event for event in merged if _same_long_range_fixture(event, candidate)
            ]
            existing = long_range_matches[0] if len(long_range_matches) == 1 else None
        if existing is None:
            merged.append(deepcopy(candidate))
            continue
        for key, value in candidate.items():
            if not existing.get(key) and value:
                existing[key] = value

    # Apply time-only sources after fixture discovery. Broadcasters can update
    # the kick-off and TV fields without replacing club metadata such as venue.
    for candidate in sorted(time_overlays, key=lambda item: int(item.get("_time_priority") or 0)):
        existing = next(
            (event for event in merged if _same_fixture(event, candidate, unordered=True)), None
        )
        if existing is None:
            # Palinsesti ed articoli servono ad arricchire incontri già
            # scoperti dalle fonti sportive, non a creare nuove partite.
            continue
        previous_start = str(existing.get("start") or "")
        candidate_start = str(candidate.get("start") or "")
        same_instant = (
            previous_start
            and candidate_start
            and not existing.get("all_day")
            and _event_datetime(existing).astimezone(timezone.utc)
            == _event_datetime(candidate).astimezone(timezone.utc)
        )
        if previous_start and not existing.get("all_day") and not same_instant:
            conflict = {
                "source": str(existing.get("time_source") or existing.get("source") or ""),
                "source_url": str(existing.get("time_source_url") or existing.get("source_url") or ""),
                "start": previous_start,
            }
            conflicts = existing.setdefault("time_conflicts", [])
            if conflict not in conflicts:
                conflicts.append(conflict)
        existing["start"] = candidate_start
        existing["all_day"] = False
        existing["time_source"] = candidate["source"]
        existing["time_source_url"] = candidate["source_url"]
        if candidate.get("broadcast_it"):
            _merge_broadcaster_overlay(existing, candidate)
    return sorted(merged, key=_event_datetime)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return deepcopy(default)
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def load_manual_events(path: Path) -> list[dict[str, Any]]:
    payload = load_json(path, [])
    events = payload.get("events", []) if isinstance(payload, dict) else payload
    if not isinstance(events, list):
        raise ValueError("data/manual_events.json deve contenere una lista o un oggetto con 'events'")
    result: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError(f"Evento manuale #{index + 1} non valido")
        if event.get("enabled") is False:
            continue
        required = {"home_team", "away_team", "competition", "start"}
        missing = sorted(required - event.keys())
        if missing:
            raise ValueError(f"Evento manuale #{index + 1}: campi mancanti: {', '.join(missing)}")
        normalized = deepcopy(event)
        normalized.pop("enabled", None)
        normalized.setdefault("source", "Manuale")
        normalized.setdefault("source_url", "")
        normalized.setdefault("source_id", str(event.get("id") or f"manual-{index + 1}"))
        normalized.setdefault("round", "")
        normalized.setdefault("venue", "")
        normalized.setdefault("location", "")
        normalized.setdefault("neutral", False)
        normalized.setdefault("all_day", len(str(event["start"])) == 10)
        normalized.setdefault("status", "scheduled")
        result.append(normalized)
    return result


def apply_manual_international_tv_options(
    events: list[dict[str, Any]], payload: Any,
) -> list[dict[str, Any]]:
    """Attach fixture notes and explicit user evidence; never discover web access."""
    result = deepcopy(events)
    options = payload.get("international_tv_options", []) if isinstance(payload, dict) else []
    for event in result:
        if not _is_official_international_match(event):
            continue
        selected = []
        fixture_start = _event_datetime(event).astimezone(ROME).isoformat()
        for option in options:
            if (option.get("date") != _event_datetime(event).astimezone(ROME).date().isoformat()
                    or (option.get("fixture_start") and option["fixture_start"] != fixture_start)
                    or _competition_family(str(option.get("competition") or ""))
                    != _competition_family(str(event.get("competition") or ""))
                    or any(_team_match_key(str(option.get(key) or ""))
                           != _team_match_key(str(event.get(key) or ""))
                           for key in ("home_team", "away_team"))
                    or option.get("country_code") in {None, "", "IT", "ZZ"}
                    or not _verified_official_url(option, "watch_url")
                    or not _verified_official_url(
                        {**option, "official_domains": option.get("schedule_domains")
                         or option.get("official_domains")}, "source_schedule")):
                continue
            user_confirmed = option.get("status") == "CONFIRMED_FREE" and any(
                row.get("source_type") == "user_confirmation"
                and row.get("scope") == "fixture"
                and row.get("source_url") == option.get("watch_url")
                and row.get("fixture_start") == _event_datetime(event).astimezone(ROME).isoformat()
                and all(_team_match_key(str(row.get("fixture_" + key) or ""))
                        == _team_match_key(str(event.get(key) or "")) for key in ("home_team", "away_team"))
                and _competition_family(str(row.get("competition") or ""))
                == _competition_family(str(event.get("competition") or ""))
                and row.get("web_match_confirmed") is True
                and row.get("web_stream_free") is True
                and row.get("subscription_required") is False
                and option["country_code"] in (row.get("territories") or [])
                for row in option.get("availability_evidence") or []
            )
            selected.append({
                **deepcopy(option),
                "status": "CONFIRMED_FREE" if user_confirmed else (
                    "POSSIBLE_FREE" if option.get("status") == "POSSIBLE_FREE" else "UNKNOWN"),
                "access": "free" if user_confirmed else "unknown",
                "match_confirmed": True, "web_match_confirmed": user_confirmed,
                "broadcast_free": "unknown", "web_stream_free": True if user_confirmed else "unknown",
            })
        if selected:
            event["foreign_tv_broadcasts"] = selected
            if any(option.get("compact_notes") is True for option in selected):
                event["broadcast_notes_compact"] = True
        elif "foreign_tv_broadcasts" in event:
            # A cached manual confirmation tied to a specific kickoff must
            # not follow the match when it is rescheduled.
            event["foreign_tv_broadcasts"] = [
                option for option in event["foreign_tv_broadcasts"]
                if not option.get("fixture_start") or option["fixture_start"] == fixture_start
            ]
    return result


def load_calendar_events(
    path: Path, participating_competitions: set[str]
) -> list[dict[str, Any]]:
    """Load official non-match dates, filtering competitions Milan does not play."""
    payload = load_json(path, {"events": []})
    events = payload.get("events", []) if isinstance(payload, dict) else payload
    if not isinstance(events, list):
        raise ValueError("data/calendar_events.json deve contenere una lista o un oggetto con 'events'")
    result: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError(f"Evento calendario #{index + 1} non valido")
        if event.get("enabled") is False:
            continue
        required = {"title", "competition", "start", "source_url"}
        missing = sorted(required - event.keys())
        if missing:
            raise ValueError(
                f"Evento calendario #{index + 1}: campi mancanti: {', '.join(missing)}"
            )
        family = _competition_family(str(event["competition"]))
        if (
            event.get("requires_participation", True)
            and not event.get("participation_confirmed", False)
            and family not in participating_competitions
        ):
            continue
        normalized = deepcopy(event)
        normalized.pop("enabled", None)
        normalized.pop("requires_participation", None)
        normalized.pop("participation_confirmed", None)
        normalized.setdefault("event_kind", "draw")
        normalized.setdefault("source", "Calendario ufficiale")
        normalized.setdefault("source_id", str(event.get("id") or f"calendar-{index + 1}"))
        normalized.setdefault("round", "")
        normalized.setdefault("venue", "")
        normalized.setdefault("location", "")
        normalized.setdefault("all_day", len(str(event["start"])) == 10)
        normalized.setdefault("status", "scheduled")
        normalized.setdefault("reminder_minutes", 30)
        result.append(normalized)
    return sorted(result, key=_event_datetime)


def _same_calendar_event(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if str(left.get("event_kind") or "match") == "match" or str(
        right.get("event_kind") or "match"
    ) == "match":
        return False
    return (
        str(left.get("event_kind") or "") == str(right.get("event_kind") or "")
        and _competition_family(str(left.get("competition") or ""))
        == _competition_family(str(right.get("competition") or ""))
        and abs((_event_datetime(left) - _event_datetime(right)).total_seconds())
        <= 36 * 60 * 60
    )


def merge_calendar_events(*sources: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge automatic, configured and previously discovered non-match events."""
    merged: list[dict[str, Any]] = []
    for source in sources:
        for candidate in source:
            family = _competition_family(str(candidate.get("competition") or ""))
            existing = next(
                (
                    event
                    for event in merged
                    if _same_source_id(event, candidate)
                    or _same_calendar_event(event, candidate)
                ),
                None,
            )
            if existing is None:
                merged.append(deepcopy(candidate))
                continue
            for key, value in candidate.items():
                if not existing.get(key) and value:
                    existing[key] = deepcopy(value)
    return sorted(merged, key=_event_datetime)


def _canonical_event(
    event: dict[str, Any],
    previous: list[dict[str, Any]],
    changed_at: str,
    used_uids: set[str] | None = None,
) -> dict[str, Any]:
    result = deepcopy(event)
    result.pop("_time_overlay", None)
    result.pop("_time_priority", None)
    result.pop("lock_time", None)
    result.setdefault("location", "")
    result.setdefault("neutral", False)
    result.setdefault("time_source", "")
    result.setdefault("time_source_url", "")
    is_match = str(result.get("event_kind") or "match") == "match"
    if result.get("all_day"):
        result["start"] = str(result["start"])[:10]
    else:
        # Persist the debug snapshot in the same timezone used by the ICS.
        # This prevents source-specific UTC/local offsets from leaking into
        # data/events.json and makes DST conversion explicit and testable.
        result["start"] = _event_datetime(result).astimezone(ROME).isoformat()
    _add_italian_broadcaster(result)
    result["uid"] = _uid_for(result)
    generated_uid = result["uid"]
    if is_match:
        result["home_away"] = (
            "Campo neutro"
            if result.get("neutral")
            else ("Casa" if _is_milan(str(result["home_team"])) else "Trasferta")
        )
        base_title = f"{result['home_team']} - {result['away_team']}"
    else:
        result["home_away"] = ""
        base_title = str(result["title"])
    old = next((item for item in previous if _same_source_id(item, result)), None)
    if old is None and not is_match:
        old = next(
            (item for item in previous if _same_calendar_event(item, result)), None
        )
    if old is None and is_match:
        long_range_matches = [
            item for item in previous if _same_long_range_fixture(item, result)
        ]
        old = long_range_matches[0] if len(long_range_matches) == 1 else None
    if old is None and is_match:
        old = next(
            (item for item in previous if _same_fixture(item, result, unordered=True)), None
        )
    if old is None:
        old = next((item for item in previous if item.get("uid") == generated_uid), None)
    if old is not None:
        if old.get("uid") and str(old["uid"]) not in (used_uids or set()):
            result["uid"] = str(old["uid"])
        else:
            # Migrate legacy feeds where home and away legs accidentally shared
            # one UID. The ordered semantic UID remains stable on later runs.
            result["uid"] = generated_uid
    if used_uids is not None and result["uid"] in used_uids:
        collision_base = "|".join(
            (
                _semantic_base(result),
                str(result.get("source") or ""),
                str(result.get("source_id") or ""),
                str(result.get("start") or ""),
            )
        )
        result["uid"] = f"{hashlib.sha256(collision_base.encode()).hexdigest()[:24]}@milan-calendar"

    explicitly_cleared = result.get("postponed") is False
    if is_match and not explicitly_cleared and _is_postponed(result):
        result["postponed"] = True
        result.setdefault(
            "postponed_from",
            str((old or {}).get("postponed_from") or (old or {}).get("start") or result["start"]),
        )
        result.setdefault("postponed_to", "")
    elif is_match and not explicitly_cleared and old and old.get("postponed"):
        if str(result.get("start")) != str(old.get("start")):
            result["postponed"] = True
            result["postponed_from"] = str(old.get("postponed_from") or old.get("start") or "")
            result["postponed_to"] = str(result["start"])
            if old.get("postponement_reason") and not result.get("postponement_reason"):
                result["postponement_reason"] = old["postponement_reason"]
        elif old.get("postponed_to"):
            for key in ("postponed", "postponed_from", "postponed_to", "postponement_reason"):
                if old.get(key) and not result.get(key):
                    result[key] = old[key]

    if is_match and result.get("postponed"):
        postponed_to = str(result.get("postponed_to") or "")
        if postponed_to:
            new_date = date.fromisoformat(postponed_to[:10]).strftime("%d/%m/%Y")
            result["title"] = f"RINVIATA AL {new_date} — {base_title}"
        else:
            result["title"] = f"RINVIATA — DATA DA DESTINARSI — {base_title}"
            result["start"] = str(result.get("postponed_from") or result["start"])[:10]
            result["all_day"] = True
    else:
        result.pop("postponed", None)
        result["title"] = base_title
    ignored = {"last_modified", "sequence"}
    comparable = {key: value for key, value in result.items() if key not in ignored}
    old_comparable = {key: value for key, value in (old or {}).items() if key not in ignored}
    changed = old is None or comparable != old_comparable
    result["sequence"] = int((old or {}).get("sequence") or 0) + (1 if old and changed else 0)
    result["last_modified"] = (
        str(old.get("last_modified")) if old and not changed else changed_at
    )
    if used_uids is not None:
        if result["uid"] in used_uids:
            raise ValueError(f"UID duplicato non risolvibile: {result['uid']}")
        used_uids.add(result["uid"])
    return result


def merge_manual_events(remote: list[dict[str, Any]], manual: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = deepcopy(remote)
    for candidate in manual:
        uid = _uid_for(candidate)
        existing_index = next(
            (
                index
                for index, event in enumerate(merged)
                if _uid_for(event) == uid
                or _same_source_id(event, candidate)
                or _same_fixture(event, candidate, unordered=True)
            ),
            None,
        )
        if existing_index is None:
            long_range_matches = [
                index
                for index, event in enumerate(merged)
                if _same_long_range_fixture(event, candidate)
            ]
            existing_index = long_range_matches[0] if len(long_range_matches) == 1 else None
        if existing_index is None:
            merged.append(deepcopy(candidate))
        else:
            existing = merged[existing_index]
            candidate_copy = deepcopy(candidate)
            # A static manual fixture may be needed before broadcasters list
            # it. Once a freshly fetched broadcaster publishes the same match,
            # let an equal/higher-priority live source correct the manual time.
            # `lock_time` remains available for exceptional, explicitly
            # verified manual corrections.
            manual_time_source = str(candidate.get("time_source") or "")
            prefer_live_time = (
                not candidate.get("lock_time")
                and bool(manual_time_source)
                and bool(existing.get("time_source"))
                and _event_time_priority(existing) >= _event_time_priority(candidate)
            )
            preserved: dict[str, Any] = {}
            if prefer_live_time:
                for key in (
                    "start",
                    "all_day",
                    "time_source",
                    "time_source_url",
                    "time_conflicts",
                    "broadcast_it",
                    "broadcast_source_url",
                    "broadcast_source_urls",
                ):
                    if key in existing:
                        preserved[key] = deepcopy(existing[key])
            existing.update(candidate_copy)
            existing.update(preserved)
    return sorted(merged, key=_event_datetime)


def _country_flag(country_code: str) -> str:
    code = country_code.upper()
    if len(code) != 2 or not code.isalpha():
        return "🌍"
    return "".join(chr(127397 + ord(character)) for character in code)


def _broadcast_availability_text(option: dict[str, Any]) -> str:
    """Describe TV and web availability without inferring one from the other."""
    has_structured_availability = (
        "broadcast_free" in option or "web_stream_free" in option
    )
    if not has_structured_availability:
        access = {
            "free": "GRATIS",
            "included": "Incluso nell'abbonamento",
            "paid": "A pagamento",
        }.get(
            str(option.get("access") or option.get("free_or_pay") or ""),
            "Da verificare",
        )
        return " · ".join(
            item for item in (access, str(option.get("platforms") or "")) if item
        )

    broadcast_free = option.get("broadcast_free") is True
    web_stream_free = option.get("web_stream_free")
    labels: list[str] = []
    if broadcast_free:
        labels.append("TV in chiaro")
    if web_stream_free is True:
        labels.append("Streaming web gratuito")
    elif web_stream_free is False:
        labels.append("Streaming web a pagamento o non gratuito")
    elif broadcast_free:
        labels.append("Streaming web da verificare")

    if labels:
        return " · ".join(labels)
    return {
        "included": "Incluso nell'abbonamento",
        "paid": "A pagamento",
    }.get(
        str(option.get("access") or option.get("free_or_pay") or ""),
        "Gratuità da verificare",
    )


def _official_broadcast_link_label(option: dict[str, Any]) -> str:
    return (
        "Streaming ufficiale"
        if option.get("web_stream_free") is True
        else "Sito ufficiale"
    )


def _broadcast_description_lines(data: dict[str, Any]) -> list[str]:
    if data.get("broadcast_notes_compact") and _is_official_international_match(data):
        # Fixture-scoped presentation only: never change candidates or scoring.
        lines = ["Dove vederla:"]
        italian = [o for o in data.get("broadcast_options") or [] if o.get("country_code") == "IT"]
        if italian or data.get("broadcast_it"):
            option = italian[0] if italian else {}
            name = str(data.get("broadcast_it") or option.get("broadcaster") or "")
            url = option.get("watch_url") or data.get("broadcast_source_url") or option.get("url")
            lines.append(" — ".join(str(v) for v in (name, "Italia", url) if v))
        seen = set()
        foreign = list(data.get("foreign_tv_broadcasts") or []) + [
            o for o in (data.get("broadcast_options") or []) + (data.get("foreign_possible_broadcasts") or [])
            if o.get("country_code") != "IT" and o.get("match_confirmed") is True
            and not (data.get("broadcast_show_possible") and o.get("status") == "POSSIBLE_FREE")
        ]
        for option in foreign:
            key = (option.get("country_code"), _normalize(str(option.get("broadcaster") or "")))
            url = str(option.get("watch_url") or "")
            if (key in seen or not url or option.get("access", option.get("free_or_pay")) in {"paid", "included"}
                    or (urlparse(url).hostname or "").lower() in {"youtube.com", "www.youtube.com", "youtu.be"}):
                continue
            seen.add(key)
            vpn = "VPN" if option.get("vpn_required", True) else ""
            availability = (
                option.get("compact_availability_label")
                or "TV confermata · Streaming web da verificare"
                if option.get("show_tv_status") and option.get("web_stream_free") == "unknown"
                else ""
            )
            lines.append(" — ".join(str(v) for v in (option["broadcaster"], option["country"], vpn, url, availability) if v))
        if data.get("broadcast_show_possible"):
            possible_lines = []
            for option in (data.get("foreign_possible_broadcasts") or []) + (data.get("broadcast_candidates") or []):
                key = (option.get("country_code"), _normalize(str(option.get("broadcaster") or "")))
                url = str(option.get("watch_url") or option.get("source_schedule") or "")
                access = option.get("access", option.get("free_or_pay"))
                if (key in seen or key[0] in {None, "", "IT", "ZZ"}
                        or access in {"paid", "included"} or not url.startswith("https://")
                        or not urlparse(url).hostname
                        or (urlparse(url).hostname or "").lower() in {"youtube.com", "www.youtube.com", "youtu.be"}
                        or option.get("status") not in {"POSSIBLE_FREE", "UNKNOWN"}
                        or option.get("match_confirmed") is not True):
                    continue
                seen.add(key)
                vpn = "VPN" if option.get("watch_url") and option.get("vpn_required", True) else ""
                availability = (
                    "TV confermata · Streaming web da verificare"
                    if option.get("web_stream_free") not in (True, False)
                    else "TV confermata · Streaming web non gratuito"
                    if option.get("web_stream_free") is False
                    else "TV confermata · Streaming web gratuito"
                )
                possible_lines.append(" — ".join(str(v) for v in (
                    option["broadcaster"], option["country"], vpn, url, availability) if v))
            if possible_lines:
                lines.extend(["Possibili alternative estere — da confermare:", *possible_lines[:3]])
            if not any(
                option.get("country_code") not in {None, "", "IT", "ZZ"}
                and option.get("match_confirmed") is True
                and option.get("web_stream_free") is True
                and option.get("access", option.get("free_or_pay")) not in {"paid", "included"}
                for option in foreign + (data.get("broadcast_candidates") or [])
                + (data.get("foreign_possible_broadcasts") or [])
            ):
                lines.append("Nessuna alternativa estera gratuita verificata")
        return lines
    options = data.get("broadcast_options") or []
    italian = [option for option in options if option.get("country_code") == "IT"]
    foreign = [
        option
        for option in options
        if option.get("country_code") != "IT" and option.get("access") == "free"
    ][:3]
    possible = [
        option
        for option in (data.get("foreign_possible_broadcasts") or [])
        if option.get("status") == "POSSIBLE_FREE"
    ][:3]
    lines = ["Dove vederla:"]
    if not italian:
        lines.append("🇮🇹 Italia — Da confermare")
    for option in italian:
        lines.append(f"🇮🇹 Italia — {option['broadcaster']}")
        attributes = [
            str(option.get("availability_label") or "")
            or _broadcast_availability_text(option)
        ]
        if option.get("language"):
            attributes.append(str(option["language"]))
        if option.get("registration_required"):
            attributes.append("registrazione richiesta")
        if option.get("broadcast_start_rome"):
            attributes.append(
                f"diretta dalle {option['broadcast_start_rome']} (ora di Roma)"
            )
        lines.append(" · ".join(item for item in attributes if item))
        if option.get("watch_url"):
            lines.append(
                f"{_official_broadcast_link_label(option)}: {option['watch_url']}"
            )
        elif option.get("broadcaster_home_url"):
            lines.append(f"Sito ufficiale: {option['broadcaster_home_url']}")
        elif option.get("url"):
            lines.append(str(option["url"]))
    if foreign:
        lines.append("ALTERNATIVE GRATUITE ALL'ESTERO:")
        for option in foreign:
            lines.append(
                f"{_country_flag(str(option.get('country_code') or ''))} "
                f"{option['country']} — {option['broadcaster']}"
            )
            attributes = [
                str(option.get("availability_label") or "")
                or _broadcast_availability_text(option)
            ]
            if option.get("language"):
                attributes.append(str(option["language"]))
            if option.get("registration_required"):
                attributes.append("registrazione richiesta")
            if option.get("broadcast_start_rome"):
                attributes.append(
                    f"diretta dalle {option['broadcast_start_rome']} (ora di Roma)"
                )
            lines.append(" · ".join(item for item in attributes if item))
            if option.get("watch_url"):
                lines.append(
                    f"{_official_broadcast_link_label(option)}: "
                    f"{option['watch_url']}"
                )
            elif option.get("broadcaster_home_url"):
                lines.append(f"Sito ufficiale: {option['broadcaster_home_url']}")
            elif option.get("url"):
                lines.append(str(option["url"]))
    elif possible:
        for option in possible:
            lines.append(
                f"🌍 Possibile: {option['broadcaster']} — {option['country']}"
            )
    elif data.get("broadcast_international_tbc"):
        lines.append("🌍 In chiaro all'estero — Nessuna emittente gratuita confermata al momento")
    if _is_official_international_match(data):
        for option in data.get("foreign_tv_broadcasts") or []:
            lines.extend([
                f"🌍 TV confermata: {option['broadcaster']} — {option['country']}",
                str(option["availability_label"]),
                f"Sito ufficiale: {option['watch_url']}",
            ])
    return lines


def build_ical(events: list[dict[str, Any]]) -> bytes:
    calendar = Calendar()
    calendar.add("prodid", "-//Milan Calendar//Dizzle0987//IT")
    calendar.add("version", "2.0")
    calendar.add("calscale", "GREGORIAN")
    calendar.add("method", "PUBLISH")
    calendar.add("x-wr-calname", "Milan Calendar")
    calendar.add("x-wr-timezone", "Europe/Rome")
    calendar.add("x-published-ttl", "PT6H")
    calendar.add("refresh-interval", "PT6H", parameters={"VALUE": "DURATION"})

    for data in events:
        component = Event()
        component.add("uid", data["uid"])
        is_match = str(data.get("event_kind") or "match") == "match"
        summary_icon = (
            "⚽"
            if is_match
            else ("🎲" if data.get("event_kind") == "draw" else "🗓️")
        )
        component.add(
            "summary",
            f"⏸ {data['title']}" if data.get("postponed") else f"{summary_icon} {data['title']}",
        )
        start = _event_datetime(data).astimezone(ROME)
        if data.get("all_day"):
            component.add("dtstart", start.date())
            component.add("dtend", start.date() + timedelta(days=1))
        else:
            component.add("dtstart", start)
            component.add("dtend", start + timedelta(hours=2 if is_match else 1))
        modified = datetime.fromisoformat(str(data["last_modified"]).replace("Z", "+00:00"))
        component.add("dtstamp", modified.astimezone(timezone.utc))
        component.add("last-modified", modified.astimezone(timezone.utc))
        component.add("sequence", int(data.get("sequence") or 0))
        if data.get("postponed"):
            component.add("status", "CONFIRMED" if data.get("postponed_to") else "TENTATIVE")
        place = ", ".join(
            dict.fromkeys(
                value for value in (str(data.get("venue") or ""), str(data.get("location") or "")) if value
            )
        )
        if place:
            component.add("location", place)
        if data.get("source_url"):
            component.add("url", str(data["source_url"]))
        details = [f"Competizione: {data['competition']}"]
        if is_match:
            details.append(f"Milan: {data['home_away']}")
        else:
            details.append(
                "Tipo: Sorteggio"
                if data.get("event_kind") == "draw"
                else "Tipo: Pubblicazione calendario/tabellone"
            )
        details.append(
            "Orario: da confermare"
            if data.get("all_day")
            else f"Orario (Roma): {start.strftime('%d/%m/%Y %H:%M')}"
        )
        if data.get("round"):
            details.append(f"Turno: {data['round']}")
        if data.get("postponed"):
            details.append(
                "Rinvio: "
                + (
                    f"nuova data {str(data['postponed_to'])[:10]}"
                    if data.get("postponed_to")
                    else "data da destinarsi"
                )
            )
            if data.get("postponed_from"):
                details.append(f"Data originaria: {str(data['postponed_from'])[:10]}")
            if data.get("postponement_reason"):
                details.append(f"Motivo: {data['postponement_reason']}")
        if data.get("venue"):
            details.append(f"Stadio: {data['venue']}")
        if data.get("location"):
            details.append(f"Località: {data['location']}")
        if is_match and _is_official_international_match(data) and "broadcast_options" in data:
            details.extend(_broadcast_description_lines(data))
        elif is_match and data.get("broadcast_it"):
            details.append(f"Dove vederla in Italia: {data['broadcast_it']}")
        if is_match and data.get("time_source") and not data.get("broadcast_notes_compact"):
            details.append(f"Fonte orario: {data['time_source']}")
        if not is_match and data.get("notes"):
            details.append(str(data["notes"]))
        standing = data.get("serie_a_standing") or {}
        if is_match and _competition_family(str(data.get("competition") or "")) == "serie-a" and standing:
            goal_difference = standing.get("goal_difference")
            goal_difference_text = (
                f" — DR {int(goal_difference):+d}" if goal_difference is not None else ""
            )
            context = standing.get("context") or []
            if context:
                if standing.get("provisional") is True:
                    pending_recoveries = standing.get("pending_recoveries") or []
                    if len(pending_recoveries) == 1:
                        details.append(
                            "Classifica Serie A provvisoria — recupero "
                            f"{pending_recoveries[0]} ancora da disputare:"
                        )
                    elif pending_recoveries:
                        details.append(
                            "Classifica Serie A provvisoria — recuperi "
                            f"{', '.join(str(item) for item in pending_recoveries)} "
                            "ancora da disputare:"
                        )
                    else:
                        details.append("Classifica Serie A provvisoria — giornata in corso:")
                elif standing.get("provisional") is False:
                    details.append("Classifica Serie A aggiornata — giornata completata:")
                else:
                    details.append("Classifica Serie A:")
                for row in context:
                    is_milan_row = _is_milan(str(row.get("team") or ""))
                    marker = "▶" if is_milan_row else " "
                    extra = (
                        f" — {standing['played']} PG{goal_difference_text}"
                        if is_milan_row
                        else ""
                    )
                    details.append(
                        f"{marker} {row['position']}. {row['team']} — {row['points']} pt{extra}"
                    )
            else:
                details.append(
                    f"Classifica Milan: {standing['position']}º — {standing['points']} pt — "
                    f"{standing['played']} PG{goal_difference_text}"
                )
            if standing.get("updated_at"):
                updated = datetime.fromisoformat(str(standing["updated_at"]).replace("Z", "+00:00"))
                details.append(
                    f"Classifica aggiornata: {updated.astimezone(ROME).strftime('%d/%m/%Y %H:%M')}"
                )
            if standing.get("source"):
                details.append(f"Fonte classifica: {standing['source']}")
        component.add("description", "\n".join(details))
        component.add("categories", [str(data["competition"]), "AC Milan"])
        component.add("transp", "OPAQUE")
        if not data.get("postponed") or data.get("postponed_to"):
            reminder_minutes = int(data.get("reminder_minutes") or (150 if is_match else 30))
            alarm = Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add("description", f"Tra {reminder_minutes} minuti: {data['title']}")
            alarm.add("trigger", timedelta(minutes=-reminder_minutes))
            component.add_component(alarm)
        calendar.add_component(component)
    return calendar.to_ical()


def _atomic_write_many(outputs: list[tuple[Path, bytes]]) -> None:
    staged: list[tuple[Path, Path]] = []
    try:
        for path, content in outputs:
            if path.exists() and path.read_bytes() == content:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{path.name}.", dir=path.parent
            )
            temporary = Path(temporary_name)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            staged.append((temporary, path))
        for temporary, path in staged:
            os.replace(temporary, path)
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)


def update_calendar(root: Path, session: requests.Session | None = None, today: date | None = None) -> list[dict[str, Any]]:
    root = root.resolve()
    data_dir = root / "data"
    events_path = data_dir / "events.json"
    manual_path = data_dir / "manual_events.json"
    calendar_events_path = data_dir / "calendar_events.json"
    previous_payload = load_json(events_path, {"events": []})
    previous = previous_payload.get("events", []) if isinstance(previous_payload, dict) else []
    now = datetime.now(timezone.utc).replace(microsecond=0)
    changed_at = now.isoformat().replace("+00:00", "Z")

    reference_today = today or datetime.now(ROME).date()
    active_session = session or build_session()
    fetched = fetch_remote_events(active_session, reference_today)
    discovery_sources = {"AC Milan", "ESPN", "TheSportsDB"}
    discovered_events = [event for event in fetched.events if not event.get("_time_overlay")]
    if not discovery_sources.intersection(fetched.successful_sources) or not discovered_events:
        raise UpdateError(
            "Nessuna fonte remota disponibile; calendar.ics e data/events.json sono rimasti invariati. "
            + "; ".join(fetched.errors[:3])
        )

    remote = merge_remote_events(fetched.events)
    manual = load_manual_events(manual_path)
    combined = merge_manual_events(remote, manual)
    broadcast_sources = load_broadcast_sources(data_dir / "broadcast_sources.json")
    combined, broadcast_errors = apply_verified_broadcasts(
        active_session,
        combined,
        previous,
        broadcast_sources,
        changed_at,
        now,
    )
    fetched.errors.extend(f"Broadcast {error}" for error in broadcast_errors)
    combined = apply_manual_international_tv_options(
        combined, load_json(manual_path, {})
    )
    participating_competitions = {
        _competition_family(str(event.get("competition") or ""))
        for event in combined
        if str(event.get("event_kind") or "match") == "match"
    }
    configured_calendar_events = load_calendar_events(
        calendar_events_path, participating_competitions
    )
    participating_competitions.update(
        _competition_family(str(event.get("competition") or ""))
        for event in configured_calendar_events
    )
    automatic_calendar_events = [
        event
        for event in (fetched.calendar_events or [])
        if (
            _competition_family(str(event.get("competition") or ""))
            in participating_competitions
            or (
                _competition_family(str(event.get("competition") or "")) == "coppa-italia"
                and "serie-a" in participating_competitions
            )
        )
    ]
    previous_calendar_events = [
        event
        for event in previous
        if str(event.get("event_kind") or "match") != "match"
    ]
    combined.extend(
        merge_calendar_events(
            automatic_calendar_events,
            configured_calendar_events,
            previous_calendar_events,
        )
    )
    combined.sort(key=_event_datetime)
    standing_with_timestamp: dict[str, Any] | None = None
    if fetched.serie_a_standing:
        standing_with_timestamp = deepcopy(fetched.serie_a_standing)
        previous_standing = (
            previous_payload.get("serie_a_standing")
            if isinstance(previous_payload, dict)
            else None
        )
        previous_without_timestamp = {
            key: value
            for key, value in (previous_standing or {}).items()
            if key != "updated_at"
        }
        standing_with_timestamp["updated_at"] = (
            str(previous_standing["updated_at"])
            if previous_standing
            and previous_without_timestamp == fetched.serie_a_standing
            and previous_standing.get("updated_at")
            else changed_at
        )
    serie_a_matches = [
        event
        for event in combined
        if str(event.get("event_kind") or "match") == "match"
        and _competition_family(str(event.get("competition") or "")) == "serie-a"
    ]
    matches_today = [
        event for event in serie_a_matches if _event_datetime(event).date() == reference_today
    ]
    current_or_previous_serie_a_match = (
        matches_today[-1]
        if matches_today
        else next(
            (
                event
                for event in reversed(serie_a_matches)
                if _event_datetime(event).date() < reference_today
            ),
            None,
        )
    )
    next_serie_a_match = next(
        (
            event for event in serie_a_matches
            if _event_datetime(event).date() > reference_today
            and _normalize(str(event.get("status") or ""))
            not in {"played", "final", "full-time", "ft", "completed", "status-final"}
        ),
        None,
    )
    canonical: list[dict[str, Any]] = []
    used_uids: set[str] = set()
    for event in combined:
        if (
            (event is current_or_previous_serie_a_match or event is next_serie_a_match)
            and standing_with_timestamp
        ):
            event = deepcopy(event)
            event["serie_a_standing"] = deepcopy(standing_with_timestamp)
        canonical.append(_canonical_event(event, previous, changed_at, used_uids))
    if len({event["uid"] for event in canonical}) != len(canonical):
        raise ValueError("Il calendario contiene UID duplicati; output precedente conservato")

    ignored = {"last_modified", "sequence"}
    old_without_meta = [{key: value for key, value in item.items() if key not in ignored} for item in previous]
    new_without_meta = [{key: value for key, value in item.items() if key not in ignored} for item in canonical]
    last_changed = (
        str(previous_payload.get("last_changed"))
        if isinstance(previous_payload, dict) and old_without_meta == new_without_meta and previous_payload.get("last_changed")
        else changed_at
    )
    payload = {
        "schema_version": 1,
        "timezone": "Europe/Rome",
        "last_changed": last_changed,
        "sources_used": fetched.successful_sources,
        "source_errors": fetched.errors,
        "serie_a_standing": standing_with_timestamp,
        "event_count": len(canonical),
        "events": canonical,
    }
    json_bytes = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    ical_bytes = build_ical(canonical)

    # Write only after every parsing and rendering step succeeds. A failed run
    # therefore cannot truncate or replace the last valid published calendar.
    _atomic_write_many([(events_path, json_bytes), (root / "calendar.ics", ical_bytes)])
    LOGGER.info("Generati %d eventi da %s", len(canonical), ", ".join(fetched.successful_sources))
    return canonical
