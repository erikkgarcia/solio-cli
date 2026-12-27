"""Solio's fixture board: which matches may move to another gameweek, how likely each week is, and moving one in a branch.

Every normal run saves output/fixture_chances.json: {"created", "matches": {"FUL-LIV": {"week": 25, "chances": {"25": 60, "30": 19, ...}}}}.
"week" is where Solio's projections count the match now, as if that were certain.
"""

import json
import os
import re
from datetime import datetime, timedelta
from typing import Any

from playwright.sync_api import Page

from .config import OUTPUT_DIR

FILE = OUTPUT_DIR / "fixture_chances.json"
WIDE = {"width": 2600, "height": 1500}  # all gameweeks must be in view to drag a match
AWAY = (100, 1400)  # with the mouse on a match, the gameweek numbers become percentages
MAX_AGE_DAYS = 7

HEAD_JS = r"""() => [...document.querySelectorAll('div.sticky.top-0')]
  .filter(d => d.offsetParent && d.querySelector('p') && /^(Unset|\d+%?|)$/.test(d.innerText.trim()))
  .map(d => { const r = d.getBoundingClientRect(); return [r.x + r.width / 2, d.innerText.trim()]; })"""
MATCHES_JS = r"""() => Object.fromEntries([...document.querySelectorAll('[role=button]')]
  .filter(d => d.offsetParent && /^[A-Z]{3}\s+[A-Z]{3}$/.test(d.innerText.trim()))
  .map(d => { const r = d.getBoundingClientRect(); return [d.innerText.trim().replace(/\s+/g, '-'), [r.x + r.width / 2, r.y + r.height / 2]]; }))"""


class BoardError(Exception):
    """The fixture board is not as expected."""


def open_board(page: Page) -> None:
    page.set_viewport_size(WIDE)
    page.get_by_role("tab", name=re.compile("^projections$", re.I)).first.click()
    page.wait_for_timeout(800)
    page.get_by_role("tab", name=re.compile("^fixtures$", re.I)).last.click()
    page.wait_for_timeout(2000)


def _heads(page: Page) -> dict[str, float]:
    """{"Unset" or gameweek: x}"""
    page.mouse.move(*AWAY)
    page.wait_for_timeout(400)
    heads = {text: x for x, text in page.evaluate(HEAD_JS) if text and "%" not in text}
    if "Unset" not in heads or len(heads) < 2:
        raise BoardError("Solio's fixture board looks different than expected")
    return heads


def read_board(page: Page) -> tuple[dict[str, int | None], list[int]]:
    """({match that may move: gameweek, None = no gameweek}, the gameweeks shown)."""
    heads = _heads(page)
    where = {m: min(heads, key=lambda h: abs(heads[h] - x)) for m, (x, _) in page.evaluate(MATCHES_JS).items()}
    return {m: None if w == "Unset" else int(w) for m, w in where.items()}, sorted(int(h) for h in heads if h != "Unset")


def place(page: Page, wanted: dict[str, int | None], last: int) -> None:
    """Drag matches to a gameweek (None = not in a gameweek up to `last`) in the selected branch, and check where they are."""
    for match, week in wanted.items():
        for _ in range(2):  # a drag is sometimes missed
            now, weeks = read_board(page)
            if _is_right(match, week, now, weeks, last):
                break
            if match not in now:
                raise BoardError(f"{match} is not on Solio's fixture board")
            heads = _heads(page)
            x, y = page.evaluate(MATCHES_JS)[match]
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x - 12, y, steps=3)
            page.wait_for_timeout(200)
            page.mouse.move(heads["Unset" if week is None else str(week)], y, steps=15)
            page.wait_for_timeout(400)
            page.mouse.up()
            page.wait_for_timeout(1500)
    wrong = misplaced(page, wanted, last)
    if wrong:
        raise BoardError(f"could not move {', '.join(wrong)}")


def _is_right(match: str, week: int | None, now: dict[str, int | None], weeks: list[int], last: int) -> bool:
    if week is not None and week < weeks[0]:
        return True  # already played in this branch
    if week is None:
        return match in now and (now[match] is None or now[match] > last)
    return now.get(match) == week


def misplaced(page: Page, wanted: dict[str, int | None], last: int) -> list[str]:
    now, weeks = read_board(page)
    return [m for m, w in wanted.items() if not _is_right(m, w, now, weeks, last)]


def save_chances(page: Page) -> None:
    """Never stops a normal run: without it, the last saved percentages are used for a week."""
    size = page.viewport_size
    try:
        open_board(page)
        where, _ = read_board(page)
        by_place = {round(x): h for h, x in _heads(page).items()}
        out = {}
        for match, (x, y) in page.evaluate(MATCHES_JS).items():
            page.mouse.move(x, y)
            page.wait_for_timeout(400)
            chances = {by_place[round(at)]: int(t[:-1]) for at, t in page.evaluate(HEAD_JS) if t.endswith("%") and round(at) in by_place}
            chances.pop("Unset", None)
            if not 95 <= sum(chances.values()) <= 105:
                raise BoardError(f"the percentages of {match} don't add up")
            if len(chances) > 1:
                out[match] = {"week": where[match], "chances": chances}
        temp = FILE.with_suffix(".tmp")
        temp.write_text(json.dumps({"created": datetime.now().isoformat(timespec="seconds"), "matches": out}, indent=1), encoding="utf-8")
        os.replace(temp, FILE)
        print(f"Fixture chances saved ({len(out)} matches that may move).")
    except Exception as e:
        print(f"(Fixture chances not saved: {type(e).__name__})")
    finally:
        page.mouse.move(*AWAY)
        if size:
            page.set_viewport_size(size)


def saved_chances(now: datetime | None = None) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        if datetime.fromisoformat(data["created"]) < (now or datetime.now()) - timedelta(days=MAX_AGE_DAYS):
            return {}
        return {m: {"week": v["week"], "chances": {int(g): c for g, c in v["chances"].items()}} for m, v in data["matches"].items()}
    except (OSError, ValueError, KeyError):
        return {}
