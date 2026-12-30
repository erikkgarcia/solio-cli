"""`solio-cost`: how many points does it cost to insist on keeping someone, or on never buying someone?

  solio-cost "keep Haaland"                    # also "don't sell Haaland"
  solio-cost "avoid Saka"                      # also "never buy Saka", "without Saka"
  solio-cost "keep Haaland" "avoid Saka"       # each on its own, and all together
  solio-cost --show "..."                      # only show how it is understood

Solves the plan freely, and again with the player locked or banned in Solio from the coming gameweek to the end of the plan. The cost is the
difference in points. If the free plan already does what you want, it costs nothing and is not solved again.

"keep" is for players in your team and "avoid" for players who are not: locking someone else would mean buying him now, and banning someone
you have would mean selling him now.

The locks are saved in the Solio account while this runs and removed afterwards. output/cost_state.json exists until that is done, so the next
run of any command removes them after an interruption. If you locked or banned players in Solio yourself, nothing is done.

Result: output/cost_<time>.json = {"created", "gameweek", "last", "free": {"now": [[out, in]], "points", "moves": [[gameweek, out, in]]},
"limits": [{"what": "keep" or "avoid", "name", "club", "text", "cost", "same": the free plan already does this, "plan": like "free"}],
"together": {"cost", "same", "plan"} or null with one player}. The cost can be just below zero: Solio's best plan is not always exactly the best.
"""

import argparse
import json
import re
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any

from dotenv import load_dotenv
from playwright.sync_api import Page

from . import live
from .base_team import open_editor, read_editor
from .browser import browser_page
from .cleanup import clean_up, remove_limits, save_limits
from .config import OUTPUT_DIR
from .limits import count_limits, set_limits
from .login import open_solio
from .plan import first_plan_node, move_text, read_result, read_tree, reload, solve, week_of
from .scenarios import WhatIfError, find_player, fold, saved_players
from .settings import SettingsError, load_solver_settings
from .solve import _screenshot, open_optimise_tab, set_horizon

MOST = 5
TIE = 1.0  # points; Solio's best plan can be this far from the real best (another move was once 0.3 ahead of it)

WORDS = {"keep": r"keep|lock|hold|(?:don'?t|do not|never) sell", "avoid": r"avoid|ban|without|(?:don'?t|do not|never) (?:buy|get)|no"}


# ---------------------------------------------------------------- text -> limits (no browser)

def parse(text: str, players: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    """{"what": "keep" or "avoid", "name", "club": only if it was needed or given}."""
    s = " ".join(text.replace("’", "'").split())
    for what, words in WORDS.items():
        if m := re.fullmatch(rf"(?:{words})\s+(.+)", s, re.I):
            if re.search(r"\bGW\s*\d|%", m[1], re.I):
                raise WhatIfError(f"this is for the whole plan, so leave out gameweeks and percentages in \"{text}\"")
            who = find_player(m[1], players)
            club = re.fullmatch(r"(.+?)\s*\(([^)]+)\)", who)
            return {"what": what, "name": club[1] if club else who, "club": club[2] if club else None}
    raise WhatIfError(f"not understood: write it like \"keep Haaland\" or \"avoid Saka\", not \"{text}\"")


def parse_all(texts: list[str], players: list[tuple[str, str]] | None = None) -> list[dict[str, Any]]:
    out = [parse(t, players) for t in texts]
    if len(out) > MOST:
        raise WhatIfError(f"use at most {MOST} players")
    if len({(fold(x["name"]), x["club"]) for x in out}) < len(out):
        raise WhatIfError("use one line per player")
    return out


def describe(limit: dict[str, Any], club: bool = False) -> str:
    return f"{limit['what']} {limit['name']}" + (f" ({limit['club']})" if club and limit["club"] else "")


# ---------------------------------------------------------------- which plans must be solved

def unique(name: str, players: list[tuple[str, str]] | None) -> bool:
    """Solio's plan and squad only show names, so for a shared name they don't say who it is."""
    return sum(fold(n) == fold(name) for n, _ in players or []) == 1


def check_squad(limits: list[dict[str, Any]], squad: list[str], players: list[tuple[str, str]] | None) -> None:
    mine = {fold(n) for n in squad}
    for x in limits:
        if not unique(x["name"], players):
            continue
        if x["what"] == "keep" and fold(x["name"]) not in mine:
            raise WhatIfError(f"{x['name']} is not in your team, so you can't keep him")
        if x["what"] == "avoid" and fold(x["name"]) in mine:
            raise WhatIfError(f"{x['name']} is in your team, so avoiding him would mean selling him now")


def respects(plan: dict[str, Any], limit: dict[str, Any]) -> bool:
    """Does the plan do this already? For "keep" the player is in the team at the start, for "avoid" he isn't."""
    side = 1 if limit["what"] == "keep" else 2
    return all(fold(move[side]) != fold(limit["name"]) for move in plan["moves"])


def compare(limits: list[dict[str, Any]], players: list[tuple[str, str]] | None, solved: Callable[[list[dict[str, Any]]], dict[str, Any]]) -> dict[str, Any]:
    """solved(limits) returns the best plan with those limits. A plan that was made with fewer limits and respects them all is the best one too."""
    known: list[tuple[list[int], dict[str, Any]]] = []

    def best(which: list[int]) -> dict[str, Any]:
        for used, plan in known:
            if set(used) <= set(which) and all(i in used or unique(limits[i]["name"], players) and respects(plan, limits[i]) for i in which):
                return plan
        plan = solved([limits[i] for i in which])
        if wrong := next((limits[i] for i in which if unique(limits[i]["name"], players) and not respects(plan, limits[i])), None):
            raise WhatIfError(f"Solio's plan does not {describe(wrong)}, so the cost is not known")
        known.append((which, plan))
        return plan

    free = best([])

    def cost(which: list[int]) -> dict[str, Any]:
        plan = best(which)
        return {"cost": round(free["points"] - plan["points"], 1), "same": plan is free, "plan": plan}

    each = [x | {"text": describe(x)} | cost([i]) for i, x in enumerate(limits)]
    return {"free": free, "limits": each, "together": cost(list(range(len(limits)))) if len(limits) > 1 else None}


def cost_text(result: dict[str, Any]) -> str:
    if result["same"]:
        return "costs nothing: the best plan already does this"
    if result["cost"] < TIE:
        return "costs about nothing (less than 1 point)"
    return f"costs {result['cost']:.1f} points"


# ---------------------------------------------------------------- the page

def read_squad(page: Page) -> list[str]:
    """Your 15 players in Solio's base team. Changes nothing."""
    open_editor(page)
    names = [s["name"] for s in read_editor(page)["slots"]]
    reload(page)
    return names


def run(page: Page, limits: list[dict[str, Any]], settings: dict[str, Any], players: list[tuple[str, str]] | None) -> dict[str, Any]:
    live.begin(3 + len(limits) + (len(limits) > 1))
    live.step("Checking your plan")
    clean_up(page)  # left over from an interrupted run
    squad = read_squad(page)
    check_squad(limits, squad, players)
    set_horizon(page, int(settings.get("horizon_weeks") or 12))
    page.wait_for_timeout(1500)
    nodes = read_tree(page)["nodes"]
    first = first_plan_node(read_tree(page))
    gw, last = week_of(nodes[first]), max(week_of(n) or 0 for n in nodes.values())
    if any(count_limits(page)):
        raise WhatIfError("you locked or banned players in Solio yourself (Optimise -> Constraints), so nothing was done")

    def solved(which: list[dict[str, Any]]) -> dict[str, Any]:
        text = " and ".join(describe(x) for x in which)
        print(f"\n{text[0].upper() + text[1:] if text else 'The best plan'}:")
        live.step(f"Solving: {text or 'the best plan'}")
        if which:
            reload(page)  # without the previous draft
            save_limits(which)  # from here on something can change in Solio
            wanted = tuple(sum(x["what"] == what for x in which) for what in ("keep", "avoid"))
            if set_limits(page, which, True) != wanted:
                raise WhatIfError("Solio did not lock and ban the right players")
        solve(page, first, settings)
        now, plans = read_result(page, first, None)
        live.look(page)
        if plans[0]["points"] is None:
            raise WhatIfError("Solio's plan has no points")
        remove_limits(page)
        return {"now": now, "points": plans[0]["points"], "moves": plans[0]["moves"]}

    try:
        result = compare(limits, players, solved)
    except Exception:
        _screenshot(page, "cost_error")
        raise
    finally:
        live.finish("Removing the locks")
        remove_limits(page)
    return {"created": datetime.now().isoformat(timespec="seconds"), "gameweek": gw, "last": last} | result


def report(data: dict[str, Any]) -> str:
    def plan_lines(plan: dict[str, Any]) -> list[str]:
        return [f"    GW{data['gameweek']} now: {move_text(plan['now'])}"] + [f"    GW{g} {out} → {into}" for g, out, into in plan["moves"] if g != data["gameweek"]]

    lines = [f"Best plan GW{data['gameweek']}–{data['last']}: {data['free']['points']} pts", *plan_lines(data["free"])]
    results = data["limits"] + ([data["together"] | {"text": "all together"}] if data["together"] else [])
    for r in results:
        lines += ["", f"{r['text'][0].upper()}{r['text'][1:]}: {cost_text(r)}"]
        if not r["same"]:
            lines += [f"    {r['plan']['points']} pts", *plan_lines(r["plan"])]
    return "\n".join(lines)


def main() -> int:
    load_dotenv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("players", nargs="*", help="who to keep or avoid, see above")
    ap.add_argument("--show", action="store_true", help="only show how it is understood, don't open Solio")
    ap.add_argument("--clean", action="store_true", help="only remove what an interrupted run left")
    ap.add_argument("--live", action="store_true", help="save what the hidden browser shows in output/live.jpg while output/live.watch is being touched")
    args = ap.parse_args()
    try:
        players = saved_players()
        limits = parse_all(args.players, players)
        if not limits and not args.clean:
            ap.error("give at least one player")
        settings = load_solver_settings(verbose=False)
    except (WhatIfError, SettingsError) as e:
        print(f"ERROR: {e}")
        return 2
    if args.show:
        print("\n".join(describe(x, club=True) for x in limits))
        return 0
    with browser_page(sharp=args.live) as page:
        try:
            open_solio(page)
            if args.live:
                live.start(page)
            if args.clean:
                clean_up(page)
                return 0
            data = run(page, limits, settings, players)
        except live.Stopped:
            clean_up(page)  # does nothing if that is already done
            print("\nStopped.")
            return live.STOPPED
        except WhatIfError as e:
            print(f"\nERROR: {e}")
            return 2
        except Exception as e:
            print(f"\nERROR: {type(e).__name__}: {e}")
            return 1
        finally:
            live.stop()
    file = OUTPUT_DIR / f"cost_{datetime.now():%Y%m%d_%H%M%S}.json"
    file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{report(data)}\n\nSaved: {file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
