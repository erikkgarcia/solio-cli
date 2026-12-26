"""`solio-chips`: let Solio make and solve several chip plans, and save how they compare.

Uses Solio's own "Auto generate" for chip plans. Everything is a draft: nothing is saved in the account.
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
from .login import open_solio
from .main import _alert
from .settings import load_solver_settings
from .whatif import clean_up
from .solve import EXTRACT_JS, SolveError, _screenshot, apply_settings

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
        chips = [[c, int(gw)] for c, gw in re.findall(r"\b(WC|FH|BB|TC)(\d+)", cells[5])]
        points = re.search(r"\d+(\.\d+)?", cells[3])
        if chips and points:
            plans.append({"chips": sorted(chips, key=lambda c: c[1]), "points": float(points.group()), "risk": cells[4],
                          "gameweeks": cells[2]})
    return sorted(plans, key=lambda p: -p["points"])


def set_eligible(page: Page, chips: list[str], first: int, last: int) -> None:
    page.get_by_role("button", name=re.compile("^customise$", re.I)).click()
    window = page.get_by_role("dialog").last
    window.get_by_text(re.compile("eligible gameweeks", re.I)).wait_for(timeout=10000)
    nones = window.get_by_role("button", name=re.compile("^none$", re.I))
    if nones.count() != len(CHIPS):
        raise BaseTeamError("Solio's chip window looks different than expected")
    for i in range(len(CHIPS)):
        nones.nth(i).click()
        page.wait_for_timeout(150)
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
    return count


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


def run(page: Page, settings: dict[str, Any], chips: list[str], first: int, last: int, wanted: int) -> dict[str, Any]:
    clean_up(page)  # normally nothing: branches left by an interrupted `solio-whatif`
    apply_settings(page, settings)
    set_eligible(page, chips, first, last)
    count = generate(page, wanted)
    print(f"Solving {count} chip plans...")
    chip_plan_button(page).click()
    wait_for_plans(page, count, int(settings.get("timeout", 600)) * 2)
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
    ap.add_argument("--no-notify", action="store_true", help="Don't send an alert when it fails")
    args = ap.parse_args()
    chips = [c.strip().upper() for c in args.chips.split(",") if c.strip()]
    if not chips or not set(chips) <= set(CHIPS):
        ap.error("--chips must be a list of WC, FH, BB, TC")
    settings = load_solver_settings() | {"horizon_weeks": 19}
    playwright, context = create_browser_context(headless=True)
    page = context.pages[0] if context.pages else context.new_page()
    try:
        open_solio(page)
        data = run(page, settings, chips, args.first, args.last, args.plans)
    except Exception as e:
        _screenshot(page, "chips_error")
        print(f"\nERROR: {type(e).__name__}: {e}")
        _alert("chip plans failed", f"{type(e).__name__}: {e}\n\nThe normal runs are not affected.", not args.no_notify)
        return 1
    finally:
        context.close()
        playwright.stop()
    file = OUTPUT_DIR / f"chips_{datetime.now():%Y%m%d_%H%M%S}.json"
    file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Saved: {file}\n")
    for p in data["plans"]:
        print(f"{p['points']:7.1f}  " + "  ".join(f"{c} GW{gw}" for c, gw in p["chips"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
