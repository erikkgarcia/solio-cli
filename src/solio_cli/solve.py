"""Run an optimisation on fpl.solioanalytics.com and read the result.

Site layout (mapped Dec 2026):
- Right side has tabs LINEUP / PROJECTIONS / OPTIMISE / PLANS / FIXTURES.
- The lineup overlay covers the plan tree; it has a button "Minimise lineup".
- Horizon = button "N GWs" -> popover with a range slider (1-19).
- OPTIMISE tab: preset cards (DEFAULT, HIGH RISK, LOW RISK, OPTIMISTIC, SAFE, CUSTOM), sliders
  "Risk Preference" (-1..1) and "Disruption Probability" (0..1), step 0.05, and a big
  "Optimise" button bottom right.
- After clicking it the PLANS tab opens; the draft shows "Running", then "COMPLETE".
- The result is a chain of react-flow nodes (one planNode per gameweek, then evaluation nodes),
  linked by edges labelled "Edge from <id> to <id>". The PLANS table lists saved plans and the draft.
- Drafts are not stored: they disappear when the page reloads. Nothing is applied to the account.
"""

import json
import re
import time
from datetime import datetime
from typing import Any

from playwright.sync_api import Locator, Page

from . import base_team
from .config import DEBUG_DIR, OUTPUT_DIR

PRESETS = ["default", "high risk", "low risk", "optimistic", "safe"]


class SolveError(Exception):
    """Something on the Solio page did not look or behave as expected."""


# ---------------------------------------------------------------- helpers

def _set_slider(page: Page, slider: Locator, value: float) -> float:
    """Set a range slider with the keyboard. Returns the new value.

    get_by_role('slider') matches the <input type=range> itself, so min/max/step are on it.
    """
    inp = slider
    lo = float(inp.get_attribute("min") or 0)
    hi = float(inp.get_attribute("max") or 1)
    step = float(inp.get_attribute("step") or 1)
    value = max(lo, min(hi, value))
    start = float(inp.get_attribute("aria-valuenow") or inp.input_value())
    direct, home = round((value - start) / step), round((value - lo) / step)
    inp.focus()
    if home < abs(direct):
        page.keyboard.press("Home")
        direct = home
    for _ in range(abs(direct)):
        page.keyboard.press("ArrowRight" if direct > 0 else "ArrowLeft")
    time.sleep(0.3)
    return float(inp.get_attribute("aria-valuenow") or inp.input_value())


def _labelled_slider(page: Page, label: str) -> Locator:
    """Find the slider whose surrounding block starts with `label` (e.g. 'Disruption Probability')."""
    sliders = page.get_by_role("slider")
    for i in range(sliders.count()):
        s = sliders.nth(i)
        text = s.evaluate(
            """e => { let p = e; for (let k = 0; k < 8 && p; k++) { p = p.parentElement;
                       const t = (p && p.innerText || '').trim(); if (t) return t; } return ''; }"""
        )
        if text.lower().startswith(label.lower()):
            return s
    raise SolveError(f"Slider '{label}' not found on the Optimise tab")


def _screenshot(page: Page, name: str) -> None:
    try:
        path = DEBUG_DIR / f"{name}_{datetime.now():%Y%m%d_%H%M%S}.png"
        page.screenshot(path=str(path))
        print(f"Screenshot saved: {path}")
    except Exception:
        pass


# ---------------------------------------------------------------- steps

def open_optimise_tab(page: Page) -> None:
    page.get_by_role("tab", name="OPTIMISE").click()
    time.sleep(1.5)
    lineup = page.get_by_role("button", name="Minimise lineup")
    if lineup.count() and lineup.first.is_visible():
        lineup.first.click()
        time.sleep(1)


def set_horizon(page: Page, weeks: int) -> int:
    button = page.get_by_role("button", name=re.compile(r"^\d+ GWs?$"))
    if not button.count():
        raise SolveError("Horizon button ('N GWs') not found")
    button.first.click()
    time.sleep(1)
    popover = page.locator('[role="dialog"]').filter(has=page.get_by_role("slider"))
    if not popover.count():
        raise SolveError("Horizon slider did not open")
    got = int(_set_slider(page, popover.first.get_by_role("slider").first, weeks))
    page.keyboard.press("Escape")
    time.sleep(0.5)
    return got


def apply_settings(page: Page, settings: dict[str, Any]) -> dict[str, Any]:
    """Apply horizon / preset / sliders. Returns what the page shows afterwards."""
    print("\nApplying solver settings...")
    open_optimise_tab(page)

    preset = (settings.get("preset") or "").strip().lower()
    if preset:
        if preset not in PRESETS:
            raise SolveError(f"Unknown preset '{preset}' (choose from: {', '.join(PRESETS)})")
        print(f"  Preset: {preset}")
        page.get_by_role("button", name=re.compile(rf"^{re.escape(preset)}\b", re.I)).first.click()
        time.sleep(1)

    if settings.get("horizon_weeks") is not None:
        got = set_horizon(page, int(settings["horizon_weeks"]))
        print(f"  Horizon: {got} GWs")
        if got != int(settings["horizon_weeks"]):
            print(f"  (asked for {settings['horizon_weeks']}, the site allows {got})")

    ddp = settings.get("decision_disruption_probability")
    if ddp is not None:
        got = _set_slider(page, _labelled_slider(page, "Disruption Probability"), float(ddp))
        print(f"  Disruption probability: {got:.0%}")

    risk = settings.get("risk_preference")
    if risk is not None:
        got = _set_slider(page, _labelled_slider(page, "Risk Preference"), float(risk))
        print(f"  Risk preference: {got:+.2f}")

    return read_settings(page)


def read_settings(page: Page) -> dict[str, Any]:
    """Read the settings the page is actually using."""
    out: dict[str, Any] = {}
    try:
        txt = page.get_by_role("button", name=re.compile(r"^\d+ GWs?$")).first.inner_text()
        out["horizon_weeks"] = int(re.search(r"\d+", txt).group())
    except Exception:
        pass
    for key, label in (("decision_disruption_probability", "Disruption Probability"),
                       ("risk_preference", "Risk Preference")):
        try:
            out[key] = float(_labelled_slider(page, label).get_attribute("aria-valuenow"))
        except Exception:
            pass
    return out


def click_optimise(page: Page) -> None:
    buttons = page.get_by_role("button", name=re.compile(r"^optimise$", re.I))
    if not buttons.count():
        raise SolveError("Optimise button not found")
    big = buttons.last  # the big one at the bottom of the Optimise tab
    if big.is_disabled():
        raise SolveError("Optimise button is disabled")
    print("Clicking Optimise...")
    big.click()


def wait_for_completion(page: Page, timeout_s: int) -> None:
    print(f"Waiting for the solve to finish (max {timeout_s} s)...")
    start = time.time()
    complete = page.get_by_text(re.compile(r"^complete$", re.I))
    running = page.get_by_text(re.compile(r"^running$", re.I))
    failed = page.get_by_text(re.compile(r"^(failed|error)$", re.I))
    while time.time() - start < timeout_s:
        page.wait_for_timeout(2000)  # unlike time.sleep, this lets --live go on
        if failed.count():
            raise SolveError("Solio reports the solve FAILED")
        if complete.count() and not running.count():
            print(f"Solve complete after {time.time() - start:.0f} s.")
            page.wait_for_timeout(2000)  # let the tree finish drawing
            return
    raise SolveError(f"Solve did not finish within {timeout_s} s")


EXTRACT_JS = r"""
() => {
  const q = (root, s) => [...root.querySelectorAll(s)];
  const num = t => { const m = (t || '').replace(/−/g, '-').match(/-?\d+(\.\d+)?/); return m ? parseFloat(m[0]) : null; };

  // ---- flow graph
  const nodes = Object.fromEntries(q(document, '.react-flow__node').map(n => [n.dataset.id, n]));
  const next = {};
  for (const e of q(document, '.react-flow__edge')) {
    const m = (e.getAttribute('aria-label') || '').match(/^Edge from (\S+) to (\S+)$/);
    if (m) (next[m[1]] = next[m[1]] || []).push(m[2]);
  }
  const isDraftStart = n => /(^|\n)#\d+\n/.test(n.innerText) && /COMPLETE/i.test(n.innerText);
  const start = q(document, '.react-flow__node-planNode').find(isDraftStart);
  const gameweeks = []; let evaluation = null;
  if (start) {
    let cur = start.dataset.id; const seen = new Set();
    while (cur && !seen.has(cur)) {
      seen.add(cur);
      const n = nodes[cur];
      if (n && n.classList.contains('react-flow__node-planNode')) {
        // Lines as shown on screen: GW16, 68.9, pts, -3, +20, Out, In, ..., £0.1, 2/2, #1, COMPLETE, ...
        const lines = n.innerText.split('\n').map(x => x.trim()).filter(Boolean);
        const gw = lines.find(x => /^GW\d+$/.test(x));
        const pts = n.querySelector('.text-xl');
        const iPts = lines.indexOf('pts');
        const signed = lines.slice(iPts + 1).filter(x => /^[+\-−]\d+(\.\d+)?$/.test(x)).slice(0, 2);
        const transfers = []; let pendingOut = null;
        for (const s of q(n, 'span.truncate')) {
          const name = s.innerText.trim();
          if (!name) continue;
          if (s.classList.contains('text-faint-foreground')) pendingOut = name;
          else if (pendingOut) { transfers.push({out: pendingOut, in: name}); pendingOut = null; }
        }
        const bank = lines.find(x => /^£-?\d/.test(x));
        const ft = lines.find(x => /^\d+\s*\/\s*\d+$/.test(x));
        const names = new Set(transfers.flatMap(x => [x.out, x.in]));
        const extra = lines.filter(x => x !== gw && x !== 'pts' && x !== bank && x !== ft && !names.has(x)
                                  && !/^[+\-−]?\d+(\.\d+)?%?$/.test(x) && !/^#\d+$/.test(x)
                                  && !/^(complete|alternative|running|queued)$/i.test(x));
        gameweeks.push({gameweek: gw, points: pts ? num(pts.innerText) : null,
                        low: signed.length > 0 ? num(signed[0]) : null,
                        high: signed.length > 1 ? num(signed[1]) : null,
                        bank: bank || '', free_transfers: ft || '', transfers, extra});
      } else if (n && n.classList.contains('react-flow__node-evaluationNode')) {
        const lines = n.innerText.split('\n').map(x => x.trim()).filter(Boolean);
        evaluation = {points: num(lines[0]), bank: lines.find(x => /^£/.test(x)) || '', raw: lines};
        break;
      }
      const nx = (next[cur] || []).filter(x => !seen.has(x));
      cur = nx[0];
    }
  }

  // ---- PLANS table
  const saved = []; let draft = null; let section = '';
  for (const tr of q(document, 'tr')) {
    const cells = q(tr, 'td,th').map(c => c.innerText.trim().replace(/\n+/g, ' / '));
    const joined = cells.join(' ');
    if (/SAVED IN THE TREE/i.test(joined)) { section = 'saved'; continue; }
    if (/DRAFTS FROM THE SOLVER/i.test(joined)) { section = 'drafts'; continue; }
    if (cells.length < 8 || !section) continue;
    const row = {plan: cells[1], gws: cells[2], points: num(cells[3]), risk: cells[4], chips: cells[5],
                 move: cells[6], transfers: num(cells[7])};
    if (section === 'saved') saved.push(row);
    else if (!draft) draft = row;
    if (section === 'drafts') section = '';  // stop after the first draft row
  }
  return {gameweeks, evaluation, draft, saved, found_start: !!start};
}
"""


def extract_results(page: Page) -> dict[str, Any]:
    data = page.evaluate(EXTRACT_JS)
    if not data.get("found_start") or not data.get("gameweeks"):
        raise SolveError("Could not find the solver's draft plan in the plan tree")
    if not data.get("evaluation"):
        raise SolveError("Could not find the plan's total (evaluation node)")
    return data


def save_projections(page: Page, stamp: str) -> None:
    """Download Solio's points projections (CSV). Extra: a failure never stops the run."""
    try:
        page.get_by_role("tab", name=re.compile("projections", re.I)).first.click()
        button = page.get_by_role("button", name=re.compile("download points projections", re.I)).first
        with page.expect_download(timeout=30000) as download:
            button.click()
        file = OUTPUT_DIR / f"projections_{stamp}.csv"
        download.value.save_as(str(file))
        print(f"Projections saved: {file}")
    except Exception as e:
        print(f"(Projections not saved: {type(e).__name__})")


def remove_old_pages(keep: int = 20) -> None:
    """The saved web pages are large and only useful to find out why a recent run went wrong."""
    for file in sorted(OUTPUT_DIR.glob("results_*.html"))[:-keep]:
        file.unlink(missing_ok=True)


def run_solve_on_page(page: Page, settings: dict[str, Any], team: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply settings, optimise, read the result and save it. Page must be open and logged in.

    team = your current FPL team (see base_team.py); it is entered in Solio first.
    """
    from .extras import save_fixtures, save_set_pieces
    from .fixtures import save_chances
    from .insight import read_alternatives, read_analysis
    from .whatif import clean_up  # here, because whatif uses this module

    try:
        clean_up(page)  # normally nothing: branches left by an interrupted `solio-whatif`
        if team and not base_team.sync_base_team(page, team):
            team = None
        chip = (team or {}).get("chip")
        used = apply_settings(page, settings)
        analysis = read_analysis(page)
        open_optimise_tab(page)
        if chip:
            base_team.choose_chip(page, chip, team["gameweek"])
            base_team.chip_plan_button(page).click()
        else:
            click_optimise(page)
        wait_for_completion(page, int(settings.get("timeout", 600)))
        data = extract_results(page)
        if chip in ("WC", "FH"):  # the plan tree only says "8/15" for these weeks
            squad = base_team.read_chip_squad(page, team["gameweek"], chip)
            data["gameweeks"][0]["transfers"] = base_team.chip_transfers(squad, team)
        data["base_team"] = base_team.signature(team)
        data["analysis"] = analysis
    except Exception:
        _screenshot(page, "solve_error")
        raise

    draft = data.get("draft") or {}
    plan_name = draft.get("plan", "")
    if " / " in plan_name:
        used["preset"] = plan_name.split(" / ", 1)[1]
    data["settings"] = used
    data["alternatives"] = []
    data["created"] = datetime.now().isoformat(timespec="seconds")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_file = OUTPUT_DIR / f"results_{stamp}.json"
    json_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUTPUT_DIR / f"results_{stamp}.html").write_text(page.content(), encoding="utf-8")
    try:
        page.screenshot(path=str(OUTPUT_DIR / f"results_{stamp}.png"))
    except Exception:
        pass
    print(f"Results saved: {json_file}")
    remove_old_pages()
    if settings.get("save_projections"):
        save_projections(page, stamp)
    if not chip:  # last, so that a problem here can't touch the plan itself
        data["alternatives"] = read_alternatives(page, data, extract_results)
        json_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    if settings.get("save_projections"):
        save_fixtures(page)
        save_chances(page)
        save_set_pieces(page)
    return {"output_file": json_file, "data": data}
