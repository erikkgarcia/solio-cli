# Running it on a server

[← Back to the front page](../README.md)

First follow [Requirements](../README.md#requirements) and [Installation](../README.md#installation). Then log in, set up
[phone notifications](../README.md#phone-notifications-optional) and turn on the scheduled runs.

## Logging in without a screen

```bash
sudo apt install xvfb x11vnc novnc websockify chromium
scripts/solio-login-remote.sh
```

This starts Solio in a browser on the server that you control from another device (with noVNC). It prints the address and a one-time password. Open it, log
in, then press Enter in the terminal. There are two ways to reach it, and the script says what to do:

- **[Tailscale](https://tailscale.com)**, if the server has it: open the address on any device with Tailscale on.
- **SSH tunnel**, used when there is no Tailscale (or with `--ssh`): run `ssh -L 6080:localhost:6080 user@server` on your laptop and open
  `http://localhost:6080/vnc.html` there.

Good to know:

- **Don't open port 6080 to the internet:** it gives control of a browser during your Google login.
- Passkeys don't work this way. On Google's page choose **Try another way** and use your password.
- The on-screen keyboard is unreliable in iPhone Safari; a laptop is easier.
- `uv run solio-login` checks the login (exit code 0 = logged in). When it expires, `solio` stops with exit code 2 and sends a notification, if you set that up.

## Scheduled runs

`scripts/setup_scheduled.sh` installs systemd user timers (default 10:00 and 18:00 every day) and
enables lingering, so the runs also happen when you're not logged in:

```bash
scripts/setup_scheduled.sh                       # or: --morning 08:00 --evening 20:00
systemctl --user list-timers | grep solio
journalctl --user -u solio-cli                   # output of the runs
```

To stop them: `systemctl --user disable --now solio-cli-morning.timer solio-cli-evening.timer`.

Each run also writes `logs/scheduled_run_<time>.log` (the last 30 are kept). Problems (expired
login, site changed) arrive as
notifications. Without those, you only see them in the logs.

## Your own ntfy server

In `.env`:

```bash
NTFY_URL=https://ntfy.example.com   # without the topic
NTFY_TOPIC=your-topic
NTFY_TOKEN=tk_...                   # only if the server requires a login
```

In the ntfy app, subscribe with "Use another server". Check it with `uv run solio --test-notify`.

Set `SOLIO_PLAN_MESSAGE=off` to get only the error messages, for example when another program reads `output/`.

## Run it from any folder

`scripts/solio-run` is a small wrapper for that. Make a link to it: `ln -s "$PWD/scripts/solio-run" ~/.local/bin/solio`

## Your current FPL team (optional)

Solio plans from your squad at the last deadline. To include transfers made since then, set
`SOLIO_TEAM_FILE=/path/to/team.json` in `.env` and let another program write that file (format: docstring of
[`base_team.py`](../src/solio_cli/base_team.py)). Before a run, `solio` then:

- enters the squad, purchase prices, bank and free transfers as the **base team in your Solio account**, once per
  new `synced_at`, and checks it after reloading. If that fails, Solio's own version is restored and you get an
  alert instead of a plan.
- plans with the chip you have active this gameweek. On a **free hit** the base team is left alone, because
  your old squad comes back.
