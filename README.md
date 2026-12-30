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

The solver's result is only a draft: `solio` changes nothing in your Solio account, unless you use the optional [team file](docs/server.md#your-current-fpl-team-optional).
[What if? and chip plans](docs/what-if.md) sometimes make temporary changes there, and put them back afterwards.

**More:** [What if? and chip plans](docs/what-if.md) · [Running it on a server](docs/server.md) · [How it works, output files](docs/how-it-works.md)

## Which setup is for you?

| | Your own computer | A server that is always on |
|---|---|---|
| Good for | Running it yourself when you want a plan | A plan on your phone every day, without doing anything |
| Log in to Solio | `uv run solio-login --gui` (opens a window) | `scripts/solio-login-remote.sh` (you log in from a laptop, over Tailscale or SSH) |
| Run it | `uv run solio` | The same, or [automatically](docs/server.md#scheduled-runs) |
| What if? and chip plans | From the terminal | From the terminal |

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

## Log in and get your first plan

Solio signs in with Google, and that can't be automated, so you log in by hand once. The login is saved in `chrome_profile/` (treat that folder like a
password) and used by every run.

```bash
uv run solio-login --gui         # log in and wait for "Logged in". Server without a screen: see docs/server.md
uv run solio                     # your first plan, after about a minute
```

When the login expires, `solio` stops and says so: log in again the same way. `uv run solio-login` checks the login.

## Phone notifications (optional)

Without this, `solio` prints the plan and saves it in `output/`.

1. Pick a long random topic name. It works like a password: anyone who knows it can read and post.
2. Put it in `.env` as `NTFY_TOPIC=...`, and subscribe to the same topic in the ntfy app.
3. Check it with `uv run solio --test-notify`.

This uses the public server `ntfy.sh`, which needs no account. [Your own ntfy server](docs/server.md#your-own-ntfy-server) works too.

## Usage

```bash
uv run solio                     # optimise, print the plan and send the notification (if set up)
uv run solio --no-notify         # print the plan only
uv run solio --no-solve          # show and send the most recent saved result again
uv run solio --gui               # show the browser (needs a screen)

# Other settings for one run
uv run solio --horizon 8 --ddp 0.5
uv run solio --preset safe       # Solio presets: default, "high risk", "low risk", optimistic, safe
uv run solio --risk -0.5         # -1 cautious .. 1 aggressive
```

| Question | Command |
|---|---|
| Does my move change if someone may not play in the coming gameweek? | `uv run solio-minutes "Haaland 80% out"` |
| What is the best move now if later gameweeks are uncertain? | `uv run solio-whatif "Haaland out GW20-23: 15%"` |
| How many points does it cost to keep someone, or never buy someone? | `uv run solio-cost "keep Haaland" "avoid Saka"` |
| When should I use my chips? | `uv run solio-chips` |
| How likely are goals and clean sheets per match? | `uv run solio-market` (read-only, saved in `output/market.json`) |

The first four are explained in [What if? and chip plans](docs/what-if.md).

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

## License

MIT, see [LICENSE](LICENSE).
