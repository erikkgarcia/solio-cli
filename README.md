# Solio CLI

Command-line tool that runs a Fantasy Premier League transfer optimisation on
[Solio Analytics](https://fpl.solioanalytics.com/) and prints the plan. It can also send
it to your phone with [ntfy](https://ntfy.sh).

It opens Solio in a headless Chromium with your saved login, applies your solver settings, clicks
**Optimise** and reads the plan. As a notification it looks like this:

```
⚽ FPL GW17–28: 8 transfers · 765 pts

📅 GW17  ·  0/1 FT  ·  59 pts  ·  0.8 ITB
🔁 Roll

📅 GW18  ·  0/2 FT  ·  59.7 pts  ·  0.8 ITB
🔁 Roll

📅 GW19  ·  1/3 FT  ·  64.9 pts  ·  0.5 ITB
Rogers → Wirtz

📅 GW21  ·  2/4 FT  ·  62.2 pts  ·  0.3 ITB
Tavernier → Iwobi
Gibbs-White → Saka

...

📊 765 pts over GW17–28 (±45.9)
💰 Bank at the end £0.5
⚙️ horizon 12 GWs, preset Safe, disruption 75%, risk +0.00
```

The first gameweek also shows how close the decision is: `⚖️ Next best: Tavernier → Szoboszlai (2.6 pts behind)` is the best plan
with another move this week.

The solver's result is only a draft, and drafts disappear when the page reloads. Nothing is changed on
your Solio account, unless you use the optional [team file](#your-current-fpl-team-optional) or [What if?](#what-if).

## Which setup is for you?

| | Your own computer | A server that is always on |
|---|---|---|
| Good for | Running it yourself when you want a plan | A plan on your phone every day, without doing anything |
| Log in to Solio | `uv run solio-login --gui` (opens a window) | `scripts/solio-login-remote.sh` (you log in from a laptop, over Tailscale or SSH) |
| Run it | `uv run solio` | The same, or automatically with `scripts/setup_scheduled.sh` |
| What if? and chip plans | From the terminal | From the terminal |

Both start with [Installation](#installation) and [Logging in](#logging-in-to-solio). A server also needs [Scheduled runs](#scheduled-runs).
Once it works, try [What if?](#what-if) for uncertain players and matches, and `solio-chips` for your chips.

## Requirements

- Linux (tested on Debian 13), Python 3.12+, [uv](https://docs.astral.sh/uv/). It does not run on Windows itself; WSL and macOS may work but are not tested
- Chromium (`apt install chromium`). Without a system Chromium, run `uv run playwright install chromium` after the installation
- A Solio account (Google sign-in)
- Optional: the ntfy app on your phone

## Installation

```bash
git clone https://github.com/erikkgarcia/solio-cli.git
cd solio-cli
uv sync
cp .env.example .env && chmod 600 .env   # works as it is; for phone notifications, see below
```

### Phone notifications (optional)

Without this, `solio` prints the plan and saves it in `output/`. With scheduled runs it is recommended: otherwise you only see in the logs that
the login has expired or a run failed.

Pick a long random topic name (it works like a password: anyone who knows it can read
and post), put it in `.env` as `NTFY_TOPIC=...`, and subscribe to the same topic in the ntfy app.
Set `SOLIO_PLAN_MESSAGE=off` to get only the error messages, for example when another program reads `output/`.

| Server | In `.env` |
|---|---|
| The public one, `ntfy.sh` (default, no account needed) | `NTFY_TOPIC` |
| Your own | `NTFY_TOPIC`, `NTFY_URL=https://ntfy.example.com`, and `NTFY_TOKEN` if it requires a login. In the app, subscribe with "Use another server" |

Check it with `uv run solio --test-notify`.

## Logging in to Solio

Solio signs in with Google, and that can't be automated (passkeys, 2-step checks), so you log in
by hand once. The session is saved in `chrome_profile/` and reused by every run.

- **Machine with a screen:** `uv run solio-login --gui`, log in, wait for "Logged in".
- **Server without a screen:** `scripts/solio-login-remote.sh` starts Solio in a browser on the server that you control from another device
  (with noVNC). It prints the address and a one-time password; open it, log in, then press Enter in the terminal. Needs
  `apt install xvfb x11vnc novnc websockify chromium`. There are two ways to reach it:
  - **[Tailscale](https://tailscale.com)**, if the server has it: open the address on any device with Tailscale on.
  - **SSH tunnel**, used when there is no Tailscale (or with `--ssh`): run `ssh -L 6080:localhost:6080 user@server` on your laptop and open
    `http://localhost:6080/vnc.html` there.

  Don't open port 6080 to the internet: it gives control of a browser during your Google login. Passkeys don't work through the remote viewer:
  on Google's page choose **Try another way** and use your password. The noVNC on-screen keyboard is unreliable in iPhone Safari; a laptop is easier.
- **Check the login:** `uv run solio-login` (exit code 0 = logged in).

When the login expires, `solio` stops with exit code 2 and sends a high-priority ntfy alert (if set up).

## Usage

```bash
uv run solio                     # optimise with solver_settings.yaml, print the plan and send the notification (if set up)
uv run solio --no-notify         # optimise and print the plan only
uv run solio --no-solve          # send the most recent saved result again
uv run solio --gui               # show the browser (needs a screen)

# Override settings for one run
uv run solio --horizon 8 --ddp 0.5
uv run solio --preset safe       # Solio presets: default, "high risk", "low risk", optimistic, safe
uv run solio --risk -0.5         # -1 cautious .. 1 aggressive

uv run solio-parse               # print the most recent saved result
uv run solio-settings            # show the settings file
uv run solio-chips               # let Solio make and compare chip plans (a few minutes, only drafts)
uv run solio-chips --fixtures "FUL-LIV or IPS-CRY moves from GW30"   # the same for each likely way matches can move, one at a time
uv run solio-chips --compare "WC32 BB34 TC35 FH29" --compare "WC21 FH24 TC25 BB35" --match "FUL-LIV GW25"   # your own chip plans, with the transfers
uv run solio-whatif "Haaland out GW18-22: 15%"   # best move now when the future is uncertain, see below
uv run solio-minutes "Haaland out" "Saka 30"     # someone rested or on the bench in the coming gameweek: does the plan change?
uv run solio-market              # save expected goals and clean sheet odds per match (read-only)
```

`scripts/solio-run` is a small wrapper so `solio` can be run from any folder (make a link to it in
`~/.local/bin`).

## Solver settings

`solver_settings.yaml`; command-line options override it.

```yaml
timeout: 600                           # seconds to wait for Solio (a solve takes ~10-20 s)
horizon_weeks: 12                      # gameweeks to plan ahead: 1-19
preset:                                # optional: default, "high risk", "low risk", optimistic, safe
decision_disruption_probability: 0.75  # 0.0-1.0, higher = expect surprises, roll more transfers
risk_preference: 0.0                   # -1 cautious .. 0 balanced .. 1 aggressive
```

A preset is applied first; the slider values are then set on top of it. Leave a slider value out
(or use `--preset` on the command line without `--ddp`/`--risk`) to keep the preset's own value.

## What if?

`solio-whatif` builds branches in Solio, so the solver looks for the one best move now across several futures, plus a plan for each:

```bash
uv run solio-whatif "Haaland out GW18-22: 15%" "Saka back: GW20 20%, GW21 40%, GW22 25%, GW23 15%"
uv run solio-whatif "Man Utd weaker by 20%: 30%"    # scores 20% less, concedes 20% more; or "stronger by"
uv run solio-whatif "FUL-LIV or IPS-CRY moves from GW30"   # matches that may move, see below
uv run solio-whatif --show "..."                    # only show the combinations
```

- Looser wording works too: `gross injured gw19 to 22 15%`, `Man United worse: 30%` (20% weaker unless you say how much). Names are checked against
  the player list from your last `solio` run (`save_projections`); a misspelled name gives a suggestion, never a guess.
- All combinations are made (8 in the first example), weighted by how likely they are. Branches split in the gameweek where you would find out.
- Afterwards it checks whether the move now changes if a scenario were certain (`--no-checks` skips that).
- Branches are saved in **your Solio account** while it runs, then removed, and the plan is compared with how it was. If it is interrupted, the
  next run cleans up (or `--clean`). If your plan already has branches, nothing is changed.
- 8 branches take about 7 minutes plus 2-3 minutes per check; 16 take about 18 minutes without checks. The maximum is 16 (`--max`).
- Matches that may move: Solio's fixture board shows how likely each gameweek is, and every `solio` run saves that in `output/fixture_chances.json`.
  Solio's own projections count such a match as certain in one gameweek. `"MCI-MUN moves"` uses the saved percentages, `"MCI-MUN: GW26 40%, GW30 60%"`
  your own. Matches are often linked: when a cup final clashes with a gameweek, each semi-final moves exactly one match. Write that as
  `"FUL-LIV or IPS-CRY moves from GW30"`. A club never gets two moved matches in one gameweek.
- Something that happens in the coming gameweek itself can't be part of a branch. Someone who may not play then can be added with the gameweek, like
  `"Haaland 80% out GW18"` (all forms below). It changes the minutes in every branch, so it adds no combinations. Without later uncertainties, use `solio-minutes`:

### Someone may not play in the coming gameweek

```bash
uv run solio-minutes "Haaland out"               # 0 minutes
uv run solio-minutes "Haaland 30" "Saka 60"      # expected minutes; "Haaland from the bench" = 30
uv run solio-minutes "Haaland 80% out"           # 80% chance that he doesn't play, else as Solio has it; also "80% from the bench"
uv run solio-minutes "Haaland 50/50/35"          # Solio's own three chances: plays / on after about 60 minutes / full 90
```

No branches: the plan is solved twice (about a minute), with Solio's own minutes and with yours, so you see if your move changes. With few minutes a player
comes on but doesn't reach 60 minutes. The minutes are changed in **your Solio account** while it runs and reset afterwards; if it is interrupted, the next
run of any command resets them (or `--clean`). If you changed projections in Solio yourself, nothing is done.

## Your current FPL team (optional)

Solio plans from your squad at the last deadline. To include transfers made since then, set
`SOLIO_TEAM_FILE=/path/to/team.json` in `.env` and let another program write that file (format: docstring of
`src/solio_cli/base_team.py`). Before a run, `solio` then:

- enters the squad, purchase prices, bank and free transfers as the **base team in your Solio account**, once per
  new `synced_at`, and checks it after reloading. If that fails, Solio's own version is restored and you get an
  alert instead of a plan.
- plans with the chip you have active this gameweek. On a **free hit** the base team is left alone, because
  your old squad comes back.

## Scheduled runs

`scripts/setup_scheduled.sh` installs systemd user timers (default 10:00 and 18:00 every day) and
enables lingering, so the runs also happen when you're not logged in:

```bash
scripts/setup_scheduled.sh                       # or: --morning 08:00 --evening 20:00
systemctl --user list-timers | grep solio
journalctl --user -u solio-cli                   # output of the runs
```

Each run also writes `logs/scheduled_run_<time>.log` (the last 30 are kept). Problems (expired
login, site changed) arrive as ntfy alerts, if you set that up.

## Output files

| Path | What |
|---|---|
| `output/results_<time>.json` | The plan as data (gameweeks, transfers, points, bank, settings), the two next-best moves (`alternatives`) and Solio's biggest bets and weak spots of your team as it is (`analysis`) |
| `output/projections_<time>.csv` | Solio's expected minutes and points per player (only with `save_projections: true`) |
| `output/fixtures.csv` | Expected goals and clean sheet chance per team and gameweek (only with `save_projections: true`) |
| `output/set_pieces.json` | Share of corners and free kicks each player takes, at most once a day (same setting) |
| `output/results_<time>.html` / `.png` | Snapshot of the Solio page after the solve |
| `output/fixture_chances.json` | Matches that may move, and how likely each gameweek is |
| `output/whatif_<time>.json` | Best move now and the plan per branch |
| `output/minutes_<time>.json` | The plan with normal and with changed minutes |
| `output/market.json` | Latest market data and its changes over 1 day and 8 hours |
| `debug/solve_error_<time>.png` | Screenshot when a run fails |
| `logs/` | Scheduled run logs |

## How it works

Site layout as of December 2026 (details in the docstring of `src/solio_cli/solve.py`):

1. Open Solio with the saved profile. Logged out = a **Continue with Google** box appears.
2. **Optimise** tab: minimise the lineup overlay, set the horizon (`N GWs` button → slider), click
   a preset, set the **Disruption Probability** / **Risk Preference** sliders with the keyboard.
3. Click **Optimise**. The **Plans** tab shows the draft as *Running*, then *COMPLETE*.
4. Read the draft's chain of gameweek boxes (React Flow nodes linked by edges) and the Plans table.

If Solio changes its layout, the run fails with a screenshot in `debug/` (and an ntfy alert); the
selectors to update are all in `solve.py` and `login.py`.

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
  live.py       # `--live` for solio-whatif/solio-chips: pictures of the browser in output/live.jpg while someone is watching, the step in output/live.txt, and stopping with output/live.stop
  market.py     # `solio-market`, reads the market data page
  fixtures.py   # the fixture board: matches that may move
  minutes.py    # `solio-minutes`, other minutes in the coming gameweek
  whatif.py     # `solio-whatif`, branches for uncertain players and teams
  parser.py     # result data + text summary
  notify.py     # ntfy notification
  settings.py   # solver_settings.yaml
  browser.py    # Chromium with the persistent profile
scripts/        # login helper, scheduler setup, wrappers
legacy/         # old email delivery and old-site exploration scripts (not used)
```

## License

MIT, see [LICENSE](LICENSE).
