"""`solio-whatif`: what is the best move now, when the future can go several ways?

Give one or more uncertainties; all combinations become branches in Solio, solved together:

  solio-whatif "Haaland out GW18-22: 15%" "Saka back: GW20 20%, GW21 40%, GW22 25%, GW23 15%"
  solio-whatif "Man Utd weaker by 20%: 30%"          # scores 20% less and concedes 20% more; or "stronger by"
  solio-whatif --show "..."                          # only show the branches and how likely they are

  solio-whatif "FUL-LIV or IPS-CRY moves from GW30"  # exactly one of them moves (one cup semi-final decides both), see below

A match that may move: "MCI-MUN moves" uses the percentages Solio shows, saved by the last `solio` run. Your own: "MCI-MUN: GW26 40%, GW30 60%",
or for two matches "FUL-LIV or IPS-CRY moves from GW30: FUL-LIV GW25 60%, FUL-LIV GW32 20%, IPS-CRY GW35 20%".

Someone may not play in the COMING gameweek: "Haaland 80% out GW18", "Haaland 30 GW18" (all forms of `solio-minutes`, with the gameweek). That changes the
minutes in every branch, so it doesn't add combinations. The result has the best move with Solio's own minutes as well ("normal").

A player's club can be added when a name is not unique: "Wilson (Fulham) out GW18-20: 25%".
Other ways to write it work too, like "gross injured gw19 to 22 15%" or "Man United worse: 30%" (20% weaker unless you say how much).
Names are checked against the player list saved by the last `solio` run.

Branches split in the gameweek where you would find out. The first split is after the coming gameweek, so its transfers are the same in
every branch: that is the decision to make now. Something that happens in the coming gameweek itself can't be part of a branch; other minutes then can (see above).

Branches are saved in the Solio account while this runs. They are removed afterwards and the plan is compared with how it was. The plan as it
was is kept in output/whatif_state.json until that is done, so an interrupted run is cleaned up by the next one. If the plan already has
branches, nothing is done.
"""

import argparse
import csv
import json
import math
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta
from difflib import get_close_matches
from itertools import product
from typing import Any

from dotenv import load_dotenv
from playwright.sync_api import Page

from .browser import create_browser_context
from .config import OUTPUT_DIR
from .fixtures import BoardError, misplaced, open_board, place, saved_chances
from . import live
from .login import open_solio
from .settings import SettingsError, load_solver_settings
from .solve import SolveError, _screenshot, _set_slider, apply_settings, click_optimise, open_optimise_tab, set_horizon, wait_for_completion

STATE_FILE = OUTPUT_DIR / "whatif_state.json"
MAX_BRANCHES = 16
LAST_GW = 38


class WhatIfError(Exception):
    """The scenarios can't be built."""


# ---------------------------------------------------------------- scenarios -> tree (no browser)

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
SMALL = 0.045  # a gameweek less likely than this is left out when there are more than two possibilities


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


def within(u: dict[str, Any], start: int, end: int) -> dict[str, Any]:
    """Join the options that look the same in the gameweeks that are solved, and leave out what is very unlikely."""
    if u["options"][0]["kind"] != "fixture":
        return u
    groups: dict[str, list[dict[str, Any]]] = {}
    for o in u["options"]:
        groups.setdefault(str(sorted(changes(o, start, end).items())), []).append(o)
    out = []
    for group in groups.values():
        first = group[0]
        where = {m: w if w and start <= w <= end else None for m, w in first["where"].items()}
        label = first["label"] if len(group) == 1 and where[first["moved"]] else \
            f"{' or '.join(dict.fromkeys(o['moved'] for o in group))} not in GW{start}–{end}"
        out.append(first | {"label": label, "chance": sum(o["chance"] for o in group), "where": where, "all_moved": {o["moved"] for o in group}})
    if len(out) > 2:
        likely = [o for o in out if o["chance"] >= SMALL]
        likely = likely if len(likely) > 1 else sorted(out, key=lambda o: -o["chance"])[:2]
        for o in [o for o in out if o not in likely]:  # its chance goes to the same match in other weeks: how likely it is to move must stay the same
            same = [x for x in likely if o["moved"] in x["all_moved"]] or likely
            total = sum(x["chance"] for x in same)
            likely = [x | {"chance": x["chance"] * (1 + o["chance"] / total)} if x in same else x for x in likely]
        out = likely
    if len(out) < 2:
        raise WhatIfError(f"\"{u['text']}\" changes nothing in GW{start}–{end}, the gameweeks after the coming one")
    total = sum(o["chance"] for o in out)
    return u | {"options": [{k: v for k, v in o.items() if k != "all_moved"} | {"chance": o["chance"] / total} for o in out]}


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


def changes(option: dict[str, Any], start: int, end: int) -> dict[tuple, Any]:
    """What an option changes in Solio: {(gameweek it shows, "player"|"team", who, club): value}. start = first gameweek after the split."""
    if option["kind"] == "out":
        return {(gw, "player", option["player"], option["club"]): "out" for gw in range(max(start, option["first"]), min(end, option["last"]) + 1)}
    if option["kind"] == "back":  # Solio spreads an unsure return over several weeks, so set the weeks after it as well
        return {(gw, "player", option["player"], option["club"]): "out" if gw < option["gw"] else "full" for gw in range(start, end + 1)}
    if option["kind"] == "fixture":  # True = played that week, False = not played in the week where Solio's projections have it
        out = {}
        for match, week in option["where"].items():
            usual = option["usual"][match]
            if usual and usual != week and start <= usual <= end:
                out[usual, "fixture", match, None] = False
            if week and start <= week <= end:
                out[week, "fixture", match, None] = True
        if option["home"] and start <= option["home"] <= end:  # the cup tie that decides which match moves is played before the first new date
            out[max(start, option["known"]), "known", option["moved"], None] = True
        return out
    if option["kind"] == "team":
        return {(start, "team", option["team"], None): option["change"]}
    return {}


def combine(uncertainties: list[dict[str, Any]], start: int, end: int) -> list[dict[str, Any]]:
    """All combinations: {"labels", "chance", "changes"}."""
    seen: set[str] = set()
    for u in uncertainties:
        who = {(o.get("player") or o.get("team", "")).casefold() for o in u["options"]} - {""} | {m for o in u["options"] for m in o.get("where", {})}
        if who & seen:
            raise WhatIfError(f"{', '.join(who & seen)}: use one line per player, team or match")
        seen |= who
        for o in u["options"]:
            if o["kind"] == "out" and o["first"] <= o["last"] == start - 1:
                raise WhatIfError(f"GW{start - 1} is the coming gameweek, and What if? is for later ones. Change the minutes instead: "
                                  f"\"{o['player']} {o['chance']:.0%} out\" or \"{o['player']} 30\" (solio-minutes)")
            if o["kind"] not in ("none", "fixture") and not changes(o, start, end):
                raise WhatIfError(f"\"{o['label']}\" changes nothing in GW{start}–{end}, the gameweeks after the coming one")
    leaves = []
    for combo in product(*(u["options"] for u in uncertainties)):
        what: dict[tuple, Any] = {}
        for o in combo:
            what |= changes(o, start, end)
        leaf = {"labels": [o["label"] for o in combo], "chance": math.prod(o["chance"] for o in combo), "changes": what}
        fixtures = [o for o in combo if o["kind"] == "fixture"]
        if fixtures:
            leaf["where"] = {m: w for o in fixtures for m, w in o["where"].items()}
            moved = [(club, o["where"][o["moved"]]) for o in fixtures if o["where"][o["moved"]] for club in o["moved"].split("-")]
            if len(set(moved)) < len(moved):
                continue  # a club can't play two moved matches in one gameweek
        leaves.append(leaf)
    total = sum(leaf["chance"] for leaf in leaves)
    return [leaf | {"chance": leaf["chance"] / total} for leaf in leaves] if abs(total - 1) > 1e-9 else leaves


def difference(a: dict[str, Any], b: dict[str, Any]) -> float:
    """How different two combinations of moved matches are, in gameweeks."""
    out = 0.0
    for match in a["where"]:
        x, y = a["where"][match], b["where"][match]
        if x != y:
            out += min(abs(x - y), 6) if x and y else 6
    return out


def reduce(leaves: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    """The combinations that represent all of them best. The chance of the others goes to the most similar one that is kept."""
    if len(leaves) <= count:
        return leaves
    kept: list[int] = []
    for _ in range(count):
        kept.append(min((n for n in range(len(leaves)) if n not in kept), key=lambda n: sum(
            leaf["chance"] * min(difference(leaf, leaves[k]) for k in [*kept, n]) for leaf in leaves)))
    chance = dict.fromkeys(kept, 0.0)
    for leaf in leaves:
        chance[min(kept, key=lambda k: difference(leaf, leaves[k]))] += leaf["chance"]
    return [leaves[k] | {"chance": chance[k]} for k in sorted(kept, key=lambda k: -chance[k])]


def make_tree(leaves: list[dict[str, Any]], gw: int, end: int, done: frozenset = frozenset()) -> dict[str, Any] | None:
    """Split the leaves after each gameweek, at the point where they start to differ.

    {"after": gw, "branches": [{"weight", "edits": {...}, "leaves": [labels], "next": tree or None}]}
    """
    for after in range(gw, end):
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for leaf in leaves:
            seen = tuple(sorted(((k, v) for k, v in leaf["changes"].items() if k[0] <= after + 1), key=str))
            groups.setdefault(seen, []).append(leaf)
        shared = _shared(leaves, done)
        if len(groups) == 1 and not any(k[0] == after + 1 for k in shared):
            continue
        total = sum(leaf["chance"] for leaf in leaves)
        branches = []
        for group in groups.values():
            edits = _shared(group, done)
            known = {"board": _board(group)} if "where" in group[0] else {}
            branches.append(known | {"weight": sum(leaf["chance"] for leaf in group) / total, "edits": edits, "leaves": [leaf["labels"] for leaf in group],
                             "next": make_tree(group, after + 1, end, done | edits.keys())})
        return {"after": after, "branches": branches}
    return None


def _board(leaves: list[dict[str, Any]]) -> dict[str, int | None]:
    """Where the matches are in a branch. None = no gameweek: not known yet, or after the last one that is solved."""
    first = leaves[0]["where"]
    return {m: w if all(leaf["where"][m] == w for leaf in leaves) else None for m, w in first.items()}


def _shared(leaves: list[dict[str, Any]], done: frozenset) -> dict[tuple, Any]:
    first = leaves[0]["changes"]
    return {k: v for k, v in first.items() if k not in done and all(leaf["changes"].get(k) == v for leaf in leaves)}


# ---------------------------------------------------------------- the plan tree on the page

TREE_JS = r"""
() => ({
  nodes: Object.fromEntries([...document.querySelectorAll('.react-flow__node')].map(n => [n.dataset.id,
    {kind: ([...n.classList].find(c => c.startsWith('react-flow__node-')) || '').slice(17),
     lines: n.innerText.split('\n').map(x => x.trim()).filter(Boolean)}])),
  edges: [...document.querySelectorAll('.react-flow__edge')].map(e => (e.getAttribute('aria-label') || '').match(/^Edge from (\S+) to (\S+)$/))
    .filter(Boolean).map(m => [m[1], m[2]])
})
"""
# The tree can be larger than the window, so nodes are clicked with events instead of the mouse.
CLICK_JS = r"""
([id, inner]) => {
  const node = document.querySelector(`.react-flow__node[data-id="${id}"]`);
  const e = node && (inner ? [...node.querySelectorAll('button')].find(b => new RegExp(inner).test(b.innerText.trim()))
                           : node.querySelector('div.group') || node);
  if (!e) return false;
  for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
    e.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, {bubbles: true, cancelable: true, view: window, button: 0}));
  return true;
}
"""


def read_tree(page: Page) -> dict[str, Any]:
    tree = page.evaluate(TREE_JS)
    # placeholders come and go with the selection: join the gameweeks on both sides of them
    for i in [i for i, n in tree["nodes"].items() if n["kind"].startswith("placeholder")]:
        before = [a for a, b in tree["edges"] if b == i]
        tree["edges"] += [[a, b] for a in before for b in _children(tree, i)]
        tree["edges"] = [e for e in tree["edges"] if i not in e]
        del tree["nodes"][i]
    return tree


def _children(tree: dict[str, Any], node: str) -> list[str]:
    return [b for a, b in tree["edges"] if a == node]


def _gw(node: dict[str, Any]) -> int | None:
    found = [int(x[2:]) for x in node["lines"] if re.fullmatch(r"GW\d+", x)]
    return found[0] if node["kind"] == "planNode" and found else None


def _click(page: Page, node: str, inner: str | None = None) -> None:
    if not page.evaluate(CLICK_JS, [node, inner]):
        raise WhatIfError("a gameweek or branch disappeared from Solio's plan")
    page.wait_for_timeout(700)


def shape(tree: dict[str, Any]) -> dict[str, Any]:
    """The parts of the plan that must be the same afterwards (points move a little every time)."""
    keep = {i for i, n in tree["nodes"].items() if n["kind"] in ("planNode", "infoNode", "rootNode")}
    return {"nodes": sorted(keep), "edges": sorted([a, b] for a, b in tree["edges"] if a in keep and b in keep)}


def first_plan_node(tree: dict[str, Any]) -> str:
    """The coming gameweek of a plan without branches."""
    if any(len(_children(tree, i)) > 1 for i in tree["nodes"]) or sum(n["kind"] == "infoNode" for n in tree["nodes"].values()) > 1:
        raise WhatIfError("your plan in Solio already has branches or scenarios, so nothing was changed")
    weeks = {i: _gw(n) for i, n in tree["nodes"].items() if _gw(n)}
    if not weeks:
        raise WhatIfError("no gameweeks found in Solio's plan")
    return min(weeks, key=lambda i: weeks[i])


def add_branches(page: Page, node: str, count: int) -> list[str]:
    before = set(read_tree(page)["nodes"])
    for n in range(count):
        _click(page, node)
        page.locator('[data-id="after-placeholder"]').wait_for(state="attached", timeout=10000)
        _click(page, "after-placeholder")
        for _ in range(20):
            tree = read_tree(page)
            new = [i for i in _children(tree, node) if tree["nodes"][i]["kind"] == "infoNode" and i not in before]
            if len(new) > n:
                _remember(new)
                break
            page.wait_for_timeout(500)
        else:
            raise WhatIfError("Solio did not add a branch")
    page.wait_for_timeout(500)
    return new


def set_weight(page: Page, node: str, weight: float) -> None:
    _click(page, node)  # the percentage is only shown on a selected branch
    _click(page, node, r"^\d+%$")
    popup = page.locator('[role="dialog"]').filter(has=page.get_by_role("slider"))
    popup.last.wait_for(timeout=5000)
    got = _set_slider(page, popup.last.get_by_role("slider").first, max(0.01, round(weight, 2)))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    if abs(got - max(0.01, round(weight, 2))) > 0.011:
        raise WhatIfError("could not set how likely a branch is")


def _projections(page: Page, part: str) -> None:
    page.get_by_role("tab", name=re.compile("^projections$", re.I)).first.click()
    page.get_by_text(re.compile(f"^{part}$", re.I)).first.click()
    page.wait_for_timeout(800)


def _modifications(page: Page) -> int:
    return int(re.search(r"\d+", page.get_by_role("button", name=re.compile(r"^\d+ modifications?$")).first.get_attribute("aria-label")).group())


def open_player(page: Page, name: str, club: str | None) -> None:
    search = page.get_by_placeholder(re.compile("^search", re.I)).last
    search.fill(name)
    page.wait_for_timeout(1500)
    table = next(b for b in (c.bounding_box() for c in page.locator("canvas").all()) if b)
    scale = table["width"] / 772
    for row in range(5):  # the table is a picture, so open the rows until the right player is shown
        page.mouse.click(table["x"] + 45 * scale, table["y"] + (36 + 24 * row) * scale)
        page.wait_for_timeout(900)
        close = page.get_by_role("button", name="Close player details")
        if not close.count():
            continue
        title, clubs = page.evaluate(r"""() => {
          let p = document.querySelector('button[aria-label="Close player details"]');
          while (p && !/EO \d/.test(p.innerText)) p = p.parentElement;
          return [(p?.innerText || '').trim().split('\n')[0].trim(), [...(p?.querySelectorAll('img') || [])].map(i => i.alt)]; }""")
        own = next((c for c in clubs if c != title), "")  # the pictures: the player, his club, then the clubs he will play against
        if title.casefold() == name.casefold() and (not club or club.casefold() in own.casefold()):
            tab = page.get_by_role("tab", name=re.compile("edit projections", re.I)).first
            tab.click()
            page.wait_for_timeout(600)
            sliders = page.get_by_role("button", name=re.compile("edit minutes with sliders", re.I))
            if sliders.count():
                sliders.first.click()
                page.wait_for_timeout(400)
            return
    raise WhatIfError(f"player not found in Solio: {name}" + (f" ({club})" if club else ""))


MINUTES = ("Plays", re.compile(r"^On at \d+'$"), "Full 90")  # linked: a higher slider pulls the ones above it along


def _minutes(page: Page, gw: int) -> list[float]:
    page.get_by_role("button", name=f"GW{gw}", exact=True).last.click()
    page.wait_for_timeout(350)
    return [float(page.get_by_label(label, exact=True).first.input_value()) for label in MINUTES]


def edit_player(page: Page, name: str, club: str | None, weeks: dict[int, str]) -> None:
    open_player(page, name, club)
    offered = page.get_by_role("button", name=re.compile(r"^GW\d+$")).all_inner_texts()
    last = max(int(t[2:]) for t in offered)
    fit = _minutes(page, last) if "full" in weeks.values() else []  # the last week shows his normal minutes
    if fit and fit[0] < 0.5:
        raise WhatIfError(f"Solio does not expect {name} to play in GW{last} either, so it is unclear what \"back\" means")
    for gw, value in sorted(weeks.items()):
        now = _minutes(page, gw)
        wanted = [0.0] if value == "out" else fit
        if all(abs(a - b) < 0.03 for a, b in zip(now, wanted)):
            continue
        for label, number in zip(MINUTES, wanted):
            _set_slider(page, page.get_by_label(label, exact=True).first, number)
        got = float(page.get_by_label(MINUTES[0], exact=True).first.input_value())
        if abs(got - wanted[0]) > 0.02:
            raise WhatIfError(f"could not change the minutes of {name} in GW{gw}")
    page.get_by_role("button", name="Close player details").first.click()
    page.wait_for_timeout(300)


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


def team_strengths(page: Page) -> dict[str, tuple[float, float]]:
    """{code: (goals, goals conceded) against an average opponent} for the selected branch."""
    with page.expect_download(timeout=20000) as download:
        page.get_by_role("button", name="Download team strengths as CSV").click()
    rows = open(download.value.path(), encoding="utf-8-sig").read().split("\n")[1:]
    return {c[0]: (float(c[1]), float(c[2])) for c in (r.strip().split(",") for r in rows) if len(c) == 3}


def edit_team(page: Page, team: str, change: float) -> None:
    strengths = team_strengths(page)
    code = team_code(team) or team.upper()
    if code not in strengths:
        raise WhatIfError(f"unknown team: {team}")
    goals, conceded = strengths[code]
    wanted = (goals * (1 + change), conceded * (1 - change))
    page.get_by_role("button", name=re.compile("^import team strengths", re.I)).click()
    window = page.get_by_role("dialog").last
    window.get_by_role("button", name=re.compile("^apply team strengths$", re.I)).wait_for(timeout=10000)
    window.locator('input[type="file"]').set_input_files({"name": "strength.csv", "mimeType": "text/csv", "buffer": (
        f"Team,Goals,Goals Conceded\n{code},{wanted[0]:.3f},{wanted[1]:.3f}\n").encode()})
    page.wait_for_timeout(1000)
    window.get_by_role("button", name=re.compile("^apply team strengths$", re.I)).click()
    page.wait_for_timeout(1500)
    now = team_strengths(page)
    if any(abs(a - b) > 0.01 for a, b in zip(now[code], wanted)) or \
            any(abs(a - b) > 0.01 for c in strengths if c != code for a, b in zip(now[c], strengths[c])):
        raise WhatIfError(f"could not change the strength of {team}")


def apply_edits(page: Page, node: str, edits: dict[tuple, Any], board: dict[str, int | None] | None = None, last: int = LAST_GW) -> None:
    players: dict[tuple, dict[int, str]] = {}
    for (gw, kind, who, club), value in edits.items():
        if kind == "player":
            players.setdefault((who, club), {})[gw] = value
    _click(page, node)
    for (who, club), weeks in players.items():
        _projections(page, "players")
        edit_player(page, who, club, weeks)
    for (_, kind, team, _), value in edits.items():
        if kind == "team":
            _projections(page, "teams")
            edit_team(page, team, value)
    if board:
        on_board(page, lambda: place(page, board, last))


def on_board(page: Page, do):
    size = page.viewport_size
    try:
        open_board(page)
        return do()
    except BoardError as e:
        raise WhatIfError(str(e)) from e
    finally:
        if size:
            page.set_viewport_size(size)
            page.wait_for_timeout(500)


def branch_name(branch: dict[str, Any]) -> str:
    """What all versions in this branch have in common."""
    first, *others = branch["leaves"]
    return " + ".join(x for x in first if all(x in o for o in others)) or first[0]


def build(page: Page, node: str, tree: dict[str, Any], last: int) -> None:
    """Make the branches after gameweek tree["after"], at or after `node`, and fill in tree["branches"][n]["node"/"name"]."""
    now = read_tree(page)
    while _gw(now["nodes"][node]) != tree["after"]:
        node = _children(now, node)[0]
    made = add_branches(page, node, len(tree["branches"]))
    for branch, info in zip(tree["branches"], made):
        live.step(f"Making the branches: {branch_name(branch)}", new=False)
        branch["node"], branch["name"] = info, read_tree(page)["nodes"][info]["lines"][-1]
        if len(made) > 1:
            set_weight(page, info, branch["weight"])
        if branch["edits"]:
            apply_edits(page, info, branch["edits"], branch.get("board"), last)
    for branch in tree["branches"]:
        if branch["next"]:
            build(page, branch["node"], branch["next"], last)


def wrong_minutes(rows: list[dict[str, str]], what: dict[tuple, Any]) -> list[str]:
    """Compare Solio's expected minutes in a branch with what the branch should have."""
    wrong = []
    for (gw, kind, name, club), value in what.items():
        if kind == "player":
            found = [r for r in rows if r["Name"].casefold() == name.casefold() and (not club or club.casefold() in r["Team"].casefold())]
            minutes = [float(r[f"{gw}_xMins"]) for r in found if r.get(f"{gw}_xMins")]  # empty: no match that week
            if not found:
                wrong.append(f"{name} is not in Solio's file")
            elif minutes and not any(m < 1 if value == "out" else m > 30 for m in minutes):
                wrong.append(f"{name} GW{gw}")
    return wrong


def verify(page: Page, tree: dict[str, Any], leaves: list[dict[str, Any]], last: int) -> None:
    """Read the expected minutes back from every branch, so a scenario is never solved with the wrong players missing."""
    expected = {tuple(leaf["labels"]): leaf["changes"] for leaf in leaves}
    for branch in tree["branches"]:
        if branch["next"]:
            verify(page, branch["next"], leaves, last)
            continue
        live.step(f"Checking the branches: {branch_name(branch)}", new=False)
        _click(page, branch["node"])
        _projections(page, "players")
        page.get_by_placeholder(re.compile("^search", re.I)).last.fill("")  # the file only has the players found by the search
        page.wait_for_timeout(1200)
        with page.expect_download(timeout=30000) as download:
            page.get_by_role("button", name=re.compile("download points projections", re.I)).first.click()
        with open(download.value.path(), encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        wrong = wrong_minutes(rows, expected[tuple(branch["leaves"][0])])
        if len(rows) < 100 or wrong:
            raise WhatIfError(f"the branch \"{' + '.join(branch['leaves'][0])}\" is not as asked for: {', '.join(wrong) or 'no players'}")
        if branch.get("board") and (wrong := on_board(page, lambda: misplaced(page, branch["board"], last))):
            raise WhatIfError(f"the branch \"{' + '.join(branch['leaves'][0])}\" is not as asked for: {', '.join(wrong)}")


# ---------------------------------------------------------------- putting the plan back

STOPPED = 3  # exit code
FULL = 19  # Solio's longest plan


def whole_plan(page: Page) -> dict[str, Any]:
    """The plan tree with all its gameweeks: a shorter horizon hides the later ones, and branches there as well."""
    set_horizon(page, FULL)
    page.wait_for_timeout(2500)
    return read_tree(page)


def save_state(page: Page) -> None:
    """Remember the whole plan for clean_up(). Raises WhatIfError if it already has branches."""
    tree = whole_plan(page)
    first_plan_node(tree)
    _write_state(shape(tree) | {"made": []})


def _write_state(state: dict[str, Any]) -> None:
    temp = STATE_FILE.with_suffix(".tmp")  # never a half-written file: clean_up() needs it
    temp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(temp, STATE_FILE)


def _remember(branches: list[str]) -> None:
    """Write down which branches this run made, so that clean_up() never removes one that the user made."""
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        state["made"] = sorted({*state["made"], *branches})
        _write_state(state)


def _below(tree: dict[str, Any], tops: set[str], stop: set[str] = frozenset()) -> set[str]:
    """These nodes and everything after them, but not `stop` and what comes after those."""
    found, todo = set(stop), list(tops)
    while todo:
        node = todo.pop()
        if node not in found:
            found.add(node)
            todo += _children(tree, node)
    return found - stop


def _without_others(tree: dict[str, Any], keep: set[str]) -> dict[str, Any]:
    """The shape of the plan when everything that is not in `keep` is left out, and the ends are joined."""
    edges = []
    for a in keep & set(tree["nodes"]):
        todo = _children(tree, a)
        while todo:
            b = todo.pop()
            if b in keep:
                edges.append([a, b])
            else:
                todo += _children(tree, b)
    return {"nodes": sorted(keep & set(tree["nodes"])), "edges": sorted(edges)}


def weeks_added(tree: dict[str, Any], keep: set[str]) -> int:
    """How many gameweeks the plan is longer than when it was saved."""
    last = [_gw(n) or 0 for i, n in tree["nodes"].items() if i in keep]
    return max(0, max(_gw(n) or 0 for n in tree["nodes"].values()) - max(last)) if any(last) else 0


@live.no_stop()
def clean_up(page: Page) -> None:
    """Remove the branches that a run made, and check that the plan is the same. Never removes the old plan or a branch that the user made since."""
    from .minutes import reset_minutes  # here, because minutes uses this module
    reset_minutes(page)
    if not STATE_FILE.exists():
        return
    old = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    made = set(old.pop("made", []))
    keep = set(old["nodes"])
    page.reload(wait_until="domcontentloaded")  # drafts disappear
    page.locator(".react-flow__node-planNode").first.wait_for(timeout=60000)
    page.wait_for_timeout(3000)
    open_optimise_tab(page)
    full = whole_plan(page)
    # Solio deletes only the start of a branch and hangs its gameweeks on the plan, so those must be known before the first one is deleted.
    # A new branch is put in the middle of the plan, so the user's own gameweeks (and branches made there) can come after ours: stop at those.
    made = _below(full, made - keep, keep)
    _remember(list(made))
    longer = weeks_added(full, keep)
    if longer:  # a deadline has passed since
        set_horizon(page, int(re.search(r"\d+", page.get_by_role("button", name=re.compile(r"^\d+ GWs?$")).first.inner_text()).group()) - longer)
        page.wait_for_timeout(1500)
    for _ in range(200):
        tree = read_tree(page)
        now = shape(tree)
        if not keep <= set(now["nodes"]):
            raise WhatIfError("PART OF YOUR OWN PLAN IS MISSING in Solio after removing the branches; use Undo there or tell me to look")
        ours = [i for i in now["nodes"] if i in made and i not in keep]
        if not ours:
            break
        inside = _below(tree, {b for i in ours for b in _children(tree, i)})
        top = next((i for i in ours if i not in inside), ours[0])  # the branches inside it go with it
        _click(page, top)
        page.get_by_role("button", name=re.compile("^delete$", re.I)).first.click()
        page.wait_for_timeout(900)
        window = page.get_by_role("alertdialog").or_(page.get_by_role("dialog"))
        if window.count() and window.last.get_by_role("button", name=re.compile("delete|confirm", re.I)).count():
            window.last.get_by_role("button", name=re.compile("delete|confirm", re.I)).last.click()
            page.wait_for_timeout(900)
        if top in read_tree(page)["nodes"]:
            raise WhatIfError("Solio did not remove a branch")
    page.wait_for_timeout(1500)  # let Solio save
    page.reload(wait_until="domcontentloaded")
    page.locator(".react-flow__node-planNode").first.wait_for(timeout=60000)
    page.wait_for_timeout(3000)
    open_optimise_tab(page)
    set_horizon(page, FULL - longer)
    page.wait_for_timeout(2500)
    left = shape(read_tree(page))
    if _without_others(left, keep) != old:
        raise WhatIfError("the plan in Solio is not the same as before")
    STATE_FILE.unlink()
    print("The branches are removed and your plan in Solio is as it was." + (" Something you added there yourself is still there." if set(left["nodes"]) - keep else ""))


# ---------------------------------------------------------------- solving

PLANS_JS = r"""
() => Object.fromEntries([...document.querySelectorAll('.react-flow__node-planNode')].map(n => {
  const transfers = []; let out = null;
  for (const s of n.querySelectorAll('span.truncate')) {
    const name = s.innerText.trim();
    if (!name) continue;
    if (s.classList.contains('text-faint-foreground')) out = name;
    else if (out) { transfers.push([out, name]); out = null; }
  }
  return [n.dataset.id, transfers];
}))
"""


def solve(page: Page, first: str, settings: dict[str, Any]) -> None:
    _click(page, first)
    apply_settings(page, settings)
    _click(page, first)
    page.get_by_role("tab", name="OPTIMISE").click()
    page.wait_for_timeout(1000)
    click_optimise(page)
    wait_for_completion(page, int(settings.get("timeout", 600)) * 2)
    page.wait_for_timeout(2000)


def read_result(page: Page, first: str, tree: dict[str, Any]) -> tuple[list, list[dict[str, Any]]]:
    """(transfers now, [{"labels", "points", "moves": [[gameweek, out, in], ...]}])."""
    now, plans = read_tree(page), page.evaluate(PLANS_JS)
    if not any(re.fullmatch(r"#\d+", x) for x in now["nodes"][first]["lines"]):
        raise SolveError("the solver's plan is not shown in the tree")

    def walk(node: str, branches: dict[str, Any] | None, moves: list) -> list[dict[str, Any]]:
        while True:
            info = now["nodes"].get(node)
            if not info:
                raise SolveError("a branch is missing in the solver's plan")
            if info["kind"] == "evaluationNode":
                at = info["lines"].index("pts") if "pts" in info["lines"] else 0  # "A1", "773.6", "pts", ...
                points = re.fullmatch(r"\d+(\.\d+)?", info["lines"][at - 1]) if at else None
                return [{"points": float(points.group()) if points else None, "moves": moves}]
            gw = _gw(info)
            moves = moves + [[gw, *t] for t in plans.get(node, [])]
            if branches and gw == branches["after"]:
                found = []
                for b in branches["branches"]:
                    for leaf in walk(b["node"], b["next"], moves):
                        found.append(leaf | {"labels": leaf.get("labels") or b["leaves"][0]})
                return found
            node = _children(now, node)[0]

    return plans.get(first, []), walk(first, tree, [])


def _with_chance(uncertainty: dict[str, Any], option: int, chance: float) -> dict[str, Any]:
    rest = sum(o["chance"] for n, o in enumerate(uncertainty["options"]) if n != option)
    return uncertainty | {"options": [o | {"chance": chance if n == option else o["chance"] / rest * (1 - chance)}
                                      for n, o in enumerate(uncertainty["options"])]}


def set_weights(page: Page, tree: dict[str, Any], new: dict[str, Any]) -> None:
    for branch, other in zip(tree["branches"], new["branches"]):
        if len(tree["branches"]) > 1 and abs(branch["weight"] - other["weight"]) > 0.004:
            set_weight(page, branch["node"], other["weight"])
            branch["weight"] = other["weight"]
        if branch["next"]:
            set_weights(page, branch["next"], other["next"])


def run(page: Page, uncertainties: list[dict[str, Any]], settings: dict[str, Any], checks: bool, limit: int,
        players: list[dict[str, Any]] | None = None, best: int = 0) -> dict[str, Any]:
    """players: other minutes in the coming gameweek, for all branches. best: solve only this many combinations, see reduce()."""
    from . import minutes  # here, because minutes uses this module
    started, players = time.time(), players or []
    live.begin(5 + checks + (1 + checks if players else 0))
    live.step("Checking your plan")
    clean_up(page)  # left over from an interrupted run
    open_optimise_tab(page)
    set_horizon(page, int(settings.get("horizon_weeks") or 12))
    page.wait_for_timeout(1500)
    old = read_tree(page)
    first = first_plan_node(old)
    gw, end = _gw(old["nodes"][first]), max(_gw(n) or 0 for n in old["nodes"].values())
    uncertainties = [within(u, gw + 1, end) for u in uncertainties]
    leaves = every = combine(uncertainties, gw + 1, end)
    if best:
        leaves = reduce(every, best)
        print(f"{len(every)} combinations, solved as {len(leaves)}.")
    if len(leaves) > limit:
        raise WhatIfError(f"{len(leaves)} branches is more than the maximum of {limit}")
    show(uncertainties, leaves)
    print(f"\nTransfers for GW{gw} are the same in every branch.")
    tree = make_tree(leaves, gw, end)
    base = minutes._coming_base(page)
    before = minutes.usual_minutes(page, base, players, gw) if players else []
    save_state(page)  # from here on something can change in Solio
    open_optimise_tab(page)
    set_horizon(page, int(settings.get("horizon_weeks") or 12))
    page.wait_for_timeout(1500)

    try:
        print("Making the branches...")
        live.step("Making the branches")
        build(page, first, tree, end)
        live.step("Checking the branches")
        verify(page, tree, leaves, end)
        extra_data = {}
        if players:
            if checks:  # the same branches with Solio's own minutes, to see what the other minutes change
                live.step("Solving with the normal minutes")
                solve(page, first, settings)
                extra_data["normal"] = {"now": read_result(page, first, tree)[0], "projected": minutes.projected(before, gw)}
                minutes._reload(page)  # without that draft
            live.step("Changing the minutes")
            rows = minutes.change_minutes(page, base, players, gw)
            extra_data |= {"players": minutes.for_file(players), "projected": minutes.projected(rows, gw)}
        built = time.time() - started
        live.step("Solving: looking for the best plan")
        solve(page, first, settings)
        now, plans = read_result(page, first, tree)
        solved = time.time() - started - built
        live.step("Solved. This is the plan", new=False)
        live.look(page)
        for plan in plans:
            plan["chance"] = next(leaf["chance"] for leaf in leaves if leaf["labels"] == plan["labels"])
        data = {"created": datetime.now().isoformat(timespec="seconds"), "gameweek": gw, "last": end, "scenarios": [u["text"] for u in uncertainties] + [f"{minutes.describe(p)} GW{gw}" for p in players],
                "now": now, "branches": plans, "combinations": len(every), "checks": [], "seconds": {"build": round(built), "solve": round(solved)}} | extra_data
        extra = _checks(uncertainties) if checks else []
        for i, (n, option, chance) in enumerate(extra, 1):
            live.step(f"Would it change if this were certain? ({i} of {len(extra)}) {uncertainties[n]['options'][option]['label']}", new=i == 1)
            data["checks"] += _check(page, first, tree, uncertainties, (n, option, chance), settings, now, gw, end)
        data["seconds"]["total"] = round(time.time() - started)
        return data
    except Exception:
        _screenshot(page, "whatif_error")
        raise
    finally:
        live.finish("Removing the branches and putting your plan back")
        clean_up(page)


def _checks(uncertainties: list[dict[str, Any]]) -> list[tuple[int, int, float]]:
    """Would today's move change if we were sure? For return weeks only the first and the last one."""
    out = []
    for n, u in enumerate(uncertainties):
        last = len(u["options"]) - 1
        out += [(n, o, 0.99) for o in ((0, last) if u["options"][0]["kind"] in ("back", "fixture") else (last,))]
    return out


def _check(page, first, tree, uncertainties, what, settings, now, gw, end) -> list[dict[str, Any]]:
    n, option, chance = what
    chosen, out = uncertainties[n]["options"][option], []
    while True:
        page.reload(wait_until="domcontentloaded")  # without the previous draft
        page.locator(".react-flow__node-planNode").first.wait_for(timeout=60000)
        page.wait_for_timeout(3000)
        open_optimise_tab(page)
        changed = [_with_chance(u, option, chance) if i == n else u for i, u in enumerate(uncertainties)]
        set_weights(page, tree, make_tree(combine(changed, gw + 1, end), gw, end))
        solve(page, first, settings)
        moves = read_result(page, first, tree)[0]
        same = sorted(moves) == sorted(now)
        print(f"  If \"{chosen['label']}\" were {chance:.0%} likely: {move_text(moves)}" + ("  (the same)" if same else "  (CHANGES)"))
        out.append({"label": chosen["label"], "chance": chance, "now": moves, "same": same})
        if same or chance < 0.99 or chosen["chance"] >= 0.45:
            return out
        chance = min(0.9, round(chosen["chance"] * 2, 2))  # it matters: is twice as likely already enough?


# ---------------------------------------------------------------- command

def move_text(moves: list) -> str:
    return ", ".join(f"{o} → {i}" for o, i in moves) or "roll"


def coming_gw() -> int:
    """The coming gameweek in the newest saved projections; run() checks it. 0 = not known."""
    file = max(OUTPUT_DIR.glob("projections_2*.csv"), default=None)
    if not file:
        return 0
    with open(file, encoding="utf-8-sig", newline="") as f:
        return min((int(k[:-4]) for k in next(csv.reader(f)) if re.fullmatch(r"\d+_Pts", k)), default=0)


def split(texts: list[str], players: list[tuple[str, str]] | None, gw: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(uncertainties for branches, other minutes in the coming gameweek `gw`)."""
    from . import minutes  # here, because minutes uses this module
    later, now = [], []
    for text in texts:
        weeks = re.findall(WEEK, text, re.I)
        other = re.search(rf"\b(?:moves?|{VERBS['back']}|{VERBS['weaker']}|{VERBS['stronger']})\b", text, re.I) or re.search(r"\d\s*(?:-|\u2013|to)\s*(?:GW\s*)?\d", text, re.I)
        if gw and weeks == [str(gw)] and not other:
            now.append(text)
            continue
        if not weeks and not other:
            try:
                p = minutes.parse(text)
            except WhatIfError:
                pass
            else:
                raise WhatIfError(f"add the gameweek, like \"{minutes.describe(p)} GW{gw or 18}\"")
        later.append(parse(tidy(text, players)))
    return later, minutes.parse_all(now, players)


def show(uncertainties: list[dict[str, Any]], leaves: list[dict[str, Any]]) -> None:
    for u in uncertainties:
        print(f"Scenario: {u['text']}")
    print(f"\n{len(leaves)} branches:")
    for leaf in leaves:
        print(f"  {leaf['chance']:6.1%}  " + " + ".join(leaf["labels"]))


def main() -> int:
    load_dotenv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenarios", nargs="*", help="uncertainties, see above")
    ap.add_argument("--live", action="store_true", help="save what the hidden browser shows in output/live.jpg while output/live.watch is being touched")
    ap.add_argument("--show", action="store_true", help="only show the branches, don't open Solio")
    ap.add_argument("--from", type=int, default=0, dest="gw", metavar="gw", help="the coming gameweek (default: from the last saved projections)")
    ap.add_argument("--no-checks", action="store_true", help="don't check whether other percentages change the move (faster)")
    ap.add_argument("--max", type=int, default=MAX_BRANCHES, help=f"maximum number of branches (default {MAX_BRANCHES})")
    ap.add_argument("--best", type=int, default=0, metavar="n", help="only for matches that may move: solve the n combinations that represent all of them best "
                    "(without checks), and save them as output/branched_<time>.json")
    ap.add_argument("--weeks", type=int, default=0, metavar="n", help="plan this many gameweeks (2-19) instead of horizon_weeks in solver_settings.yaml; "
                    "together with --best the result is saved as output/long_<time>.json")
    ap.add_argument("--clean", action="store_true", help="only remove branches left by an interrupted run")
    args = ap.parse_args()
    try:
        coming = args.gw or coming_gw()
        uncertainties, players = split(args.scenarios, saved_players(), coming)
        if not uncertainties and not players and not args.clean:
            ap.error("give at least one uncertainty")
        if args.weeks and not 2 <= args.weeks <= FULL:
            raise WhatIfError(f"--weeks is a number from 2 to {FULL}")
        settings = load_solver_settings(verbose=False) | ({"horizon_weeks": args.weeks} if args.weeks else {})
        if args.best and (args.best < 2 or players or any(u["options"][0]["kind"] != "fixture" for u in uncertainties)):
            raise WhatIfError("--best needs 2 or more, and is only for matches that may move")
        if args.show:
            from .minutes import describe  # here, because minutes uses this module
            for p in players:
                print(f"Minutes: {describe(p, club=True)} GW{coming}")
            if not uncertainties:
                return 0
            last = min(LAST_GW, args.gw + int(settings.get("horizon_weeks") or 12) - 1) if args.gw else LAST_GW
            uncertainties = [within(u, args.gw + 1, last) for u in uncertainties]
            leaves = combine(uncertainties, args.gw + 1, LAST_GW)
            leaves = reduce(leaves, args.best) if args.best else leaves
            if len(leaves) > args.max:
                raise WhatIfError(f"{len(leaves)} branches is more than the maximum of {args.max}")
            show(uncertainties, leaves)
            return 0
        if players and not uncertainties:
            raise WhatIfError("nothing here is about a later gameweek, so branches are not needed: use solio-minutes")
    except (WhatIfError, SettingsError) as e:
        print(f"ERROR: {e}")
        return 2

    playwright, context = create_browser_context(headless=True, sharp=args.live)
    page = context.pages[0] if context.pages else context.new_page()
    try:
        open_solio(page)
        if args.live:
            live.start(page)
        if args.clean:
            clean_up(page)
            return 0
        data = run(page, uncertainties, settings, not (args.no_checks or args.best), args.max, players, args.best)
    except live.Stopped:
        clean_up(page)  # does nothing if that is already done
        print("\nStopped.")
        return STOPPED
    except WhatIfError as e:
        print(f"\nERROR: {e}")
        return 2
    except Exception as e:
        print(f"\nERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        live.stop()
        context.close()
        playwright.stop()
    kind = "whatif" if not args.best else "long" if args.weeks else "branched"
    file = OUTPUT_DIR / f"{kind}_{datetime.now():%Y%m%d_%H%M%S}.json"
    file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nGW{data['gameweek']} now: {move_text(data['now'])}" + (
        f"  (with Solio's own minutes: {move_text(data['normal']['now'])})" if "normal" in data else "") + "\n")
    for b in data["branches"]:
        print(f"{b['chance']:6.1%}  {' + '.join(b['labels'])}  ({b['points']} pts)")
        for gw, out, into in b["moves"]:
            print(f"          GW{gw} {out} → {into}")
    print(f"\nSaved: {file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
