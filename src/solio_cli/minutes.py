"""`solio-minutes`: what if someone doesn't play as expected in the COMING gameweek?

  solio-minutes "Haaland out"                 # 0 minutes
  solio-minutes "Haaland 30" "Saka 60 min"    # expected minutes; "Haaland from the bench" = 30
  solio-minutes "Haaland 80% out"             # 80% chance that he doesn't play, else as Solio has it; also "80% from the bench"
  solio-minutes "Haaland 50/50/35"            # Solio's three sliders: % that he plays, is on after about 60 minutes, and plays the full 90
  solio-minutes --show "..."                  # only show how it is understood

Solves the plan twice, as Solio has it and with these minutes, and saves both. Only the coming gameweek changes. (`solio-whatif` is for later
gameweeks: it makes branches, and those can't start before the coming one.)

The minutes are changed in the Solio account while this runs and reset afterwards. output/minutes_state.json exists until that is done, so
the next run of any command resets them after an interruption. If you changed projections in Solio yourself, nothing is done, because
Solio can only reset all of them together.

Result: output/minutes_<time>.json = {"created", "gameweek", "last", "players": [{"name", "club", "text", "minutes", "usual"}],
"normal"/"changed": {"now": [[out, in]], "points", "moves": [[gameweek, out, in]], "projected": {FPL id: points in the coming gameweek}}}
"""

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from typing import Any

from dotenv import load_dotenv
from playwright.sync_api import Page

from . import live
from .browser import create_browser_context
from .config import OUTPUT_DIR
from .login import open_solio
from .settings import load_solver_settings
from .solve import _screenshot, _set_slider, open_optimise_tab, set_horizon
from .whatif import (MINUTES, STOPPED, WhatIfError, _click, _gw, _minutes, _modifications, _projections, clean_up, find_player, first_plan_node,
                     move_text, open_player, read_result, read_tree, saved_players, solve)

STATE_FILE = OUTPUT_DIR / "minutes_state.json"
FROM_BENCH = 30
MOST = 8
OUT = "out|rested|injured|suspended|banned|missing|unavailable|sidelined|not playing"
BENCH = "from the bench|off the bench|on the bench|benched|bench|sub"


# ---------------------------------------------------------------- text -> minutes (no browser)

def parse(text: str, players: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    """{"name", "club", "minutes", "gw": gameweek if one was written, "part": % chance of it, "chances": the three sliders in % or None}."""
    s = " ".join(text.split())
    how = f"write it like \"Haaland out\" or \"Haaland 30\", not \"{text}\""
    s = re.sub(r"\b(?:game\s?weeks?|weeks?)\s*(?=\d)", "GW", s, flags=re.I)
    gws = re.findall(r"\bGW\s*(\d{1,2})\b", s, re.I)
    if len(gws) > 1 or re.search(r"GW\s*\d+\s*(?:-|–|to)\s*(?:GW\s*)?\d", s, re.I):
        raise WhatIfError(f"this is for one gameweek only: {how}")
    s = " ".join(re.sub(r"\b(?:in\s+|for\s+)?GW\s*\d{1,2}\b\s*:?", " ", s, flags=re.I).split()).rstrip(" :")
    part, chances = 100, None
    if three := re.fullmatch(r"(.+?)\s*[:=]?\s+(\d{1,3})\s*%?\s*/\s*(\d{1,3})\s*%?\s*/\s*(\d{1,3})\s*%?", s):
        chances = [int(x) for x in three.groups()[1:]]
        if not 100 >= chances[0] >= chances[1] >= chances[2]:
            raise WhatIfError(f"the three chances (plays, on after about 60 minutes, full 90) can't go up, like \"Haaland 80/70/50\", not \"{text}\"")
        s = f"{three[1]} 0"
    elif "%" in s:
        state = f"{OUT}|{BENCH}"
        some = re.fullmatch(rf"(.+?)\s*[:=]?\s+(?:is\s+)?(\d{{1,3}})\s*%\s+(?:chance\s+)?(?:(?:of|to be)\s+)?(?:being\s+)?({state})", s, re.I)
        last = re.fullmatch(rf"(.+?)\s+(?:is\s+)?({state})\s*[:,]?\s*(\d{{1,3}})\s*%(?:\s+chance)?", s, re.I)
        if not some and not last:
            raise WhatIfError(f"write what the percentage is for, like \"Haaland 80% out\" or \"Haaland 80% from the bench\", not \"{text}\"")
        name, part, state = (some[1], int(some[2]), some[3]) if some else (last[1], int(last[3]), last[2])
        if not 1 <= part <= 100:
            raise WhatIfError(f"use 1% to 100% in \"{text}\"")
        s = f"{name} {state}"
    m = re.fullmatch(rf"(.+?)\s*[:=]?\s+(?:(?:is|gets?|plays?|comes? on)\s+)?(?:({OUT})|({BENCH})|(\d{{1,3}})\s*(?:min(?:ute)?s?\.?|')?(?:\s+(?:{BENCH}))?)", s, re.I)
    if not m:
        raise WhatIfError(f"not understood: {how}")
    minutes = 0 if m[2] else FROM_BENCH if m[3] else int(m[4])
    if minutes > 90:
        raise WhatIfError(f"use 0 to 90 minutes in \"{text}\"")
    who = find_player(m[1], players)
    club = re.fullmatch(r"(.+?)\s*\(([^)]+)\)", who)
    return {"name": club[1] if club else who, "club": club[2] if club else None, "minutes": minutes,
            "gw": int(gws[0]) if gws else None, "part": part, "chances": chances}


def parse_all(texts: list[str], players: list[tuple[str, str]] | None = None) -> list[dict[str, Any]]:
    out = [parse(t, players) for t in texts]
    if len(out) > MOST:
        raise WhatIfError(f"use at most {MOST} players")
    if len({(p["name"].casefold(), p["club"]) for p in out}) < len(out):
        raise WhatIfError("use one line per player")
    return out


def describe(p: dict[str, Any], club: bool = False) -> str:
    """In a way that parse() understands. club: also say the club, when that was needed."""
    who = p["name"] + (f" ({p['club']})" if club and p["club"] else "")
    if p["chances"]:
        return f"{who} {'/'.join(map(str, p['chances']))}"
    if p["part"] < 100:
        return f"{who} {p['part']}% " + ("from the bench" if p["minutes"] else "out")
    return f"{who} " + (f"{p['minutes']} min" if p["minutes"] else "out")


def shares(minutes: float, turn: int) -> list[float]:
    """Solio's three sliders (plays at all, on the pitch after `turn` minutes, on the pitch at the end) for a number of expected minutes.
    Solio draws straight lines between them, so the minutes are the area below. Few minutes = comes on, but doesn't reach `turn`."""
    first, both = turn / 2, 45.0  # what the first slider adds, and the second
    if minutes <= first:
        return [minutes / first, 0.0, 0.0]
    if minutes <= first + both:
        return [1.0, (minutes - first) / both, 0.0]
    return [1.0, 1.0, min(1.0, (minutes - first - both) / ((90 - turn) / 2))]


def area(sliders: list[float], turn: int) -> float:
    """The expected minutes of three sliders."""
    return turn / 2 * (sliders[0] + sliders[1]) + (90 - turn) / 2 * (sliders[1] + sliders[2])


def wanted(p: dict[str, Any], usual: list[float], turn: int) -> list[float]:
    """The sliders for what was asked. `usual`: how Solio has them, for the rest of a chance like 80% out."""
    if p["chances"]:
        return [x / 100 for x in p["chances"]]
    part = p["part"] / 100
    return [part * a + (1 - part) * b for a, b in zip(shares(p["minutes"], turn), usual)]


# ---------------------------------------------------------------- the page

def _coming(page: Page) -> tuple[str, str]:
    """(the coming gameweek, the projections before it) in the plan tree."""
    tree = read_tree(page)
    base = next((b for a, b in tree["edges"] if a == "root" and tree["nodes"][b]["kind"] == "infoNode"), None)
    if not base:
        raise WhatIfError("Solio's plan looks different than expected")
    return first_plan_node(tree), base


def _reload(page: Page) -> None:
    page.reload(wait_until="domcontentloaded")  # drafts disappear
    page.locator(".react-flow__node-planNode").first.wait_for(timeout=60000)
    page.wait_for_timeout(3000)
    open_optimise_tab(page)


def _open_projections(page: Page, base: str) -> None:
    _click(page, base)
    _projections(page, "players")


def _table(page: Page, base: str) -> list[dict[str, str]]:
    _open_projections(page, base)
    page.get_by_placeholder(re.compile("^search", re.I)).last.fill("")  # the file only has the players found by the search
    page.wait_for_timeout(1200)
    with page.expect_download(timeout=30000) as download:
        page.get_by_role("button", name=re.compile("download points projections", re.I)).first.click()
    with open(download.value.path(), encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) < 100:
        raise WhatIfError("Solio's projections file looks different than expected")
    return rows


def _row(rows: list[dict[str, str]], p: dict[str, Any]) -> dict[str, str]:
    found = [r for r in rows if r["Name"].casefold() == p["name"].casefold() and (not p["club"] or p["club"].casefold() in r["Team"].casefold())]
    if len(found) != 1:
        raise WhatIfError(f"{'more than one player' if found else 'no player'} called {p['name']} in Solio")
    return found[0]


def set_minutes(page: Page, p: dict[str, Any], gw: int) -> float:
    """Returns the expected minutes that Solio should have now."""
    open_player(page, p["name"], p["club"])
    usual = _minutes(page, gw)
    middle = page.get_by_label(MINUTES[1], exact=True).first
    label = middle.get_attribute("aria-label") or middle.evaluate("e => e.labels[0].innerText")
    sliders = [page.get_by_label(x, exact=True).first for x in MINUTES]
    for slider in reversed(sliders):  # they are linked, so start from zero
        _set_slider(page, slider, 0)
    turn = int(re.search(r"\d+", label).group())
    goal = wanted(p, usual, turn)
    for slider, share in zip(sliders, goal):
        if share:
            _set_slider(page, slider, round(share, 2))
    page.wait_for_timeout(500)
    got = _minutes(page, gw)
    if any(abs(a - b) > 0.011 for a, b in zip(got, goal)):
        raise WhatIfError(f"could not change the minutes of {p['name']}")
    page.get_by_role("button", name="Close player details").first.click()
    page.wait_for_timeout(300)
    return area(goal, turn)


@live.no_stop()
def reset_minutes(page: Page) -> None:
    """Undo what an interrupted or finished run changed. Does nothing when there is nothing to undo."""
    if not STATE_FILE.exists():
        return
    _reload(page)
    _open_projections(page, _coming_base(page))
    button = page.get_by_role("button", name="Reset Projections").first
    if _modifications(page):
        button.click()
        window = page.get_by_role("alertdialog").or_(page.get_by_role("dialog")).last
        window.get_by_role("button", name=re.compile("^reset projections$", re.I)).last.click()
        page.wait_for_timeout(2500)  # let Solio save
        _reload(page)
        _open_projections(page, _coming_base(page))
        if _modifications(page):
            raise WhatIfError("THE CHANGED MINUTES ARE STILL IN SOLIO. Use Projections -> Reset Projections there")
    STATE_FILE.unlink()
    print("The minutes in Solio are as they were.")


def _coming_base(page: Page) -> str:
    """Like _coming(), but also when the plan has branches."""
    tree = read_tree(page)
    return next(b for a, b in tree["edges"] if a == "root" and tree["nodes"][b]["kind"] == "infoNode")


def usual_minutes(page: Page, base: str, players: list[dict[str, Any]], gw: int) -> list[dict[str, str]]:
    """Check that everybody can be changed, and add "club" and "usual". Returns Solio's projections. Nothing is changed."""
    if other := next((p for p in players if p["gw"] and p["gw"] != gw), None):
        raise WhatIfError(f"GW{other['gw']} is not the coming gameweek (GW{gw}); use What if? for later gameweeks")
    before = _table(page, base)
    if _modifications(page):
        raise WhatIfError("you changed projections in Solio yourself, so nothing was done")
    for p in players:
        row = _row(before, p)
        if not row.get(f"{gw}_xMins"):
            raise WhatIfError(f"{p['name']} has no match in GW{gw}")
        p["club"], p["usual"] = row["Team"], round(float(row[f"{gw}_xMins"]))
    return before


def change_minutes(page: Page, base: str, players: list[dict[str, Any]], gw: int) -> list[dict[str, str]]:
    """Change them in Solio and check it. Returns the new projections. Undone by reset_minutes(), also after an interruption."""
    STATE_FILE.write_text(json.dumps([describe(p) for p in players]), encoding="utf-8")
    for p in players:
        _open_projections(page, base)
        p["expected"] = set_minutes(page, p, gw)
    rows = _table(page, base)
    for p in players:  # never solve with other minutes than asked for
        got = float(_row(rows, p)[f"{gw}_xMins"])
        if abs(got - p["expected"]) > 1.5:
            raise WhatIfError(f"Solio has {got:.0f} minutes for {p['name']} instead of {p['expected']:.0f}")
    return rows


def projected(rows: list[dict[str, str]], gw: int) -> dict[str, float]:
    return {r["ID"]: float(r[f"{gw}_Pts"]) for r in rows if r.get(f"{gw}_Pts")}


def for_file(players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"name": p["name"], "club": p["club"], "text": describe(p), "minutes": round(p["expected"]), "usual": p["usual"]} for p in players]


def _solved(page: Page, first: str, settings: dict[str, Any], rows: list[dict[str, str]], gw: int) -> dict[str, Any]:
    solve(page, first, settings)
    now, plans = read_result(page, first, None)
    live.look(page)
    return {"now": now, "points": plans[0]["points"], "moves": plans[0]["moves"], "projected": projected(rows, gw)}


def run(page: Page, players: list[dict[str, Any]], settings: dict[str, Any]) -> dict[str, Any]:
    live.begin(5)
    live.step("Checking your plan")
    clean_up(page)  # left over from an interrupted run
    open_optimise_tab(page)
    set_horizon(page, int(settings.get("horizon_weeks") or 12))
    page.wait_for_timeout(1500)
    first, base = _coming(page)
    nodes = read_tree(page)["nodes"]
    gw, last = _gw(nodes[first]), max(_gw(n) or 0 for n in nodes.values())
    before = usual_minutes(page, base, players, gw)
    live.step("Solving with the normal minutes")
    normal = _solved(page, first, settings, before, gw)
    try:
        live.step("Changing the minutes")
        _reload(page)
        rows = change_minutes(page, base, players, gw)
        live.step("Solving with your minutes")
        changed = _solved(page, first, settings, rows, gw)
    except Exception:
        _screenshot(page, "minutes_error")
        raise
    finally:
        live.finish("Putting the minutes back")
        reset_minutes(page)
    return {"created": datetime.now().isoformat(timespec="seconds"), "gameweek": gw, "last": last,
            "players": for_file(players), "normal": normal, "changed": changed}


def main() -> int:
    load_dotenv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("players", nargs="*", help="who, and how many minutes, see above")
    ap.add_argument("--show", action="store_true", help="only show how it is understood, don't open Solio")
    ap.add_argument("--gw", type=int, default=0, help="with --show: the coming gameweek, to check the ones that are written")
    ap.add_argument("--clean", action="store_true", help="only reset what an interrupted run left")
    ap.add_argument("--live", action="store_true", help="save what the hidden browser shows in output/live.jpg while output/live.watch is being touched")
    args = ap.parse_args()
    try:
        players = parse_all(args.players, saved_players())
        if not players and not args.clean:
            ap.error("give at least one player")
        if args.gw and (other := next((p for p in players if p["gw"] and p["gw"] != args.gw), None)):
            raise WhatIfError(f"GW{other['gw']} is not the coming gameweek (GW{args.gw}); use What if? for later gameweeks")
    except WhatIfError as e:
        print(f"ERROR: {e}")
        return 2
    if args.show:
        print("\n".join(f"Minutes: {describe(p, club=True)}" for p in players))
        return 0
    playwright, context = create_browser_context(headless=True, sharp=args.live)
    page = context.pages[0] if context.pages else context.new_page()
    try:
        open_solio(page)
        if args.live:
            live.start(page)
        if args.clean:
            clean_up(page)
            return 0
        data = run(page, players, load_solver_settings(verbose=False))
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
    file = OUTPUT_DIR / f"minutes_{datetime.now():%Y%m%d_%H%M%S}.json"
    file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    for key, name in (("normal", "Normal minutes"), ("changed", ", ".join(p["text"] for p in data["players"]))):
        print(f"\n{name}: GW{data['gameweek']} {move_text(data[key]['now'])}  ({data[key]['points']} pts)")
        for g, out, into in data[key]["moves"]:
            print(f"          GW{g} {out} → {into}")
    print(f"\nSaved: {file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
