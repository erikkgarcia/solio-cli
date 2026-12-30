"""Changing the plan in Solio for a scenario: making branches, and changing players, teams and matches in them. cleanup.py puts it back."""

import csv
import re
from typing import Any

from playwright.sync_api import Page

from . import live
from .branches import branch_name
from .cleanup import remember
from .fixtures import BoardError, misplaced, open_board, place
from .plan import children, click_node, open_projections, read_tree, week_of
from .scenarios import LAST_GW, WhatIfError, team_code
from .solve import _set_slider

# ---------------------------------------------------------------- branches

def add_branches(page: Page, node: str, count: int) -> list[str]:
    before = set(read_tree(page)["nodes"])
    for n in range(count):
        click_node(page, node)
        page.locator('[data-id="after-placeholder"]').wait_for(state="attached", timeout=10000)
        click_node(page, "after-placeholder")
        for _ in range(20):
            tree = read_tree(page)
            new = [i for i in children(tree, node) if tree["nodes"][i]["kind"] == "infoNode" and i not in before]
            if len(new) > n:
                remember(new)
                break
            page.wait_for_timeout(500)
        else:
            raise WhatIfError("Solio did not add a branch")
    page.wait_for_timeout(500)
    return new


def set_weight(page: Page, node: str, weight: float) -> None:
    click_node(page, node)  # the percentage is only shown on a selected branch
    click_node(page, node, r"^\d+%$")
    popup = page.locator('[role="dialog"]').filter(has=page.get_by_role("slider"))
    popup.last.wait_for(timeout=5000)
    got = _set_slider(page, popup.last.get_by_role("slider").first, max(0.01, round(weight, 2)))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    if abs(got - max(0.01, round(weight, 2))) > 0.011:
        raise WhatIfError("could not set how likely a branch is")


def set_weights(page: Page, tree: dict[str, Any], new: dict[str, Any]) -> None:
    for branch, other in zip(tree["branches"], new["branches"]):
        if len(tree["branches"]) > 1 and abs(branch["weight"] - other["weight"]) > 0.004:
            set_weight(page, branch["node"], other["weight"])
            branch["weight"] = other["weight"]
        if branch["next"]:
            set_weights(page, branch["next"], other["next"])


def build(page: Page, node: str, tree: dict[str, Any], last: int) -> None:
    """Make the branches after gameweek tree["after"], at or after `node`, and fill in tree["branches"][n]["node"/"name"]."""
    now = read_tree(page)
    while week_of(now["nodes"][node]) != tree["after"]:
        node = children(now, node)[0]
    made = add_branches(page, node, len(tree["branches"]))
    for branch, info in zip(tree["branches"], made):
        live.step(f"Making the branches: {branch_name(branch)}", new=False)
        branch["node"], branch["name"] = info, read_tree(page)["nodes"][info]["lines"][-1]
        if len(made) > 1:
            set_weight(page, info, branch["weight"])
        if branch["edits"]:
            apply_edits(page, info, branch["edits"], branch.get("board"), last)
    for branch in tree["branches"]:
        if branch["next"]:
            build(page, branch["node"], branch["next"], last)


def apply_edits(page: Page, node: str, edits: dict[tuple, Any], board: dict[str, int | None] | None = None, last: int = LAST_GW) -> None:
    players: dict[tuple, dict[int, str]] = {}
    for (gw, kind, who, club), value in edits.items():
        if kind == "player":
            players.setdefault((who, club), {})[gw] = value
    click_node(page, node)
    for (who, club), weeks in players.items():
        open_projections(page, "players")
        edit_player(page, who, club, weeks)
    for (_, kind, team, _), value in edits.items():
        if kind == "team":
            open_projections(page, "teams")
            edit_team(page, team, value)
    if board:
        on_board(page, lambda: place(page, board, last))


# ---------------------------------------------------------------- players

def open_player(page: Page, name: str, club: str | None) -> None:
    search = page.get_by_placeholder(re.compile("^search", re.I)).last
    search.fill(name)
    page.wait_for_timeout(1500)
    table = next(b for b in (c.bounding_box() for c in page.locator("canvas").all()) if b)
    scale = table["width"] / 772
    for row in range(5):  # the table is a picture, so open the rows until the right player is shown
        page.mouse.click(table["x"] + 45 * scale, table["y"] + (36 + 24 * row) * scale)
        page.wait_for_timeout(900)
        close = page.get_by_role("button", name="Close player details")
        if not close.count():
            continue
        title, clubs = page.evaluate(r"""() => {
          let p = document.querySelector('button[aria-label="Close player details"]');
          while (p && !/EO \d/.test(p.innerText)) p = p.parentElement;
          return [(p?.innerText || '').trim().split('\n')[0].trim(), [...(p?.querySelectorAll('img') || [])].map(i => i.alt)]; }""")
        own = next((c for c in clubs if c != title), "")  # the pictures: the player, his club, then the clubs he will play against
        if title.casefold() == name.casefold() and (not club or club.casefold() in own.casefold()):
            tab = page.get_by_role("tab", name=re.compile("edit projections", re.I)).first
            tab.click()
            page.wait_for_timeout(600)
            sliders = page.get_by_role("button", name=re.compile("edit minutes with sliders", re.I))
            if sliders.count():
                sliders.first.click()
                page.wait_for_timeout(400)
            return
    raise WhatIfError(f"player not found in Solio: {name}" + (f" ({club})" if club else ""))


MINUTES = ("Plays", re.compile(r"^On at \d+'$"), "Full 90")  # linked: a higher slider pulls the ones above it along


def read_minutes(page: Page, gw: int) -> list[float]:
    page.get_by_role("button", name=f"GW{gw}", exact=True).last.click()
    page.wait_for_timeout(350)
    return [float(page.get_by_label(label, exact=True).first.input_value()) for label in MINUTES]


def edit_player(page: Page, name: str, club: str | None, weeks: dict[int, str]) -> None:
    open_player(page, name, club)
    offered = page.get_by_role("button", name=re.compile(r"^GW\d+$")).all_inner_texts()
    last = max(int(t[2:]) for t in offered)
    fit = read_minutes(page, last) if "full" in weeks.values() else []  # the last week shows his normal minutes
    if fit and fit[0] < 0.5:
        raise WhatIfError(f"Solio does not expect {name} to play in GW{last} either, so it is unclear what \"back\" means")
    for gw, value in sorted(weeks.items()):
        now = read_minutes(page, gw)
        wanted = [0.0] if value == "out" else fit
        if all(abs(a - b) < 0.03 for a, b in zip(now, wanted)):
            continue
        for label, number in zip(MINUTES, wanted):
            _set_slider(page, page.get_by_label(label, exact=True).first, number)
        got = float(page.get_by_label(MINUTES[0], exact=True).first.input_value())
        if abs(got - wanted[0]) > 0.02:
            raise WhatIfError(f"could not change the minutes of {name} in GW{gw}")
    page.get_by_role("button", name="Close player details").first.click()
    page.wait_for_timeout(300)


# ---------------------------------------------------------------- teams and matches

def team_strengths(page: Page) -> dict[str, tuple[float, float]]:
    """{code: (goals, goals conceded) against an average opponent} for the selected branch."""
    with page.expect_download(timeout=20000) as download:
        page.get_by_role("button", name="Download team strengths as CSV").click()
    rows = open(download.value.path(), encoding="utf-8-sig").read().split("\n")[1:]
    return {c[0]: (float(c[1]), float(c[2])) for c in (r.strip().split(",") for r in rows) if len(c) == 3}


def edit_team(page: Page, team: str, change: float) -> None:
    strengths = team_strengths(page)
    code = team_code(team) or team.upper()
    if code not in strengths:
        raise WhatIfError(f"unknown team: {team}")
    goals, conceded = strengths[code]
    wanted = (goals * (1 + change), conceded * (1 - change))
    page.get_by_role("button", name=re.compile("^import team strengths", re.I)).click()
    window = page.get_by_role("dialog").last
    window.get_by_role("button", name=re.compile("^apply team strengths$", re.I)).wait_for(timeout=10000)
    window.locator('input[type="file"]').set_input_files({"name": "strength.csv", "mimeType": "text/csv", "buffer": (
        f"Team,Goals,Goals Conceded\n{code},{wanted[0]:.3f},{wanted[1]:.3f}\n").encode()})
    page.wait_for_timeout(1000)
    window.get_by_role("button", name=re.compile("^apply team strengths$", re.I)).click()
    page.wait_for_timeout(1500)
    now = team_strengths(page)
    if any(abs(a - b) > 0.01 for a, b in zip(now[code], wanted)) or \
            any(abs(a - b) > 0.01 for c in strengths if c != code for a, b in zip(now[c], strengths[c])):
        raise WhatIfError(f"could not change the strength of {team}")


def on_board(page: Page, do):
    size = page.viewport_size
    try:
        open_board(page)
        return do()
    except BoardError as e:
        raise WhatIfError(str(e)) from e
    finally:
        if size:
            page.set_viewport_size(size)
            page.wait_for_timeout(500)


# ---------------------------------------------------------------- checking

def wrong_minutes(rows: list[dict[str, str]], what: dict[tuple, Any]) -> list[str]:
    """Compare Solio's expected minutes in a branch with what the branch should have."""
    wrong = []
    for (gw, kind, name, club), value in what.items():
        if kind == "player":
            found = [r for r in rows if r["Name"].casefold() == name.casefold() and (not club or club.casefold() in r["Team"].casefold())]
            minutes = [float(r[f"{gw}_xMins"]) for r in found if r.get(f"{gw}_xMins")]  # empty: no match that week
            if not found:
                wrong.append(f"{name} is not in Solio's file")
            elif minutes and not any(m < 1 if value == "out" else m > 30 for m in minutes):
                wrong.append(f"{name} GW{gw}")
    return wrong


def verify(page: Page, tree: dict[str, Any], leaves: list[dict[str, Any]], last: int) -> None:
    """Read the expected minutes back from every branch, so a scenario is never solved with the wrong players missing."""
    expected = {tuple(leaf["labels"]): leaf["changes"] for leaf in leaves}
    for branch in tree["branches"]:
        if branch["next"]:
            verify(page, branch["next"], leaves, last)
            continue
        live.step(f"Checking the branches: {branch_name(branch)}", new=False)
        click_node(page, branch["node"])
        open_projections(page, "players")
        page.get_by_placeholder(re.compile("^search", re.I)).last.fill("")  # the file only has the players found by the search
        page.wait_for_timeout(1200)
        with page.expect_download(timeout=30000) as download:
            page.get_by_role("button", name=re.compile("download points projections", re.I)).first.click()
        with open(download.value.path(), encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        wrong = wrong_minutes(rows, expected[tuple(branch["leaves"][0])])
        if len(rows) < 100 or wrong:
            raise WhatIfError(f"the branch \"{' + '.join(branch['leaves'][0])}\" is not as asked for: {', '.join(wrong) or 'no players'}")
        if branch.get("board") and (wrong := on_board(page, lambda: misplaced(page, branch["board"], last))):
            raise WhatIfError(f"the branch \"{' + '.join(branch['leaves'][0])}\" is not as asked for: {', '.join(wrong)}")
