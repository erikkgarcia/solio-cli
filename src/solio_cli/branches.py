"""Combinations of uncertainties, and the tree of branches they need. No browser here; edits.py makes the branches in Solio."""

import math
from itertools import product
from typing import Any

from .scenarios import WhatIfError

SMALL = 0.045  # a gameweek less likely than this is left out when there are more than two possibilities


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


def branch_name(branch: dict[str, Any]) -> str:
    """What all versions in this branch have in common."""
    first, *others = branch["leaves"]
    return " + ".join(x for x in first if all(x in o for o in others)) or first[0]


def with_chance(uncertainty: dict[str, Any], option: int, chance: float) -> dict[str, Any]:
    rest = sum(o["chance"] for n, o in enumerate(uncertainty["options"]) if n != option)
    return uncertainty | {"options": [o | {"chance": chance if n == option else o["chance"] / rest * (1 - chance)}
                                      for n, o in enumerate(uncertainty["options"])]}


def which_checks(uncertainties: list[dict[str, Any]]) -> list[tuple[int, int, float]]:
    """Would today's move change if we were sure? For return weeks only the first and the last one."""
    out = []
    for n, u in enumerate(uncertainties):
        last = len(u["options"]) - 1
        out += [(n, o, 0.99) for o in ((0, last) if u["options"][0]["kind"] in ("back", "fixture") else (last,))]
    return out
