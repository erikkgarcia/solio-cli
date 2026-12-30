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
import json
import re
import sys
import time
from datetime import datetime
from typing import Any

from dotenv import load_dotenv
from playwright.sync_api import Page

from . import live, minutes
from .branches import combine, make_tree, reduce, which_checks, with_chance, within
from .browser import browser_page
from .cleanup import clean_up, save_state
from .config import OUTPUT_DIR
from .edits import build, set_weights, verify
from .login import open_solio
from .plan import FULL, coming_base, first_plan_node, move_text, read_result, read_tree, reload, solve, week_of
from .scenarios import LAST_GW, VERBS, WEEK, WhatIfError, coming_gw, parse, saved_players, tidy
from .settings import SettingsError, load_solver_settings
from .solve import _screenshot, open_optimise_tab, set_horizon

MAX_BRANCHES = 16


def split(texts: list[str], players: list[tuple[str, str]] | None, gw: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(uncertainties for branches, other minutes in the coming gameweek `gw`)."""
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


def run(page: Page, uncertainties: list[dict[str, Any]], settings: dict[str, Any], checks: bool, limit: int,
        players: list[dict[str, Any]] | None = None, best: int = 0) -> dict[str, Any]:
    """players: other minutes in the coming gameweek, for all branches. best: solve only this many combinations, see reduce()."""
    started, players = time.time(), players or []
    live.begin(5 + checks + (1 + checks if players else 0))
    live.step("Checking your plan")
    clean_up(page)  # left over from an interrupted run
    open_optimise_tab(page)
    set_horizon(page, int(settings.get("horizon_weeks") or 12))
    page.wait_for_timeout(1500)
    old = read_tree(page)
    first = first_plan_node(old)
    gw, end = week_of(old["nodes"][first]), max(week_of(n) or 0 for n in old["nodes"].values())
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
    base = coming_base(page)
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
                reload(page)  # without that draft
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
        extra = which_checks(uncertainties) if checks else []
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


def _check(page, first, tree, uncertainties, what, settings, now, gw, end) -> list[dict[str, Any]]:
    n, option, chance = what
    chosen, out = uncertainties[n]["options"][option], []
    while True:
        reload(page)  # without the previous draft
        changed = [with_chance(u, option, chance) if i == n else u for i, u in enumerate(uncertainties)]
        set_weights(page, tree, make_tree(combine(changed, gw + 1, end), gw, end))
        solve(page, first, settings)
        moves = read_result(page, first, tree)[0]
        same = sorted(moves) == sorted(now)
        print(f"  If \"{chosen['label']}\" were {chance:.0%} likely: {move_text(moves)}" + ("  (the same)" if same else "  (CHANGES)"))
        out.append({"label": chosen["label"], "chance": chance, "now": moves, "same": same})
        if same or chance < 0.99 or chosen["chance"] >= 0.45:
            return out
        chance = min(0.9, round(chosen["chance"] * 2, 2))  # it matters: is twice as likely already enough?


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
            for p in players:
                print(f"Minutes: {minutes.describe(p, club=True)} GW{coming}")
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

    with browser_page(sharp=args.live) as page:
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
            return live.STOPPED
        except WhatIfError as e:
            print(f"\nERROR: {e}")
            return 2
        except Exception as e:
            print(f"\nERROR: {type(e).__name__}: {e}")
            return 1
        finally:
            live.stop()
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
