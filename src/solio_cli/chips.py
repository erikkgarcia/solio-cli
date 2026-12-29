"""`solio-chips`: let Solio make and solve several chip plans, and save how they compare.

Uses Solio's own "Auto generate" for chip plans. Everything is a draft: nothing is saved in the account.

With --fixtures, matches that may move are taken into account:
  solio-chips --fixtures "FUL-LIV or IPS-CRY moves from GW30" --fixtures "EVE-TOT or MCI-MUN moves from GW30"
There are often too many combinations, so the --versions that represent them best are solved, one at a time. (Solio can make chip plans across
branches, but with three branches it was not done after 25 minutes.) The moved matches are saved in the account while this runs and put back
afterwards, like `solio-whatif` does. "plans" is then the likeliest version, and "versions" has all: [{"chance", "labels", "where", "plans"}].
With --compare, your own chip plans are solved instead, with the transfers of every week:
  solio-chips --compare "WC32 BB34 TC35 FH29" --compare "WC21 FH24 TC25 BB35" --match "FUL-LIV GW25" --match "MCI-MUN GW35"
--match puts a match that may move in one gameweek (the others stay where Solio has them). Result: output/compare_<time>.json = {"created",
"gameweek", "last", "where", "plans": [{"chips", "points", "weeks": {"19": {"moves": [[out, in]], "chip": "WC" or null, "new": players changed by it, "points"}}}]}

Result: output/chips_<time>.json = {"created", "gameweeks", "plans": [{"chips": [["BB", 25], ...], "points", "risk"}]}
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

from .base_team import CHIPS, BaseTeamError, chip_plan_button
from .browser import create_browser_context
from .config import OUTPUT_DIR
from . import live
from .login import open_solio
from .main import _alert
from .settings import SettingsError, load_solver_settings
from .fixtures import place
from .whatif import (PLANS_JS, STOPPED, WhatIfError, _click, _gw, add_branches, clean_up, combine, first_plan_node, on_board, parse, read_tree, reduce,
                     save_state, tidy, within)
from .solve import EXTRACT_JS, SolveError, _screenshot, apply_settings, open_optimise_tab

ROWS_JS = r"""
() => { const out = []; let drafts = false;
  for (const tr of document.querySelectorAll('tr')) {
    const cells = [...tr.querySelectorAll('td,th')].map(c => c.innerText.trim().replace(/\n+/g, ' / '));
    if (/DRAFTS FROM THE SOLVER/i.test(cells.join(' '))) { drafts = true; continue; }
    if (!drafts) continue;
    if (cells.length < 9 || !/^#\d+/.test(cells[1])) break;
    out.push(cells);
  }
  return out; }
"""


def parse_rows(rows: list[list[str]]) -> list[dict[str, Any]]:
    """Rows of the PLANS table -> plans, best first."""
    plans = []
    for cells in rows:
        chips = [[c, int(gw)] for c, weeks in re.findall(r"\b(WC|FH|BB|TC)(\d+(?:,\d+)*)", cells[5]) for gw in weeks.split(",")]
        points = re.search(r"\d+(\.\d+)?", cells[3])
        if chips and points:
            plans.append({"chips": sorted(chips, key=lambda c: c[1]), "points": float(points.group()), "risk": cells[4],
                          "gameweeks": cells[2]})
    return sorted(plans, key=lambda p: -p["points"])


def _chip_window(page: Page):
    """Solio's window with the gameweeks for each chip, with none selected."""
    page.get_by_role("button", name=re.compile("^customise$", re.I)).click()
    window = page.get_by_role("dialog").last
    window.get_by_text(re.compile("eligible gameweeks", re.I)).wait_for(timeout=10000)
    nones = window.get_by_role("button", name=re.compile("^none$", re.I))
    if nones.count() != len(CHIPS):
        raise BaseTeamError("Solio's chip window looks different than expected")
    for i in range(len(CHIPS)):
        nones.nth(i).click()
        page.wait_for_timeout(150)
    return window


def set_eligible(page: Page, chips: list[str], first: int, last: int) -> None:
    window = _chip_window(page)
    found = 0
    for gw in range(first, last + 1):
        weeks = window.get_by_role("button", name=str(gw), exact=True)
        if weeks.count() != len(CHIPS):
            continue  # outside the horizon
        found += 1
        for chip in chips:
            weeks.nth(CHIPS.index(chip)).click()
            page.wait_for_timeout(50)
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    if not found:
        raise SolveError(f"none of GW{first}-{last} is inside Solio's horizon")


def generate(page: Page, wanted: int) -> int:
    """Ask for chip plans until there are enough. Returns how many Solio made."""
    count = 0
    for _ in range(5):
        page.get_by_role("button", name=re.compile("auto generate|generate more", re.I)).click()
        chip_plan_button(page).wait_for(timeout=420_000)
        for _ in range(60):  # the number on the button grows while Solio works
            page.wait_for_timeout(2000)
            new = int(re.search(r"\d+", chip_plan_button(page).inner_text()).group())
            if new > count:
                break
        if new == count:
            break
        count = new
        if count >= wanted:
            break
    for _ in range(300):  # it can go on improving the plans for a while
        if not page.get_by_role("button", name=re.compile(r"^\s*stop\s*$", re.I)).count() and chip_plan_button(page).is_enabled():
            break
        page.wait_for_timeout(2000)
    page.wait_for_timeout(1500)
    return int(re.search(r"\d+", chip_plan_button(page).inner_text()).group())


def wait_for_plans(page: Page, count: int, timeout_s: int) -> None:
    start = time.time()
    while time.time() - start < timeout_s:
        page.wait_for_timeout(4000)
        busy = sum(page.get_by_text(re.compile(f"^{word}$", re.I)).count() for word in ("running", "queued"))
        rows = page.evaluate(ROWS_JS)
        if not busy and len(rows) >= count:
            page.wait_for_timeout(2000)
            return
    raise SolveError(f"the chip plans did not finish within {timeout_s} s")


def run(page: Page, settings: dict[str, Any], chips: list[str], first: int, last: int, wanted: int,
        fixtures: list[dict[str, Any]] | None = None, versions: int = 4) -> dict[str, Any]:
    clean_up(page)  # normally nothing: branches left by an interrupted run
    if not fixtures:
        apply_settings(page, settings)
        return compare(page, settings, chips, first, last, wanted)
    open_optimise_tab(page)
    save_state(page)
    now = first_plan_node(read_tree(page))
    try:
        apply_settings(page, settings)
        longer = read_tree(page)
        gw, end = _gw(longer["nodes"][now]), max(_gw(n) or 0 for n in longer["nodes"].values())
        every = combine([within(u, gw + 1, end) for u in fixtures], gw + 1, end)
        leaves = reduce(every, versions)
        print(f"{len(every)} combinations, solved as {len(leaves)}.")
        node = add_branches(page, now, 1)[0]  # one scenario after the coming gameweek, with the matches where this version has them
        done: list[dict[str, Any]] = []
        for leaf in leaves:
            print(f"\n{leaf['chance']:.0%}  {' + '.join(leaf['labels'])}")
            if done:
                page.reload(wait_until="domcontentloaded")  # without the previous drafts
                page.locator(".react-flow__node-planNode").first.wait_for(timeout=60000)
                page.wait_for_timeout(3000)
            _click(page, node)
            on_board(page, lambda: place(page, leaf["where"], end))  # noqa: B023
            _click(page, now)
            apply_settings(page, settings)
            data = compare(page, settings, chips, first, last, wanted)
            done.append({"chance": leaf["chance"], "labels": leaf["labels"], "where": leaf["where"], "plans": data["plans"]})
        return data | {"plans": done[0]["plans"], "versions": done, "combinations": len(every)}
    except Exception:
        _screenshot(page, "chips_error")
        raise
    finally:
        clean_up(page)


def parse_plan(text: str) -> list[list[Any]]:
    """"wc32, bb 34 TC GW35" -> [["WC", 32], ["BB", 34], ["TC", 35]], by gameweek."""
    left = re.sub(r"[,;/·]", " ", text)
    found = re.findall(r"\b(WC|FH|BB|TC)\s*(?:GW\s*)?(\d{1,2})\b", left, re.I)
    rest = re.sub(r"\b(WC|FH|BB|TC)\s*(?:GW\s*)?(\d{1,2})\b", "", left, flags=re.I).strip()
    plan = sorted(([c.upper(), int(g)] for c, g in found), key=lambda x: x[1])
    if not plan or rest:
        raise WhatIfError(f"write a chip plan like \"WC32 BB34 TC35 FH29\", not \"{text}\"")
    if len({c for c, _ in plan}) < len(plan) or len({g for _, g in plan}) < len(plan):
        raise WhatIfError(f"use every chip once, and one chip per gameweek, in \"{text}\"")
    return plan


def parse_match(text: str) -> tuple[str, int]:
    m = re.fullmatch(r"\s*([A-Z]{3}-[A-Z]{3})\s+GW(\d{1,2})\s*", text)
    if not m:
        raise WhatIfError(f"write a match like \"FUL-LIV GW25\", not \"{text}\"")
    return m[1], int(m[2])


def _weeks_shown(page: Page) -> dict[str, dict[str, Any]]:
    """The solved plan in the tree: {gameweek: {"moves", "chip", "new"}}."""
    tree, moves, out = read_tree(page), page.evaluate(PLANS_JS), {}
    for i, node in tree["nodes"].items():
        gw = _gw(node)
        if gw:
            chip = next((x for x in node["lines"] if x in CHIPS), None)
            changed = next((int(m[1]) for x in node["lines"] if (m := re.fullmatch(r"(\d+)/15", x))), None)
            at = node["lines"].index("pts") if "pts" in node["lines"] else 0
            points = float(node["lines"][at - 1]) if at and re.fullmatch(r"\d+(\.\d+)?", node["lines"][at - 1]) else None
            out[str(gw)] = {"moves": moves.get(i, []), "chip": chip, "new": changed if chip in ("WC", "FH") else None, "points": points}
    return dict(sorted(out.items(), key=lambda x: int(x[0])))


def solve_plans(page: Page, plans: list[list[list[Any]]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Enter every plan by allowing each chip in one gameweek only, solve them together, and read the transfers."""
    for n, plan in enumerate(plans, 1):
        live.step(f"Entering the chip plans: {plan_text(plan)}", new=n == 1)
        set_weeks(page, plan)
        page.get_by_role("button", name=re.compile("auto generate|generate more", re.I)).first.click()
        page.wait_for_timeout(3000)
        for _ in range(240):
            button = chip_plan_button(page)
            if button.count() and button.is_enabled() and re.search(r"\d+", button.inner_text()).group() == str(n):
                break
            page.wait_for_timeout(2000)
        else:
            raise SolveError(f"Solio did not make the plan {plan_text(plan)}")
        print(f"Entered: {plan_text(plan)}")
    live.step("Solving the chip plans")
    chip_plan_button(page).click()
    wait_for_plans(page, len(plans), int(settings.get("timeout", 600)) * 2)
    out = []
    for cells in page.evaluate(ROWS_JS):
        found = parse_rows([cells])
        if not found:
            continue
        name = re.match(r"#\d+", cells[1]).group()
        row = page.locator("tr", has_text=re.compile(rf"^\s*{name}\D")).first
        for n in range(24):
            if n % 6 == 0:  # clicking a row that is already chosen hides the plan, so click again when it doesn't show
                row.locator("td").nth(5).click()
            page.wait_for_timeout(1000)
            weeks = _weeks_shown(page)
            if [[w["chip"], int(g)] for g, w in weeks.items() if w["chip"]] == found[0]["chips"]:
                break
        else:
            raise SolveError(f"the plan {plan_text(found[0]['chips'])} is not shown in the tree")
        out.append(found[0] | {"weeks": weeks})
        live.step(f"The solved plans: {plan_text(found[0]['chips'])}", new=len(out) == 1)
        live.look(page)
    if sorted(p["chips"] for p in out) != sorted(plans):
        raise SolveError("Solio solved other chip plans than asked for")
    return sorted(out, key=lambda p: -p["points"])


def set_weeks(page: Page, plan: list[list[Any]]) -> None:
    window = _chip_window(page)
    for chip, gw in plan:
        week = window.get_by_role("button", name=str(gw), exact=True)
        if week.count() != len(CHIPS):
            raise SolveError(f"GW{gw} is outside Solio's horizon")
        week.nth(CHIPS.index(chip)).click()
        page.wait_for_timeout(100)
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)


def plan_text(plan: list[list[Any]]) -> str:
    return " ".join(f"{c}{g}" for c, g in plan)


def run_compare(page: Page, settings: dict[str, Any], plans: list[list[list[Any]]], where: dict[str, int]) -> dict[str, Any]:
    live.begin(6 if where else 4)
    live.step("Checking your plan")
    clean_up(page)
    open_optimise_tab(page)
    if where:
        save_state(page)
    try:
        apply_settings(page, settings)
        tree = read_tree(page)
        now = first_plan_node(tree)
        gw, last = _gw(tree["nodes"][now]), max(_gw(n) or 0 for n in tree["nodes"].values())
        outside = [g for g in (*where.values(), *(g for plan in plans for _, g in plan)) if not gw <= g <= last]
        if outside:
            raise WhatIfError(f"GW{outside[0]} is not in GW{gw}-{last}, the gameweeks Solio can plan now")
        if where:
            live.step("Moving the matches to the gameweeks you chose")
            node = add_branches(page, now, 1)[0]
            _click(page, node)
            on_board(page, lambda: place(page, where, last))
            _click(page, now)
            apply_settings(page, settings)
        return {"created": datetime.now().isoformat(timespec="seconds"), "gameweek": gw, "last": last, "where": where,
                "plans": solve_plans(page, plans, settings)}
    except Exception:
        _screenshot(page, "chips_error")
        raise
    finally:
        if where:
            live.finish("Removing the branch and putting your plan back")
            clean_up(page)


def compare(page: Page, settings: dict[str, Any], chips: list[str], first: int, last: int, wanted: int) -> dict[str, Any]:
    set_eligible(page, chips, first, last)
    started = time.time()
    count = generate(page, wanted)
    print(f"Chip plans made in {time.time() - started:.0f} s.")
    print(f"Solving {count} chip plans...")
    chip_plan_button(page).click()
    wait_for_plans(page, count, int(settings.get("timeout", 600)) * 2)
    print(f"Solved after {time.time() - started:.0f} s.")
    plans = parse_rows(page.evaluate(ROWS_JS))
    if not plans:
        raise SolveError("no chip plans found in Solio's table")
    tree = page.evaluate(EXTRACT_JS)
    start = next((g["gameweek"] for g in tree.get("gameweeks") or [] if g.get("gameweek")), None)
    return {"created": datetime.now().isoformat(timespec="seconds"), "start": start, "first": first, "last": last,
            "asked": chips, "plans": plans}


def main() -> int:
    load_dotenv()
    ap = argparse.ArgumentParser(description="Compare chip plans with Solio Analytics")
    ap.add_argument("--chips", default="WC,FH,BB,TC", help="Chips you still have (default: all four)")
    ap.add_argument("--first", type=int, default=20, metavar="gw", help="First gameweek for a chip (default 20)")
    ap.add_argument("--last", type=int, default=38, metavar="gw", help="Last gameweek for a chip (default 38)")
    ap.add_argument("--plans", type=int, default=10, help="How many plans to compare (default 10)")
    ap.add_argument("--fixtures", action="append", default=[], help="A match that may move, see above (can be repeated)")
    ap.add_argument("--versions", type=int, default=4, help="With --fixtures: how many combinations to solve (default 4)")
    ap.add_argument("--compare", action="append", default=[], metavar="plan", help="Your own chip plan, see above (repeat for 2-4 plans)")
    ap.add_argument("--match", action="append", default=[], help="With --compare: where a match that may move is played")
    ap.add_argument("--live", action="store_true", help="save what the hidden browser shows in output/live.jpg while output/live.watch is being touched")
    ap.add_argument("--show", action="store_true", help="With --compare: only check what is asked for, don't open Solio")
    ap.add_argument("--no-notify", action="store_true", help="Don't send an alert when it fails")
    args = ap.parse_args()
    chips = [c.strip().upper() for c in args.chips.split(",") if c.strip()]
    if not chips or not set(chips) <= set(CHIPS):
        ap.error("--chips must be a list of WC, FH, BB, TC")
    try:
        fixtures = [parse(tidy(f)) for f in args.fixtures]
        if any(u["options"][0]["kind"] != "fixture" for u in fixtures):
            raise WhatIfError("--fixtures is only for matches")
    except WhatIfError as e:
        ap.error(str(e))
    try:
        own = [parse_plan(p) for p in args.compare]
        where = dict(parse_match(m) for m in args.match)
        if own and (len(own) > 4 or len({plan_text(p) for p in own}) < len(own)):
            raise WhatIfError("compare up to 4 different chip plans")
    except WhatIfError as e:
        print(f"ERROR: {e}")
        return 2
    if own and args.show:
        print("\n".join(f"Plan: {plan_text(p)}" for p in own))
        return 0
    try:
        settings = load_solver_settings() | {"horizon_weeks": 19}
    except SettingsError as e:
        print(f"ERROR: {e}")
        return 2
    playwright, context = create_browser_context(headless=True, sharp=args.live)
    page = context.pages[0] if context.pages else context.new_page()
    try:
        open_solio(page)
        if args.live:
            live.start(page)
        data = run_compare(page, settings, own, where) if own else run(page, settings, chips, args.first, args.last, args.plans, fixtures, args.versions)
    except live.Stopped:
        clean_up(page)  # does nothing if that is already done
        print("\nStopped.")
        return STOPPED
    except WhatIfError as e:
        print(f"\nERROR: {e}")
        return 2
    except Exception as e:
        _screenshot(page, "chips_error")
        print(f"\nERROR: {type(e).__name__}: {e}")
        _alert("chip plans failed", f"{type(e).__name__}: {e}\n\nThe normal runs are not affected.", not args.no_notify)
        return 1
    finally:
        live.stop()
        context.close()
        playwright.stop()
    file = OUTPUT_DIR / f"{'compare' if own else 'chips'}_{datetime.now():%Y%m%d_%H%M%S}.json"
    file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Saved: {file}\n")
    for v in data.get("versions", []):
        print(f"{v['chance']:4.0%}  {' + '.join(v['labels'])}: " + "  ".join(f"{c} GW{gw}" for c, gw in v["plans"][0]["chips"]))
    for p in data["plans"]:
        print(f"{p['points']:7.1f}  " + "  ".join(f"{c} GW{gw}" for c, gw in p["chips"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
