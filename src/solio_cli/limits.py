"""Solio's window "Lock & Ban Players": a locked player must be in the squad, a banned player can't be. Used by `solio-cost`.

Solio saves these with a gameweek of the plan. "GW19 onwards" also counts for everything after it.
"""

import re
from typing import Any

from playwright.sync_api import Locator, Page

from .plan import click_node, read_tree, week_of
from .scenarios import WhatIfError, team_code

COLUMNS = {"keep": (0, "bg-success"), "avoid": (1, "bg-destructive")}  # lock and ban; the class of a button that is on


def _window(page: Page) -> Locator:
    """The window for the coming gameweek."""
    nodes = read_tree(page)["nodes"]
    weeks = {i: week_of(n) for i, n in nodes.items() if week_of(n)}
    if not weeks:
        raise WhatIfError("no gameweeks found in Solio's plan")
    click_node(page, min(weeks, key=lambda i: weeks[i]))
    page.get_by_role("tab", name="OPTIMISE").click()
    page.wait_for_timeout(1000)
    part = page.get_by_role("heading", name="Constraints").locator("xpath=..")
    part.get_by_role("button", name=re.compile("^(add|edit)$", re.I)).first.click()  # a click on a name there removes that player
    window = page.get_by_role("dialog").filter(has_text=re.compile("lock & ban players", re.I)).last
    window.get_by_placeholder("Search players...").wait_for(timeout=10000)
    if not re.search(r"GW\d+ onwards", window.locator("thead").inner_text(), re.I):
        raise WhatIfError("Solio's window for locked players looks different than expected")
    return window


def _counts(window: Locator) -> tuple[int, int]:
    text = window.inner_text()
    locked, banned = re.search(r"(\d+) locked", text), re.search(r"(\d+) banned", text)
    if not locked or not banned:
        raise WhatIfError("Solio's window for locked players looks different than expected")
    return int(locked[1]), int(banned[1])


def _close(page: Page, window: Locator) -> None:
    page.keyboard.press("Escape")
    window.wait_for(state="hidden", timeout=10000)
    page.wait_for_timeout(500)


def matches(row: str, name: str, club: str | None) -> bool:
    """Is this row, like "Haaland" or "Wilson(LEE)", that player? Solio only adds the club when a name is not unique."""
    m = re.fullmatch(r"(.+?)\s*(?:\(([A-Z]{3})\))?", row.strip())
    return bool(m) and m[1].casefold() == name.casefold() and (not m[2] or not club or m[2] == team_code(club))


def _button(page: Page, window: Locator, limit: dict[str, Any]) -> Locator:
    window.get_by_placeholder("Search players...").fill(limit["name"])
    page.wait_for_timeout(1000)
    rows = window.locator("tbody tr")
    found = [r for r in rows.all() if matches(r.locator("td").first.inner_text(), limit["name"], limit["club"])]
    if len(found) != 1:
        raise WhatIfError(f"{'more than one player' if found else 'no player'} called {limit['name']} in Solio's window for locked players")
    return found[0].locator("td").nth(2).locator("div:has(> svg)").nth(COLUMNS[limit["what"]][0])


def _is_on(button: Locator, limit: dict[str, Any]) -> bool:
    return button.evaluate("(e, c) => e.classList.contains(c)", COLUMNS[limit["what"]][1])


def count_limits(page: Page) -> tuple[int, int]:
    """How many players are locked and banned now."""
    window = _window(page)
    counts = _counts(window)
    _close(page, window)
    return counts


def set_limits(page: Page, limits: list[dict[str, Any]], on: bool) -> tuple[int, int]:
    """Lock or ban these players from the coming gameweek on, or undo that. Returns how many are locked and banned afterwards."""
    window = _window(page)
    for limit in limits if on or any(_counts(window)) else []:
        button = _button(page, window, limit)
        if _is_on(button, limit) != on:
            button.click()
            page.wait_for_timeout(700)
            if _is_on(button, limit) != on:
                raise WhatIfError(f"could not {'add' if on else 'remove'} {limit['name']} in Solio's window for locked players")
    counts = _counts(window)
    _close(page, window)
    return counts


def still_set(page: Page, limits: list[dict[str, Any]]) -> bool:
    """Is any of these players still locked or banned?"""
    window = _window(page)
    found = any(_counts(window)) and any(_is_on(_button(page, window, x), x) for x in limits)
    _close(page, window)
    return found
