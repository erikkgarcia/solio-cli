"""What someone writes, like "Haaland out GW20-23: 15%", as data: names, clubs, gameweeks and chances. No browser here.

tidy() rewrites loose wording in the strict way, parse() reads that. Used by `solio-whatif`, `solio-minutes` and `solio-chips`.
"""

import csv
import re
import unicodedata
from datetime import datetime, timedelta
from difflib import get_close_matches
from typing import Any

from .config import OUTPUT_DIR
from .fixtures import saved_chances

LAST_GW = 38


class WhatIfError(Exception):
    """The scenarios can't be built."""


# ---------------------------------------------------------------- wording

NUMBER = r"(\d+(?:\.\d+)?)"
WEEK = r"(?:GW|game\s?weeks?|weeks?)\s*(\d{1,2})(?!\d)"

VERBS = {"out": "out|injured|suspended|banned|missing|unavailable|sidelined|not playing", "back": "back|returns|returning|fit again",
         "weaker": "weaker|worse", "stronger": "stronger|better"}

USUAL_CHANGE = 20  # % weaker or stronger when the size is not given


def tidy(text: str, players: list[tuple[str, str]] | None = None, chances: dict[str, Any] | None = None) -> str:
    """Rewrite a loosely written uncertainty the way parse() wants it. `players`: every (name, club) in Solio, to check the names."""
    s = " ".join(re.sub("[\u2010-\u2015\u2212]", "-", text).split())
    if fixture := tidy_fixture(s, saved_chances() if chances is None else chances):
        return fixture
    s = re.sub(rf"^(.+?)\s+(?:by\s+)?{NUMBER}\s*%\s+({VERBS['weaker']}|{VERBS['stronger']})\b", r"\1 \3 by \2%", s, flags=re.I)
    m = re.fullmatch(rf"(.+?)\s+(?:(?:is|are|gets?|comes?)\s+)?({'|'.join(VERBS.values())})\b(.*)", s, re.I)
    if not m:
        raise WhatIfError(f"not understood: \"{text}\". Write it like \"Haaland out GW19-22: 15%\", \"Saka back: GW20 60%, GW21 40%\" "
                          "or \"Man Utd weaker by 20%: 30%\"")
    who, rest = m[1], m[3].strip()
    verb = next(k for k, words in VERBS.items() if re.fullmatch(words, m[2], re.I))
    if verb in ("weaker", "stronger"):
        team = find_team(who, players)
        if t := re.fullmatch(rf"(?:by\s+)?{NUMBER}\s*%\s*[:,]?\s*{NUMBER}\s*%?", rest, re.I):
            return f"{team} {verb} by {t[1]}%: {t[2]}%"
        if t := re.fullmatch(rf":\s*{NUMBER}\s*%?", rest):
            return f"{team} {verb} by {USUAL_CHANGE}%: {t[1]}%"
        raise WhatIfError(f"write how much and how likely, like \"{team} {verb} by 20%: 30%\", not \"{text}\"")
    who = find_player(who, players)
    if verb == "out":
        o = re.fullmatch(rf":?\s*(?:(?:in|for|from)\s+)?{WEEK}(?:\s*(?:-|to)\s*(?:GW\s*)?(\d{{1,2}})(?!\d))?\s*(:?)\s*{NUMBER}\s*(%?)", rest, re.I)
        if not o or not (o[3] or o[5]):
            raise WhatIfError(f"write the gameweeks and how likely it is, like \"{who} out GW19-22: 15%\", not \"{text}\"")
        return f"{who} out GW{o[1]}{'-' + o[2] if o[2] else ''}: {o[4]}%"
    parts = [re.fullmatch(rf"\s*(?:in\s+)?{WEEK}\s*[:=]?\s*{NUMBER}\s*%?\s*", p, re.I) for p in re.split(r",|;|\band\b", rest.lstrip(": "))]
    if not all(parts):
        raise WhatIfError(f"write return weeks like \"{who} back: GW20 60%, GW21 40%\", not \"{text}\"")
    return f"{who} back: " + ", ".join(f"GW{p[1]} {p[2]}%" for p in parts)


MATCH = r"([A-Z]{3}-[A-Z]{3})"


def tidy_fixture(s: str, chances: dict[str, Any]) -> str:
    """The same for a match that may move, with the percentages filled in. Empty = this is not about a match."""
    head, _, tail = s.partition(":")
    m = re.fullmatch(r"(.+?)(?:\s+moves?(?:\s+from\s+GW\s*(\d+))?)?", head.strip(), re.I)
    names = [_match(x) for x in re.split(r"\s+or\s+", m[1], flags=re.I)] if m else []
    if not names or not all(names):
        return ""
    if len(names) > 2 or len(set(names)) < len(names):
        raise WhatIfError("use one match, or two matches where exactly one moves")
    unknown = [n for n in names if n not in chances]
    if unknown:
        raise WhatIfError(f"{' and '.join(unknown)} can't move, according to Solio. The matches that can: {', '.join(chances) or 'none'}")
    if len(names) == 1:
        parts = [(names[0], *p) for p in _weeks(tail, s)] if tail else [(names[0], g, c) for g, c in chances[names[0]]["chances"].items()]
        return f"{names[0]}: " + ", ".join(f"GW{g} {c:g}%" for _, g, c in _to_100(parts, s))
    if not m[2]:
        raise WhatIfError(f"write from which gameweek one of them moves, like \"{' or '.join(names)} moves from GW30\"")
    home = int(m[2])
    if tail:
        parts = []
        for piece in tail.split(","):
            p = re.fullmatch(r"\s*(\S+)\s+(GW.+)", piece, re.I)
            if not p or _match(p[1]) not in names:
                raise WhatIfError(f"write the match for every percentage, like \"{names[0]} GW25 60%\"")
            parts += [(_match(p[1]), *w) for w in _weeks(p[2], s)]
    else:
        parts = [(n, g, c) for n in names for g, c in chances[n]["chances"].items() if g != home]
    return f"{' or '.join(names)} moves from GW{home}: " + ", ".join(f"{n} GW{g} {c:g}%" for n, g, c in _to_100(parts, s))


def _match(text: str) -> str | None:
    """"ful-liv", "Fulham v Liverpool" -> "FUL-LIV"."""
    for sep in (r"\s+(?:v|vs)\.?\s+", r"\s*-\s*"):
        teams = [team_code(t) for t in re.split(sep, text.strip(), flags=re.I)]
        if len(teams) == 2 and all(teams):
            return "-".join(teams)
    return None


def _weeks(text: str, whole: str) -> list[tuple[int, float]]:
    found = [re.fullmatch(rf"\s*{WEEK}\s*[:=]?\s*{NUMBER}\s*%?\s*", p, re.I) for p in text.split(",")]
    if not all(found):
        raise WhatIfError(f"write the gameweeks like \"FUL-LIV: GW25 60%, GW30 40%\", not \"{whole}\"")
    return [(int(p[1]), float(p[2])) for p in found]


def _to_100(parts: list[tuple[str, int, float]], whole: str) -> list[tuple[str, int, float]]:
    """Solio rounds to whole percentages, so 98 or 102 together is fine."""
    total = sum(c for *_, c in parts)
    if not 96 <= total <= 104:
        raise WhatIfError(f"the percentages add up to {total:g}, not 100, in \"{whole}\"")
    top = max(range(len(parts)), key=lambda n: parts[n][2])
    return [(m, g, c + (100 - total if n == top else 0)) for n, (m, g, c) in enumerate(parts)]


# ---------------------------------------------------------------- names

# Solio's team strength file uses the three-letter codes; codes can be used in a scenario as well.
CODES = {"arsenal": "ARS", "aston villa": "AVL", "brighton": "BHA", "bournemouth": "BOU", "brentford": "BRE", "burnley": "BUR", "chelsea": "CHE",
         "coventry": "COV", "crystal palace": "CRY", "everton": "EVE", "fulham": "FUL", "hull": "HUL", "hull city": "HUL", "ipswich": "IPS",
         "leeds": "LEE", "leeds united": "LEE", "leicester": "LEI", "liverpool": "LIV", "man city": "MCI", "man utd": "MUN", "newcastle": "NEW",
         "nott'm forest": "NFO", "southampton": "SOU", "spurs": "TOT", "tottenham": "TOT", "tottenham hotspur": "TOT", "sunderland": "SUN", "west ham": "WHU", "wolves": "WOL",
         "manchester city": "MCI", "manchester united": "MUN", "man united": "MUN", "nottingham forest": "NFO", "nottm forest": "NFO", "forest": "NFO",
         "villa": "AVL", "newcastle united": "NEW", "west ham united": "WHU", "leicester city": "LEI", "ipswich town": "IPS", "coventry city": "COV",
         # other common spellings (most from github.com/openfootball/clubs); nothing that can mean two clubs, like "City", "United" or "Reds"
         "man u": "MUN", "manchester u": "MUN", "manchester utd": "MUN", "man c": "MCI", "manchester c": "MCI", "palace": "CRY", "c palace": "CRY",
         "crystal p": "CRY", "a villa": "AVL", "brighton hove": "BHA", "brighton and hove": "BHA", "brighton hove albion": "BHA",
         "brighton and hove albion": "BHA", "b'mouth": "BOU", "leeds utd": "LEE", "newcastle utd": "NEW", "n forest": "NFO", "notts forest": "NFO",
         "nott forest": "NFO", "nottham forest": "NFO", "soton": "SOU", "hotspur": "TOT", "tottenham h": "TOT", "west ham utd": "WHU",
         "wolverhampton": "WOL", "wolverhampton wanderers": "WOL"}


def fold(name: str) -> str:
    """For comparing names: Groß = gross, Ødegaard = odegaard, B.Fernandes = b fernandes."""
    name = name.casefold().translate(str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "ł": "l", "ı": "i", "þ": "th"}))
    return "".join(c for c in unicodedata.normalize("NFKD", name) if c.isalnum())


def team_code(team: str) -> str | None:
    known = {fold(k): v for k, v in CODES.items()} | {fold(v): v for v in CODES.values()}
    return known.get(fold(re.sub(r"^A?FC\s+|\s+A?FC$", "", team.strip().replace(".", ""), flags=re.I)))  # "Everton FC", "A.F.C. Bournemouth"


def find_team(team: str, players: list[tuple[str, str]] | None) -> str:
    names = {team_code(club): club for _, club in players or []}
    code = team_code(team)
    if code and (not players or code in names):
        return names.get(code, team)
    near = get_close_matches(fold(team), [fold(c) for c in names.values()] or [fold(c) for c in CODES], 1)
    hint = next((c for c in [*names.values(), *CODES] if near and fold(c) == near[0]), "")
    raise WhatIfError(f"unknown team: {team}." + (f" Did you mean {hint}?" if hint else ""))


def find_player(who: str, players: list[tuple[str, str]] | None) -> str:
    """The name as Solio writes it, with the club if that was given. Never guesses: a name that is only similar is an error with a hint."""
    if not players:
        return who
    m = re.fullmatch(r"(.+?)\s*\(([^)]+)\)", who)
    name, club = (m[1], m[2]) if m else (who, "")
    if club:
        club = find_team(club, players)
    same = [p for p in players if fold(p[0]) == fold(name)]
    found = [p for p in same if not club or p[1] == club]
    if len(found) == 1:
        return f"{found[0][0]} ({club})" if club else found[0][0]
    if same:
        options = " or ".join(f"{n} ({c})" for n, c in same)
        raise WhatIfError(f"no {name} at {club}. Did you mean {options}?" if club else f"more than one player is called {name}. Write {options}")
    names: dict[str, list[str]] = {}
    for n, c in players:
        names.setdefault(fold(n), []).append(f"{n} ({c})")
    words = [fold(w) for w in name.split() if len(fold(w)) > 3]
    near = [n for n in names if any(n.endswith(w) for w in words)] + get_close_matches(fold(name), names, 3, 0.7)
    hints = [x for n in dict.fromkeys(near) for x in names[n]][:3]
    raise WhatIfError(f"no player called {name} in Solio." + (f" Did you mean {' or '.join(hints)}?" if hints else ""))


def saved_players(now: datetime | None = None) -> list[tuple[str, str]] | None:
    """Every (name, club) from the newest saved projections, or None if there are none from the last week."""
    file = max(OUTPUT_DIR.glob("projections_2*.csv"), default=None)
    if not file or datetime.fromtimestamp(file.stat().st_mtime) < (now or datetime.now()) - timedelta(days=7):
        return None
    with open(file, encoding="utf-8-sig", newline="") as f:
        players = [(r["Name"], r["Team"]) for r in csv.DictReader(f)]
    return players if len(players) > 100 else None


def coming_gw() -> int:
    """The coming gameweek in the newest saved projections; run() checks it. 0 = not known."""
    file = max(OUTPUT_DIR.glob("projections_2*.csv"), default=None)
    if not file:
        return 0
    with open(file, encoding="utf-8-sig", newline="") as f:
        return min((int(k[:-4]) for k in next(csv.reader(f)) if re.fullmatch(r"\d+_Pts", k)), default=0)


# ---------------------------------------------------------------- the strict form -> options with chances

def parse_fixture(text: str, chances: dict[str, Any]) -> dict[str, Any] | None:
    """A match that may move, as tidy() writes it. Options: {"label", "chance", "kind": "fixture", "moved", "where": {match: gameweek},
    "usual": {match: gameweek in Solio's projections}}."""
    if m := re.fullmatch(rf"{MATCH} or {MATCH} moves from GW(\d+): (.+)", text):
        home, names = int(m[3]), [m[1], m[2]]
        parts = [re.fullmatch(rf"{MATCH} GW(\d+) {NUMBER}%", p) for p in m[4].split(", ")]
        found = [(p[1], int(p[2]), float(p[3])) for p in parts if p]
    elif m := re.fullmatch(rf"{MATCH}: (.+)", text):
        home, names = None, [m[1]]
        parts = [re.fullmatch(rf"GW(\d+) {NUMBER}%", p) for p in m[2].split(", ")]
        found = [(m[1], int(p[1]), float(p[2])) for p in parts if p]
    else:
        return None
    if not all(parts) or len({f[:2] for f in found}) != len(found) or len(found) < 2 or not all(1 <= g <= LAST_GW and c > 0 for _, g, c in found) \
            or any(n not in names or g == home for n, g, _ in found):
        raise WhatIfError(f"wrong gameweeks or percentages in \"{text}\"")
    usual = {n: chances.get(n, {}).get("week") for n in names}
    return {"text": text, "options": [{"label": f"{n} in GW{g}", "chance": c / 100, "kind": "fixture", "moved": n, "usual": usual,
                                       "home": home, "known": min(g for _, g, _ in found),
                                       "where": {o: home for o in names} | {n: g}} for n, g, c in found]}


def parse(text: str) -> dict[str, Any]:
    """One uncertainty: {"text", "options": [{"label", "chance", "kind", ...}]}, chances adding up to 1."""
    if fixture := parse_fixture(text.strip(), saved_chances()):
        return fixture
    head, sep, tail = text.strip().rpartition(":")
    if not sep:
        raise WhatIfError(f"no ':' before the percentage in \"{text}\"")
    who = r"(?P<who>[^:]+?)(?:\s*\((?P<club>[^)]+)\))?"
    if m := re.fullmatch(rf"{who}\s+out\s+GW(\d+)(?:\s*-\s*(?:GW)?(\d+))?", head, re.I):
        first, last = int(m[3]), int(m[4] or m[3])
        if not 1 <= first <= last <= LAST_GW:
            raise WhatIfError(f"wrong gameweeks in \"{text}\"")
        chance = _percent(tail, text)
        weeks = f"GW{first}" + (f"–{last}" if last > first else "")
        options = [{"label": f"{m['who']} plays", "chance": 1 - chance, "kind": "none"},
                   {"label": f"{m['who']} out {weeks}", "chance": chance, "kind": "out", "player": m["who"], "club": m["club"],
                    "first": first, "last": last}]
    elif m := re.fullmatch(rf"{who}\s+back", head, re.I):
        parts = [re.fullmatch(r"\s*GW(\d+)\s+(\d+(?:\.\d+)?)\s*%\s*", p, re.I) for p in tail.split(",")]
        if not all(parts) or len(parts) < 2:
            raise WhatIfError(f"write return weeks like \"Saka back: GW20 60%, GW21 40%\", not \"{text}\"")
        options = [{"label": f"{m['who']} back GW{p[1]}", "chance": float(p[2]) / 100, "kind": "back", "player": m["who"], "club": m["club"],
                    "gw": int(p[1])} for p in parts]
        weeks = [o["gw"] for o in options]
        if len(set(weeks)) != len(weeks) or not all(1 <= w <= LAST_GW for w in weeks):
            raise WhatIfError(f"wrong gameweeks in \"{text}\"")
        if any(not o["chance"] for o in options) or abs(sum(o["chance"] for o in options) - 1) > 0.011:
            raise WhatIfError(f"the percentages must add up to 100 in \"{text}\"")
        options.sort(key=lambda o: o["gw"])
    elif m := re.fullmatch(r"(?P<team>[^:]+?)\s+(weaker|stronger)\s+by\s+(\d+(?:\.\d+)?)\s*%", head, re.I):
        chance, size = _percent(tail, text), float(m[3])
        if not 1 <= size <= 50:
            raise WhatIfError(f"use a strength change from 1% to 50% in \"{text}\"")
        word = m[2].lower()
        options = [{"label": f"{m['team']} as projected", "chance": 1 - chance, "kind": "none"},
                   {"label": f"{m['team']} {word} by {size:g}%", "chance": chance, "kind": "team", "team": m["team"],
                    "change": size / 100 * (-1 if word == "weaker" else 1)}]
    else:
        raise WhatIfError(f"not understood: \"{text}\"")
    return {"text": text.strip(), "options": options}


def _percent(text: str, whole: str) -> float:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%\s*", text)
    if not m or not 1 <= float(m[1]) <= 99:
        raise WhatIfError(f"use a percentage from 1% to 99% in \"{whole}\"")
    return float(m[1]) / 100
