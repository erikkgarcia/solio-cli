"""Putting the plan in Solio back after a run that changed something, also after an interruption.

The state files exist while something is changed. Every command calls clean_up() first, so the next run repairs what an interrupted one left.
"""

import json
import os
import re
from typing import Any

from playwright.sync_api import Page

from . import live
from .config import OUTPUT_DIR
from .limits import set_limits, still_set
from .plan import (
    FULL,
    children,
    click_node,
    coming_base,
    first_plan_node,
    modifications,
    open_player_projections,
    read_tree,
    reload,
    shape,
    week_of,
    whole_plan,
)
from .scenarios import WhatIfError
from .solve import set_horizon

BRANCHES_FILE = OUTPUT_DIR / "whatif_state.json"  # the plan as it was, and the branches that were made
MINUTES_FILE = OUTPUT_DIR / "minutes_state.json"  # the changed minutes
LIMITS_FILE = OUTPUT_DIR / "cost_state.json"  # the players that a run locked or banned


def save_state(page: Page) -> None:
    """Remember the whole plan for clean_up(). Raises WhatIfError if it already has branches."""
    tree = whole_plan(page)
    first_plan_node(tree)
    _write_state(shape(tree) | {"made": []})


def _write_state(state: dict[str, Any]) -> None:
    temp = BRANCHES_FILE.with_suffix(".tmp")  # never a half-written file: clean_up() needs it
    temp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(temp, BRANCHES_FILE)


def remember(branches: list[str]) -> None:
    """Write down which branches this run made, so that clean_up() never removes one that the user made."""
    if BRANCHES_FILE.exists():
        state = json.loads(BRANCHES_FILE.read_text(encoding="utf-8"))
        state["made"] = sorted({*state["made"], *branches})
        _write_state(state)


def _below(tree: dict[str, Any], tops: set[str], stop: set[str] = frozenset()) -> set[str]:
    """These nodes and everything after them, but not `stop` and what comes after those."""
    found, todo = set(stop), list(tops)
    while todo:
        node = todo.pop()
        if node not in found:
            found.add(node)
            todo += children(tree, node)
    return found - stop


def _without_others(tree: dict[str, Any], keep: set[str]) -> dict[str, Any]:
    """The shape of the plan when everything that is not in `keep` is left out, and the ends are joined."""
    edges = []
    for a in keep & set(tree["nodes"]):
        todo = children(tree, a)
        while todo:
            b = todo.pop()
            if b in keep:
                edges.append([a, b])
            else:
                todo += children(tree, b)
    return {"nodes": sorted(keep & set(tree["nodes"])), "edges": sorted(edges)}


def weeks_added(tree: dict[str, Any], keep: set[str]) -> int:
    """How many gameweeks the plan is longer than when it was saved."""
    last = [week_of(n) or 0 for i, n in tree["nodes"].items() if i in keep]
    return max(0, max(week_of(n) or 0 for n in tree["nodes"].values()) - max(last)) if any(last) else 0


@live.no_stop()
def reset_minutes(page: Page) -> None:
    """Undo what an interrupted or finished run changed. Does nothing when there is nothing to undo."""
    if not MINUTES_FILE.exists():
        return
    reload(page)
    open_player_projections(page, coming_base(page))
    button = page.get_by_role("button", name="Reset Projections").first
    if modifications(page):
        button.click()
        window = page.get_by_role("alertdialog").or_(page.get_by_role("dialog")).last
        window.get_by_role("button", name=re.compile("^reset projections$", re.I)).last.click()
        page.wait_for_timeout(2500)  # let Solio save
        reload(page)
        open_player_projections(page, coming_base(page))
        if modifications(page):
            raise WhatIfError("THE CHANGED MINUTES ARE STILL IN SOLIO. Use Projections -> Reset Projections there")
    MINUTES_FILE.unlink()
    print("The minutes in Solio are as they were.")


def save_limits(limits: list[dict[str, Any]]) -> None:
    temp = LIMITS_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(limits), encoding="utf-8")
    os.replace(temp, LIMITS_FILE)


@live.no_stop()
def remove_limits(page: Page) -> None:
    """Unlock and unban the players of an interrupted or finished run, and nobody else. Does nothing when there is nothing to undo."""
    if not LIMITS_FILE.exists():
        return
    limits = json.loads(LIMITS_FILE.read_text(encoding="utf-8"))
    reload(page)
    set_limits(page, limits, False)
    page.wait_for_timeout(2500)  # let Solio save
    reload(page)
    if still_set(page, limits):
        raise WhatIfError("PLAYERS ARE STILL LOCKED OR BANNED IN SOLIO. Remove them there: Optimise -> Constraints")
    LIMITS_FILE.unlink()
    print("The locked and banned players in Solio are as they were.")


@live.no_stop()
def clean_up(page: Page) -> None:
    """Remove the branches that a run made, and check that the plan is the same. Never removes the old plan or a branch that the user made since."""
    reset_minutes(page)
    remove_limits(page)
    if not BRANCHES_FILE.exists():
        return
    old = json.loads(BRANCHES_FILE.read_text(encoding="utf-8"))
    made = set(old.pop("made", []))
    keep = set(old["nodes"])
    reload(page)
    full = whole_plan(page)
    # Solio deletes only the start of a branch and hangs its gameweeks on the plan, so those must be known before the first one is deleted.
    # A new branch is put in the middle of the plan, so the user's own gameweeks (and branches made there) can come after ours: stop at those.
    made = _below(full, made - keep, keep)
    remember(list(made))
    longer = weeks_added(full, keep)
    if longer:  # a deadline has passed since
        set_horizon(page, int(re.search(r"\d+", page.get_by_role("button", name=re.compile(r"^\d+ GWs?$")).first.inner_text()).group()) - longer)
        page.wait_for_timeout(1500)
    for _ in range(200):
        tree = read_tree(page)
        now = shape(tree)
        if not keep <= set(now["nodes"]):
            raise WhatIfError("PART OF YOUR OWN PLAN IS MISSING in Solio after removing the branches; use Undo there or tell me to look")
        ours = [i for i in now["nodes"] if i in made and i not in keep]
        if not ours:
            break
        inside = _below(tree, {b for i in ours for b in children(tree, i)})
        top = next((i for i in ours if i not in inside), ours[0])  # the branches inside it go with it
        click_node(page, top)
        page.get_by_role("button", name=re.compile("^delete$", re.I)).first.click()
        page.wait_for_timeout(900)
        window = page.get_by_role("alertdialog").or_(page.get_by_role("dialog"))
        if window.count() and window.last.get_by_role("button", name=re.compile("delete|confirm", re.I)).count():
            window.last.get_by_role("button", name=re.compile("delete|confirm", re.I)).last.click()
            page.wait_for_timeout(900)
        if top in read_tree(page)["nodes"]:
            raise WhatIfError("Solio did not remove a branch")
    page.wait_for_timeout(1500)  # let Solio save
    reload(page)
    set_horizon(page, FULL - longer)
    page.wait_for_timeout(2500)
    left = shape(read_tree(page))
    if _without_others(left, keep) != old:
        raise WhatIfError("the plan in Solio is not the same as before")
    BRANCHES_FILE.unlink()
    print("The branches are removed and your plan in Solio is as it was." + (" Something you added there yourself is still there." if set(left["nodes"]) - keep else ""))
