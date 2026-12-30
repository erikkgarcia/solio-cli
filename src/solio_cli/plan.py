"""The plan tree on the Solio page: reading it, clicking in it, reloading, solving and reading the solved plan. Changes nothing that Solio saves."""

import re
from typing import Any

from playwright.sync_api import Page

from .scenarios import WhatIfError
from .solve import SolveError, apply_settings, click_optimise, open_optimise_tab, set_horizon, wait_for_completion

FULL = 19  # Solio's longest plan


# ---------------------------------------------------------------- the tree

TREE_JS = r"""
() => ({
  nodes: Object.fromEntries([...document.querySelectorAll('.react-flow__node')].map(n => [n.dataset.id,
    {kind: ([...n.classList].find(c => c.startsWith('react-flow__node-')) || '').slice(17),
     lines: n.innerText.split('\n').map(x => x.trim()).filter(Boolean)}])),
  edges: [...document.querySelectorAll('.react-flow__edge')].map(e => (e.getAttribute('aria-label') || '').match(/^Edge from (\S+) to (\S+)$/))
    .filter(Boolean).map(m => [m[1], m[2]])
})
"""

# The tree can be larger than the window, so nodes are clicked with events instead of the mouse.
CLICK_JS = r"""
([id, inner]) => {
  const node = document.querySelector(`.react-flow__node[data-id="${id}"]`);
  const e = node && (inner ? [...node.querySelectorAll('button')].find(b => new RegExp(inner).test(b.innerText.trim()))
                           : node.querySelector('div.group') || node);
  if (!e) return false;
  for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
    e.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, {bubbles: true, cancelable: true, view: window, button: 0}));
  return true;
}
"""


def read_tree(page: Page) -> dict[str, Any]:
    tree = page.evaluate(TREE_JS)
    # placeholders come and go with the selection: join the gameweeks on both sides of them
    for i in [i for i, n in tree["nodes"].items() if n["kind"].startswith("placeholder")]:
        before = [a for a, b in tree["edges"] if b == i]
        tree["edges"] += [[a, b] for a in before for b in children(tree, i)]
        tree["edges"] = [e for e in tree["edges"] if i not in e]
        del tree["nodes"][i]
    return tree


def children(tree: dict[str, Any], node: str) -> list[str]:
    return [b for a, b in tree["edges"] if a == node]


def week_of(node: dict[str, Any]) -> int | None:
    found = [int(x[2:]) for x in node["lines"] if re.fullmatch(r"GW\d+", x)]
    return found[0] if node["kind"] == "planNode" and found else None


def click_node(page: Page, node: str, inner: str | None = None) -> None:
    if not page.evaluate(CLICK_JS, [node, inner]):
        raise WhatIfError("a gameweek or branch disappeared from Solio's plan")
    page.wait_for_timeout(700)


def shape(tree: dict[str, Any]) -> dict[str, Any]:
    """The parts of the plan that must be the same afterwards (points move a little every time)."""
    keep = {i for i, n in tree["nodes"].items() if n["kind"] in ("planNode", "infoNode", "rootNode")}
    return {"nodes": sorted(keep), "edges": sorted([a, b] for a, b in tree["edges"] if a in keep and b in keep)}


def first_plan_node(tree: dict[str, Any]) -> str:
    """The coming gameweek of a plan without branches."""
    if any(len(children(tree, i)) > 1 for i in tree["nodes"]) or sum(n["kind"] == "infoNode" for n in tree["nodes"].values()) > 1:
        raise WhatIfError("your plan in Solio already has branches or scenarios, so nothing was changed")
    weeks = {i: week_of(n) for i, n in tree["nodes"].items() if week_of(n)}
    if not weeks:
        raise WhatIfError("no gameweeks found in Solio's plan")
    return min(weeks, key=lambda i: weeks[i])


def coming_base(page: Page) -> str:
    """The projections before the coming gameweek, also when the plan has branches."""
    tree = read_tree(page)
    return next(b for a, b in tree["edges"] if a == "root" and tree["nodes"][b]["kind"] == "infoNode")


def reload(page: Page, optimise: bool = True) -> None:
    """Load the page again, which removes the drafts. optimise: open the Optimise tab afterwards."""
    page.reload(wait_until="domcontentloaded")
    page.locator(".react-flow__node-planNode").first.wait_for(timeout=60000)
    page.wait_for_timeout(3000)
    if optimise:
        open_optimise_tab(page)


def whole_plan(page: Page) -> dict[str, Any]:
    """The plan tree with all its gameweeks: a shorter horizon hides the later ones, and branches there as well."""
    set_horizon(page, FULL)
    page.wait_for_timeout(2500)
    return read_tree(page)


# ---------------------------------------------------------------- projections

def open_projections(page: Page, part: str) -> None:
    page.get_by_role("tab", name=re.compile("^projections$", re.I)).first.click()
    page.get_by_text(re.compile(f"^{part}$", re.I)).first.click()
    page.wait_for_timeout(800)


def open_player_projections(page: Page, base: str) -> None:
    click_node(page, base)
    open_projections(page, "players")


def modifications(page: Page) -> int:
    return int(re.search(r"\d+", page.get_by_role("button", name=re.compile(r"^\d+ modifications?$")).first.get_attribute("aria-label")).group())


# ---------------------------------------------------------------- solving

PLANS_JS = r"""
() => Object.fromEntries([...document.querySelectorAll('.react-flow__node-planNode')].map(n => {
  const transfers = []; let out = null;
  for (const s of n.querySelectorAll('span.truncate')) {
    const name = s.innerText.trim();
    if (!name) continue;
    if (s.classList.contains('text-faint-foreground')) out = name;
    else if (out) { transfers.push([out, name]); out = null; }
  }
  return [n.dataset.id, transfers];
}))
"""


def solve(page: Page, first: str, settings: dict[str, Any]) -> None:
    click_node(page, first)
    apply_settings(page, settings)
    click_node(page, first)
    page.get_by_role("tab", name="OPTIMISE").click()
    page.wait_for_timeout(1000)
    click_optimise(page)
    wait_for_completion(page, int(settings.get("timeout", 600)) * 2)
    page.wait_for_timeout(2000)


def read_result(page: Page, first: str, tree: dict[str, Any]) -> tuple[list, list[dict[str, Any]]]:
    """(transfers now, [{"labels", "points", "moves": [[gameweek, out, in], ...]}])."""
    now, plans = read_tree(page), page.evaluate(PLANS_JS)
    if not any(re.fullmatch(r"#\d+", x) for x in now["nodes"][first]["lines"]):
        raise SolveError("the solver's plan is not shown in the tree")

    def walk(node: str, branches: dict[str, Any] | None, moves: list) -> list[dict[str, Any]]:
        while True:
            info = now["nodes"].get(node)
            if not info:
                raise SolveError("a branch is missing in the solver's plan")
            if info["kind"] == "evaluationNode":
                at = info["lines"].index("pts") if "pts" in info["lines"] else 0  # "A1", "773.6", "pts", ...
                points = re.fullmatch(r"\d+(\.\d+)?", info["lines"][at - 1]) if at else None
                return [{"points": float(points.group()) if points else None, "moves": moves}]
            gw = week_of(info)
            moves = moves + [[gw, *t] for t in plans.get(node, [])]
            if branches and gw == branches["after"]:
                found = []
                for b in branches["branches"]:
                    for leaf in walk(b["node"], b["next"], moves):
                        found.append(leaf | {"labels": leaf.get("labels") or b["leaves"][0]})
                return found
            node = children(now, node)[0]

    return plans.get(first, []), walk(first, tree, [])


def move_text(moves: list) -> str:
    return ", ".join(f"{o} → {i}" for o, i in moves) or "roll"
