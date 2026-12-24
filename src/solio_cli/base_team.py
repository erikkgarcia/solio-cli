"""Keep Solio's base team equal to your real FPL team, and tell the solver about an active chip.

Solio starts every plan from your squad at the last deadline. This module enters transfers made since
then. It reads the team from a JSON file (SOLIO_TEAM_FILE in .env) that another program writes:

{
  "synced_at": "2026-12-24T13:27:31Z",     # each sync is entered once; later edits by hand are left alone
  "valid_until": "2026-12-26T11:00:00Z",   # the next deadline; after it Solio knows the team itself
  "gameweek": 17,
  "chip": null,                            # or "WC", "FH", "BB", "TC" = active this gameweek
  "bank": 8, "free_transfers": 1,          # prices in 0.1m, like FPL itself
  "players": [{"name": "Raya", "club": "Arsenal", "position": "GK", "paid": 62}, ...]   # 15
}

Free hit: the base team is NOT changed, because the old squad comes back after the gameweek.
Wildcard: the squad is entered, free transfers are left as Solio has them (a wildcard keeps them).
"""

import json
import os
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .config import DEBUG_DIR, OUTPUT_DIR

STATE_FILE = OUTPUT_DIR / "base_team_state.json"
SLOTS = ["GK"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3
CHIPS = ["WC", "FH", "BB", "TC"]  # the order in Solio's Customise window


class BaseTeamError(Exception):
    """The FPL team could not be entered in Solio."""


# ---------------------------------------------------------------- the team file

def load_team(now: datetime | None = None) -> dict[str, Any] | None:
    """The synced team, or None when there is none or it is from before the last deadline."""
    path = os.environ.get("SOLIO_TEAM_FILE")
    if not path or not Path(path).exists():
        return None
    team = json.loads(Path(path).read_text(encoding="utf-8"))
    if (now or datetime.now(timezone.utc)) >= datetime.fromisoformat(team["valid_until"]):
        return None
    if Counter(p["position"] for p in team["players"]) != Counter(SLOTS):
        raise BaseTeamError("the team file does not contain a full squad")
    if team.get("chip") not in (None, *CHIPS):
        raise BaseTeamError(f"unknown chip in the team file: {team['chip']}")
    return team


def _state() -> dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------- the editor

READ_JS = r"""
() => {
  const shown = e => e.offsetParent !== null;
  const inputs = [...document.querySelectorAll('input')].filter(i => shown(i) && /^[-−]?\d+(\.\d+)?$/.test(i.value)
                   && !['checkbox', 'radio', 'range', 'hidden'].includes(i.type));
  const buttons = [...document.querySelectorAll('button')].filter(shown);
  document.querySelectorAll('[data-slot-name]').forEach(e => e.removeAttribute('data-slot-name'));
  document.querySelectorAll('[data-slot-price]').forEach(e => e.removeAttribute('data-slot-price'));
  inputs.forEach((e, n) => e.setAttribute('data-slot-price', n));  // marks for _swap and _type_money
  const slots = [];
  for (const i of inputs.slice(0, 15)) {
    // the name button comes right before its price field
    const b = buttons.filter(x => x.compareDocumentPosition(i) & Node.DOCUMENT_POSITION_FOLLOWING).pop();
    b?.setAttribute('data-slot-name', slots.length);
    slots.push({name: b ? b.textContent.trim() : '', paid: Math.round(parseFloat(i.value) * 10)});
  }
  const ft = [...document.querySelectorAll('[role=combobox]')].filter(e => shown(e) && /^\d$/.test(e.textContent.trim())).pop();
  return {title: (document.body.innerText.match(/BASE TEAM\s*·\s*GW\d+/i) || [''])[0], slots, inputs: inputs.length,
          bank: inputs[15] ? Math.round(parseFloat(inputs[15].value.replace('−', '-')) * 10) : null, ft: ft ? parseInt(ft.textContent) : null};
}
"""


def _fold(name: str) -> str:
    """Compare names without capitals and accents."""
    text = unicodedata.normalize("NFKD", name.strip().casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def _same_club(solio: str, fpl: str) -> bool:
    """"Leeds United" = "Leeds", "Nottingham Forest" = "Nott'm Forest", "Tottenham Hotspur" = "Spurs"."""
    a, b = _fold(solio), _fold(fpl)
    if "spurs" in (a, b):
        return a[:5] in ("spurs", "totte") and b[:5] in ("spurs", "totte")
    if a.startswith("man") and b.startswith("man"):  # Man City / Manchester City, not Man Utd
        return a.split()[-1][0] == b.split()[-1][0]
    return a[:4] == b[:4]


def open_editor(page: Page) -> None:
    pencil = page.get_by_role("button", name="Edit base team")
    if pencil.count() and pencil.first.is_visible():
        pencil.first.click()
    else:
        page.locator(".react-flow__node").filter(has_text=re.compile("base team", re.I)).first.click()
    page.wait_for_timeout(2000)


def read_editor(page: Page) -> dict[str, Any]:
    data = page.evaluate(READ_JS)
    if not data["title"] or data["inputs"] != 16 or data["ft"] is None or not all(s["name"] for s in data["slots"]):
        print("  Window showed:", json.dumps(data, ensure_ascii=False))
        raise BaseTeamError("Solio's base team window looks different than expected")
    return data


def _type_money(page: Page, slot: int, tenths: int) -> None:
    read_editor(page)  # sets the marks
    field = page.locator(f'[data-slot-price="{slot}"]')
    field.fill(f"{tenths / 10:.1f}")
    field.press("Tab")
    page.wait_for_timeout(300)


def _swap(page: Page, old: str, slot: int, player: dict[str, Any]) -> None:
    # Two squad members can share a name, so go by slot number and only double-check the name.
    if _fold(read_editor(page)["slots"][slot]["name"]) != _fold(old):
        raise BaseTeamError(f"could not find {old} in Solio's base team")
    search = page.get_by_placeholder("Search players...")
    for attempt in range(3):  # the page is slow while it recalculates points, and a click can get lost
        shirt = page.locator(f'[data-slot-name="{slot}"]')
        box = shirt.bounding_box()
        # high on the shirt: a wide price (15.6) covers the middle
        shirt.click(position={"x": box["width"] / 2, "y": box["height"] * 0.25})
        try:
            search.wait_for(timeout=12000)
            break
        except PlaywrightTimeout:
            if attempt == 2:
                raise BaseTeamError(f"the search window for {old} did not open")
            page.keyboard.press("Escape")
            page.wait_for_timeout(3000)
            read_editor(page)
    search.fill(player["name"])
    page.wait_for_timeout(1500)
    rows = page.locator("[role=dialog]:visible").last.get_by_role("button").filter(has_text="£")
    hits = []
    for i in range(rows.count()):
        lines = [x.strip() for x in rows.nth(i).inner_text().split("\n") if x.strip()]
        if lines and _fold(lines[0]) == _fold(player["name"]):
            hits.append((rows.nth(i), lines[1] if len(lines) > 1 else ""))
    if len(hits) > 1:
        hits = [h for h in hits if _same_club(h[1], player["club"])]
    if len(hits) != 1:
        print("  Search showed:", [rows.nth(i).inner_text().replace("\n", " ") for i in range(rows.count())])
        page.keyboard.press("Escape")
        raise BaseTeamError(f"could not find {player['name']} ({player['club']}) in Solio's player search")
    hits[0][0].click()
    # Next step in the same window: what you paid. ("Transfer" is Solio's own word; nothing happens in FPL.)
    confirm = page.get_by_role("button", name=re.compile("^confirm transfer$", re.I))
    confirm.wait_for(timeout=10000)
    page.locator("[role=dialog]:visible").last.locator("input").first.fill(f"{player['paid'] / 10:.1f}")
    confirm.click()
    confirm.wait_for(state="hidden", timeout=20000)
    page.wait_for_timeout(1500)


def reset(page: Page) -> None:
    """Back to the squad Solio got from FPL at the last deadline."""
    button = page.get_by_role("button", name=re.compile("^reset$", re.I)).last
    if button.is_disabled():  # nothing was changed
        return
    button.click()
    page.wait_for_timeout(2500)


def plan_swaps(slots: list[dict], players: list[dict]) -> list[tuple[int, dict]]:
    """[(slot number, new player)] needed to turn the slots into the squad, position by position."""
    swaps = []
    for pos in ("GK", "DEF", "MID", "FWD"):
        missing = [p for p in players if p["position"] == pos]
        free = []
        for i in (i for i, s in enumerate(SLOTS) if s == pos):
            keep = next((p for p in missing if _fold(p["name"]) == _fold(slots[i]["name"])), None)
            if keep:
                missing.remove(keep)
            else:
                free.append(i)
        swaps += list(zip(free, missing))
    return swaps


def differences(shown: dict, team: dict) -> list[str]:
    """What is still not like the FPL team (empty = all correct)."""
    def squad(rows):
        return Counter((pos, _fold(r["name"]), r["paid"]) for pos, r in rows)
    want = squad((p["position"], p) for p in team["players"])
    have = squad(zip(SLOTS, shown["slots"]))
    out = [f"{name} ({paid / 10:.1f})" for (_, name, paid) in (want - have)]
    if shown["bank"] != team["bank"]:
        out.append("money in the bank")
    if team.get("chip") != "WC" and shown["ft"] != team["free_transfers"]:
        out.append("free transfers")
    return out


def enter_team(page: Page, team: dict[str, Any]) -> None:
    """Fill in the open editor."""
    if team.get("chip") == "WC":
        reset(page)  # gives back the free transfers of moves made before the wildcard
    before = read_editor(page)["slots"]
    for slot, player in plan_swaps(before, team["players"]):
        print(f"  {before[slot]['name']} -> {player['name']}")
        _swap(page, before[slot]["name"], slot, player)
    todo = [p for p in team["players"]]
    for i, shown in enumerate(read_editor(page)["slots"]):
        p = next((p for p in todo if p["position"] == SLOTS[i] and _fold(p["name"]) == _fold(shown["name"])), None)
        if p is None:
            raise BaseTeamError(f"unexpected player in Solio: {shown['name']}")
        todo.remove(p)
        if p["paid"] != shown["paid"]:
            _type_money(page, i, p["paid"])
    if read_editor(page)["bank"] != team["bank"]:
        _type_money(page, 15, team["bank"])
    if team.get("chip") != "WC" and read_editor(page)["ft"] != team["free_transfers"]:
        page.locator("[role=combobox]:visible").filter(has_text=re.compile(r"^\s*\d\s*$")).last.click()
        page.get_by_role("option", name=str(team["free_transfers"]), exact=True).click()
        page.wait_for_timeout(500)


def _reload(page: Page) -> None:
    page.wait_for_timeout(3000)  # let the page send its changes
    page.reload()
    page.get_by_role("tab", name=re.compile("optimise", re.I)).wait_for(timeout=60000)
    page.wait_for_timeout(4000)


def sync_base_team(page: Page, team: dict[str, Any]) -> bool:
    """Enter the team if this sync has not been entered yet. Checks the result after reloading the page.

    False = Solio has not moved on to this gameweek yet, so the team can't be used now.
    On failure Solio's own version of the team is restored and BaseTeamError is raised.
    """
    state = _state()
    if state.get("synced_at") == team["synced_at"]:
        return True
    print("\nChecking Solio's base team against your FPL team...")
    open_editor(page)
    shown = read_editor(page)
    title_gw = int(re.search(r"GW(\d+)", shown["title"], re.I).group(1))
    if title_gw < team["gameweek"] - 1:
        print(f"  Solio is still on GW{title_gw + 1}; not using the FPL team for GW{team['gameweek']} yet.")
        _reload(page)
        return False
    if title_gw != team["gameweek"] - 1:
        raise BaseTeamError(f"Solio's base team is for GW{title_gw}, but the FPL team is for GW{team['gameweek']}")
    edited = state.get("gameweek") == team["gameweek"] and state.get("edited", False)

    if team.get("chip") == "FH":
        if edited:
            print("  Free hit: putting back the squad from the last deadline")
            reset(page)
        edited = False
    elif differences(shown, team):
        # Remember the edit before making it, so a crash halfway can't leave it unnoticed.
        STATE_FILE.write_text(json.dumps({"gameweek": team["gameweek"], "edited": True}), encoding="utf-8")
        try:
            enter_team(page, team)
            _reload(page)
            open_editor(page)
            left = differences(read_editor(page), team)
            if left:
                raise BaseTeamError("Solio did not save: " + ", ".join(left))
        except Exception as e:
            try:
                page.screenshot(path=str(DEBUG_DIR / f"base_team_error_{datetime.now():%Y%m%d_%H%M%S}.png"))
                reset(page)
            except Exception:
                _reload(page)
                open_editor(page)
                reset(page)
            page.wait_for_timeout(3000)
            STATE_FILE.write_text(json.dumps({"gameweek": team["gameweek"], "edited": False}), encoding="utf-8")
            raise e if isinstance(e, BaseTeamError) else BaseTeamError(f"{type(e).__name__}: {e}") from e
        edited = True
        print("  Base team updated and checked.")
    else:
        print("  Already the same.")
    STATE_FILE.write_text(json.dumps({"synced_at": team["synced_at"], "gameweek": team["gameweek"],
                                      "edited": edited}), encoding="utf-8")
    _reload(page)
    return True


def signature(team: dict[str, Any] | None) -> dict[str, Any] | None:
    """Stored with each result, so runs for different teams can be told apart."""
    if not team:
        return None
    s = _state()
    return {"edited": bool(s.get("edited")) and s.get("gameweek") == team["gameweek"], "chip": team.get("chip"),
            "players": sorted(p["name"] for p in team["players"])}


# ---------------------------------------------------------------- chips

def choose_chip(page: Page, chip: str, gameweek: int, timeout_s: int = 420) -> None:
    """On the open Optimise tab: make one chip plan, with this chip in this gameweek."""
    print(f"  Chip: {chip} in GW{gameweek}")
    page.get_by_role("button", name=re.compile("^customise$", re.I)).click()
    window = page.get_by_role("dialog").last
    window.get_by_text(re.compile("eligible gameweeks", re.I)).wait_for(timeout=10000)
    nones = window.get_by_role("button", name=re.compile("^none$", re.I))
    weeks = window.get_by_role("button", name=str(gameweek), exact=True)
    if nones.count() != len(CHIPS) or weeks.count() != len(CHIPS):
        raise BaseTeamError("Solio's chip window looks different than expected")
    for i in range(len(CHIPS)):
        nones.nth(i).click()
        page.wait_for_timeout(150)
    weeks.nth(CHIPS.index(chip)).click()
    page.wait_for_timeout(300)
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    page.get_by_role("button", name=re.compile("auto generate|generate more", re.I)).click()
    chip_plan_button(page).wait_for(timeout=timeout_s * 1000)
    if not page.get_by_text(re.compile(rf"^{chip}{gameweek}$")).count():
        raise BaseTeamError(f"Solio did not make a plan with {chip} in GW{gameweek}")


def chip_plan_button(page: Page):
    """With a chip plan ready, the big button says "Optimise 1 plans"."""
    return page.get_by_role("button", name=re.compile(r"optimise \d+ plans?", re.I)).last


LINEUP_JS = r"""
() => [...document.querySelectorAll('[style*="--shirt-box-height"] .font-extrabold span:not(.shrink-0)')]
        .filter(e => e.offsetParent !== null).map(e => e.textContent.trim()).filter(Boolean)
"""


def read_chip_squad(page: Page, gameweek: int, chip: str) -> list[str]:
    """After a solve: Solio's squad for a wildcard or free hit week (the plan tree only shows a number)."""
    node = page.locator(".react-flow__node-planNode").filter(has_text=re.compile(rf"GW{gameweek}\s*{chip}")).last
    node.get_by_text(f"GW{gameweek}", exact=True).first.click()  # not the buttons on top of the first gameweek
    page.wait_for_timeout(1500)
    page.get_by_role("tab", name=re.compile("lineup", re.I)).first.click()
    page.wait_for_timeout(2000)
    names = page.evaluate(LINEUP_JS)
    if len(names) != 15:
        raise BaseTeamError(f"expected 15 players in Solio's lineup, found {len(names)}")
    return names


def chip_transfers(squad: list[str], team: dict[str, Any]) -> list[dict[str, str]]:
    """What to change in your current FPL team to get Solio's squad, as [{"out", "in"}].

    Solio lists the squad in position order, in capitals; `names` in the team file gives the normal spelling.
    """
    def spelled(name: str, position: str) -> str:
        options = [n for n, p in team.get("names", []) if p == position and _fold(n) == _fold(name)]
        exact = [n for n in options if n.casefold() == name.casefold()]  # Muñoz is not Munoz
        return (exact or options or [name.title()])[0]

    new = [{"name": spelled(n, p), "position": p} for n, p in zip(squad, SLOTS)]
    current = [{"name": p["name"]} for pos in ("GK", "DEF", "MID", "FWD") for p in team["players"] if p["position"] == pos]
    return [{"out": current[slot]["name"], "in": p["name"]} for slot, p in plan_swaps(current, new)]
