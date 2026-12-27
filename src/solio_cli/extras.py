"""Extra data saved after a normal run, read-only: expected goals per fixture, and who takes the set pieces.

output/fixtures.csv      Solio's own download: per team and gameweek G (goals), GC (conceded), CS (clean sheet chance 0-1), OPP
output/set_pieces.json   {"read": time, "players": [{"name", "minutes", "free_kicks", "direct", "left", "right", "penalties"}]}
                         shares in % of the team's, penalties = taken per 90 minutes
Both files are replaced each time. A problem here is printed and never stops the run.
"""

import json
import os
import re
import time
from datetime import datetime
from typing import Any

from playwright.sync_api import Page

from .config import OUTPUT_DIR

SET_PIECES_URL = "https://fpl.solioanalytics.com/players?statsView=table&lens=set-pieces"
SET_PIECES_HOURS = 20  # they only change after matches
COLUMNS = {"Player": "name", "Mins": "minutes", "Crossed FKs": "free_kicks", "DFK shots": "direct", "LHS corners": "left",
           "RHS corners": "right", "Pens taken/90": "penalties"}


def save_fixtures(page: Page) -> None:
    try:
        page.get_by_role("tab", name="FIXTURES").click(timeout=10000)
        page.locator('button[aria-label="Filter by gameweek"]:visible').first.click(timeout=10000)
        last = page.get_by_role("dialog").locator('input[type="range"]').nth(1)  # standard is only 5 gameweeks
        last.wait_for(state="attached", timeout=10000)
        last.focus()
        page.keyboard.press("End")
        page.wait_for_timeout(800)
        page.keyboard.press("Escape")
        page.locator('button[aria-label="Download fixture projections"]:visible').first.click(timeout=10000)
        with page.expect_download(timeout=20000) as download:
            page.get_by_text(re.compile("^download all metrics$", re.I)).first.click(timeout=10000)
        temp = OUTPUT_DIR / "fixtures.tmp"
        download.value.save_as(str(temp))
        if not re.match(r"﻿?ID,Team,Abbr,\d+_GD,", temp.read_text(encoding="utf-8")):
            raise ValueError("unexpected columns")
        os.replace(temp, OUTPUT_DIR / "fixtures.csv")
        print("Fixture projections saved.")
    except Exception as e:
        print(f"(Fixture projections not saved: {type(e).__name__})")


def parse_rows(head: list[str], rows: list[list[str]]) -> list[dict[str, Any]]:
    """Cells as text -> players. ValueError = the columns are not the expected ones."""
    where = {ours: head.index(theirs) for theirs, ours in COLUMNS.items()}
    out = []
    for r in rows:
        p = {k: r[n].strip() for k, n in where.items()}
        numbers = {k: float(v.rstrip("%") or 0) if re.fullmatch(r"(\d+(\.\d+)?%?)?", v) else 0.0 for k, v in p.items() if k != "name"}
        if p["name"]:
            out.append({"name": p["name"], **numbers})
    return out


ROWS_JS = "() => [...document.querySelectorAll('table tr')].map(r => [...r.children].map(c => c.innerText || c.textContent))"


def save_set_pieces(page: Page) -> None:
    """Leaves the planning page, so this must be the last step."""
    file = OUTPUT_DIR / "set_pieces.json"
    if file.exists() and time.time() - file.stat().st_mtime < SET_PIECES_HOURS * 3600:
        return
    try:
        page.goto(SET_PIECES_URL, wait_until="domcontentloaded")
        page.locator("table tr").nth(5).wait_for(state="attached", timeout=30000)
        page.wait_for_timeout(2500)
        box = page.locator("canvas").first.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 200)
        head, found = [], {}
        for _ in range(60):  # the table only holds the rows on the screen
            head, *rows = page.evaluate(ROWS_JS)
            before = len(found)
            found.update({r[0]: r for r in rows if r and r[0].strip()})
            if len(found) == before and before:
                break
            page.mouse.wheel(0, 600)
            page.wait_for_timeout(350)
        players = parse_rows([h.strip() for h in head], list(found.values()))
        if len(players) < 40:
            raise ValueError("too few players")
        temp = file.with_suffix(".tmp")
        temp.write_text(json.dumps({"read": datetime.now().astimezone().isoformat(timespec="seconds"), "players": players},
                                   ensure_ascii=False, indent=0), encoding="utf-8")
        os.replace(temp, file)
        print(f"Set-piece takers saved ({len(players)} players).")
    except Exception as e:
        print(f"(Set-piece takers not saved: {type(e).__name__}: {str(e)[:80]})")
