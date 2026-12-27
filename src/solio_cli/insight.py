"""Extra facts for a normal run: the next-best moves for this week, and Solio's analysis of your team as it is.

Both are optional: a problem here is printed and never stops the run. Only drafts are made, nothing is saved in Solio.
"""

import re
import time
from typing import Any

from playwright.sync_api import Page

ALTERNATIVES = 2
WAIT_S = 90  # per alternative; 4-21 s in Dec 2026

BET = re.compile(r"([+\-−]\d+(?:\.\d+)?) pts")
OWNED = re.compile(r"You: (.+?) · Field: (\d+)% EO")
WEAK = re.compile(r"(.+?) \+(\d+(?:\.\d+)?) pts · £(\d+(?:\.\d+)?)m?")
PER_WEEK = re.compile(r"(\d+(?:\.\d+)?) pts/GW")


def _number(text: str) -> float:
    return float(text.replace("−", "-"))


def _bets(lines: list[str]) -> list[dict[str, Any]]:
    """name / "+40.8 pts" / "You: 12/12 GWs (C 1) · Field: 27% EO", three lines per player."""
    out = []
    for name, points, owned in zip(lines, lines[1:], lines[2:]):
        a, b = BET.fullmatch(points), OWNED.fullmatch(owned)
        if a and b:
            out.append({"player": name, "points": _number(a.group(1)), "you": b.group(1), "field": int(b.group(2))})
    return out


def parse_analysis(text: str) -> dict[str, Any] | None:
    """The text of the Plans tab -> biggest bets and weak spots. None = the page looks different than expected."""
    lines = [x.strip() for x in text.split("\n") if x.strip()]
    try:
        lines = lines[lines.index("Analysis"):]
        good, bad = lines.index("BETTING FOR"), lines.index("BETTING AGAINST")
        # "WEAK SPOTS" in capitals is the heading; the overview above it says "Weak Spots".
        weak = lines.index("WEAK SPOTS", bad)
    except ValueError:
        return None
    count = re.match(r"(\d+|No) weak spots?", lines[weak + 1]) if weak + 1 < len(lines) else None
    if not count:
        return None
    spots = []
    for name, points, better in zip(lines[weak:], lines[weak + 1:], lines[weak + 2:]):
        a, b = PER_WEEK.fullmatch(points), WEAK.fullmatch(better)
        if a and b:
            spots.append({"player": name, "points": float(a.group(1)), "better": b.group(1),
                          "gain": float(b.group(2)), "price": float(b.group(3))})
    total = 0 if count.group(1) == "No" else int(count.group(1))
    bets = {"for": _bets(lines[good:bad]), "against": _bets(lines[bad:weak])}
    if not (bets["for"] or bets["against"]) or (total and not spots):
        return None
    span = next((x for x in lines if re.fullmatch(r"GW\d+–\d+", x)), "")
    return {"weeks": span, **bets, "weak": spots, "weak_total": total}


def read_analysis(page: Page) -> dict[str, Any] | None:
    """Solio's analysis of the saved plan. Call this before the solve: afterwards the tab shows the solver's draft."""
    try:
        page.get_by_role("tab", name="PLANS").click(timeout=10000)
        page.get_by_text(re.compile("^betting against$", re.I)).first.wait_for(timeout=15000)
        page.wait_for_timeout(1500)
        found = parse_analysis(page.locator("body").inner_text())
        print("Analysis of your team read." if found else "(Analysis not read: the page looks different)")
        return found
    except Exception as e:
        print(f"(Analysis not read: {type(e).__name__})")
        return None


DONE_JS = r"""
n => [...document.querySelectorAll('.react-flow__node-planNode')]
  .some(x => new RegExp('(^|\\n)#' + n + '\\nCOMPLETE', 'i').test(x.innerText))
"""


def read_alternatives(page: Page, best: dict[str, Any], extract, count: int = ALTERNATIVES) -> list[dict[str, Any]]:
    """Ask Solio for the next-best plans: [{"points", "transfers"}], each with another move this week."""
    key = lambda moves: sorted((t["out"], t["in"]) for t in moves)  # noqa: E731
    seen, out, start = [key(best["gameweeks"][0]["transfers"])], [], time.time()
    try:
        page.get_by_role("tab", name="PLANS").click(timeout=10000)
        for n in range(2, count + 2):  # the normal plan is #1
            page.get_by_role("button", name=re.compile("^alt$", re.I)).first.click(timeout=10000)
            page.wait_for_function(DONE_JS, arg=n, timeout=WAIT_S * 1000)
            page.wait_for_timeout(1500)  # let the tree finish drawing
            data = extract(page)
            moves, points = data["gameweeks"][0]["transfers"], data["evaluation"]["points"]
            if points is None or key(moves) in seen:
                continue
            seen.append(key(moves))
            out.append({"points": points, "transfers": moves})
        print(f"{len(out)} next-best plans read in {time.time() - start:.0f} s.")
    except Exception as e:
        print(f"(Stopped after {len(out)} next-best plans: {type(e).__name__})")
    return sorted(out, key=lambda x: -x["points"])
