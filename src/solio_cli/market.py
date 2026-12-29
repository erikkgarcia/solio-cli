"""`solio-market`: read Solio's market data (expected goals and clean sheet odds per match). Changes nothing in Solio.

Result: output/market.json (replaced every time) =
{"read": time, "accurate": "Sat 26 Dec, 11:15", "matches": [{"home": "HUL", "away": "LIV", "when": "Sat 26 Dec 18:30",
  "goals": [1.1, 2.37], "clean": [7.3, 31.2],                          # expected goals; clean sheet chance in %
  "change": {"1d": {"goals": [0.1, 0.28], "clean": [-2.8, -3.7]}, "8h": {...}}}]}
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime
from typing import Any

from dotenv import load_dotenv
from playwright.sync_api import Page

from .browser import ProfileBusy, create_browser_context
from .config import OUTPUT_DIR
from .login import open_solio

WINDOWS = ("1d", "8h")

# One card per match: short team name, the number (kept in the animated number element) and the change with an arrow.
CARDS_JS = r"""
() => [...document.querySelectorAll('button[aria-label="Copy as image"]')].map(b => {
  const card = b.parentElement.parentElement;
  return {when: b.parentElement.lastElementChild.textContent.trim(),
    teams: [...card.querySelectorAll('span.contents')].map(s => {
      const arrow = s.querySelector('svg');
      return {team: s.querySelector('span.font-bold')?.textContent.trim(),
              value: s.querySelector('number-flow-react')?._data?.value ?? null,
              change: s.lastElementChild.textContent.trim(),
              down: !!arrow && arrow.classList.contains('rotate-180')};
    })};
})
"""


class MarketError(Exception):
    """The market page looks different than expected."""


def parse_cards(cards: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Cards of one view -> ("goals" | "clean", matches). Clean sheets are the view with percentages."""
    rows, percent = [], []
    for card in cards:
        teams = card["teams"]
        if len(teams) != 2 or any(not t["team"] or not isinstance(t["value"], (int, float)) for t in teams):
            continue
        found = [re.fullmatch(r"(\d+(?:\.\d+)?)(%?)", t["change"]) for t in teams]
        if not all(found):
            continue
        percent += [bool(m.group(2)) for m in found]
        rows.append({"home": teams[0]["team"], "away": teams[1]["team"], "when": card["when"],
                     "values": [t["value"] for t in teams],
                     "changes": [-float(m.group(1)) if t["down"] else float(m.group(1)) for t, m in zip(teams, found)]})
    if not rows or len(set(percent)) != 1:
        raise MarketError("no readable match odds found on Solio's market page")
    if percent[0]:
        for r in rows:
            r["values"] = [round(v * 100, 1) for v in r["values"]]
    return ("clean" if percent[0] else "goals"), rows


def merge(views: list[tuple[str, str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    """(window, kind, rows) for every view -> one entry per match; matches missing in a view are left out."""
    matches: dict[tuple[str, str], dict[str, Any]] = {}
    for window, kind, rows in views:
        for r in rows:
            m = matches.setdefault((r["home"], r["away"]), {"home": r["home"], "away": r["away"], "when": r["when"], "change": {}})
            m[kind] = r["values"]
            m["change"].setdefault(window, {})[kind] = r["changes"]
    return [m for m in matches.values()
            if all(set(m["change"].get(w, {})) == {"goals", "clean"} for w in WINDOWS)]


def _click(page: Page, text: str) -> None:
    page.get_by_text(re.compile(f"^{text}$", re.I)).first.click(timeout=10000)
    page.wait_for_timeout(1500)


def read_market(page: Page) -> dict[str, Any]:
    _click(page, "market data")
    page.get_by_text(re.compile("^accurate as of", re.I)).first.wait_for(timeout=20000)
    page.locator('button[aria-label="Copy as image"]').first.wait_for(state="attached", timeout=20000)
    page.wait_for_timeout(1500)
    views = []
    for n in range(2):
        if n:
            _click(page, "clean sheets")  # one switch: a click on either name changes the view
        for window in WINDOWS:
            _click(page, window)
            views.append((window, *parse_cards(page.evaluate(CARDS_JS))))
    if {kind for _, kind, _ in views} != {"goals", "clean"}:
        raise MarketError("could not switch between goals and clean sheets")
    accurate = re.search(r"accurate as of ([^\n]*)", page.locator("body").inner_text(), re.I)
    return {"read": datetime.now().astimezone().isoformat(timespec="seconds"),
            "accurate": accurate.group(1).strip() if accurate else None, "matches": merge(views)}


def main() -> int:
    load_dotenv()
    argparse.ArgumentParser(description="Save Solio's market data to output/market.json").parse_args()
    try:
        playwright, context = create_browser_context(headless=True, wait_s=0)
    except ProfileBusy as e:
        print(f"Skipped: {e}")
        return 75  # try again later
    try:
        page = context.pages[0] if context.pages else context.new_page()
        open_solio(page, team=False)
        data = read_market(page)
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        return 1
    finally:
        context.close()
        playwright.stop()
    if not data["matches"]:
        print("ERROR: no complete matches")
        return 1
    file = OUTPUT_DIR / "market.json"
    temp = file.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(temp, file)
    print(f"Saved {len(data['matches'])} matches, accurate as of {data['accurate']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
