# How it works

[← Back to the front page](../README.md)

Solio has no public API that this tool knows of, so it uses the website like a person would, in a hidden browser.

## A normal run

Site layout as of December 2026 (details in the docstring of [`solve.py`](../src/solio_cli/solve.py)):

1. Open Solio with the saved profile. Logged out = a **Continue with Google** box appears.
2. **Optimise** tab: minimise the lineup overlay, set the horizon (`N GWs` button → slider), click
   a preset, set the **Disruption Probability** / **Risk Preference** sliders with the keyboard.
3. Click **Optimise**. The **Plans** tab shows the draft as *Running*, then *COMPLETE*.
4. Read the draft's chain of gameweek boxes (React Flow nodes linked by edges) and the Plans table.

## When Solio changes its website

Most buttons, tabs and sliders are found by their visible name, so moving them is usually fine. Renaming them, or rebuilding the page, can break a feature. A few
things depend on the position on the screen: dragging matches, and choosing a player in the projections table.

The main steps stop with an error instead of guessing, usually with a screenshot in `debug/`. A failed `solio` run also sends a notification, if you set that
up. What to update:

| Part | File |
|---|---|
| Login | `login.py` |
| Settings, solving, reading the plan | `solve.py` |
| The plan tree | `plan.py` |
| Making branches, players, team strength | `edits.py` |
| Removing branches and locks, resetting minutes | `cleanup.py` |
| Minutes in the coming gameweek | `minutes.py` |
| Locked and banned players | `limits.py` |
| Matches that may move | `fixtures.py` |
| Chip plans | `chips.py` |
| Entering your FPL team | `base_team.py` |

## Output files

| Path | What |
|---|---|
| `output/results_<time>.json` | The plan as data (gameweeks, transfers, points, bank, settings), the two next-best moves (`alternatives`) and Solio's biggest bets and weak spots of your team as it is (`analysis`) |
| `output/projections_<time>.csv` | Solio's expected minutes and points per player (only with `save_projections: true`) |
| `output/fixtures.csv` | Expected goals and clean sheet chance per team and gameweek (only with `save_projections: true`) |
| `output/set_pieces.json` | Share of corners and free kicks each player takes, at most once a day (same setting) |
| `output/results_<time>.html` / `.png` | Snapshot of the Solio page after the solve (the web pages of the last 20 runs are kept) |
| `output/fixture_chances.json` | Matches that may move, and how likely each gameweek is |
| `output/whatif_<time>.json` | Best move now and the plan per branch |
| `output/minutes_<time>.json` | The plan with normal and with changed minutes |
| `output/cost_<time>.json` | What it costs to keep or avoid players, with the plans |
| `output/market.json` | Latest market data and its changes over 1 day and 8 hours |
| `output/chips_<time>.json` / `compare_<time>.json` | Chip plans made by Solio / your own, with the transfers |
| `debug/` | Screenshots of failed runs |
| `logs/` | Scheduled run logs |

## Project layout

```
src/solio_cli/
  main.py       # the `solio` command
  login.py      # login check, `solio-login`
  base_team.py  # optional: enters your current FPL team, plans around an active chip
  solve.py      # drives the Solio page, reads the result
  insight.py    # next-best moves, biggest bets and weak spots (part of `solio`)
  extras.py     # fixture projections and set-piece takers (part of `solio`)
  chips.py      # `solio-chips`, compares chip plans
  live.py       # `--live`: lets another program show what the hidden browser does
  market.py     # `solio-market`, reads the market data page
  fixtures.py   # the fixture board: matches that may move
  minutes.py    # `solio-minutes`, other minutes in the coming gameweek
  cost.py       # `solio-cost`, what it costs to keep or avoid a player
  limits.py     # Solio's window for locked and banned players
  whatif.py     # `solio-whatif`, the best move now when the future can go several ways
  scenarios.py  # reads what you write, like "Haaland out GW20-23: 15%"; player and club names
  branches.py   # which combinations are possible, and the branches they need
  plan.py       # the plan tree on the page: reading, clicking, solving
  edits.py      # makes the branches in Solio and changes players, teams and matches in them
  cleanup.py    # puts your plan back, also after an interrupted run
  parser.py     # result data + text summary
  notify.py     # ntfy notification
  settings.py   # solver_settings.yaml
  browser.py    # Chromium with the persistent profile
scripts/        # login helper, scheduler setup, wrappers
docs/           # these pages
tests/          # `uv run python -m unittest discover -s tests`, without a browser
legacy/         # old email delivery and old-site exploration scripts (not used)
```
