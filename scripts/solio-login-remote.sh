#!/bin/bash
# Open Solio (or another URL) in a browser on this server that you can control from a phone or
# laptop, over Tailscale or an SSH tunnel, e.g. to renew the Google login. Uses the tool's own chrome_profile, so
# the login is saved for the script. Stops when you close the browser tab... or after 30 minutes.
#
#   scripts/solio-login-remote.sh                 # opens Solio (over Tailscale if this server has it, else SSH)
#   scripts/solio-login-remote.sh --ssh           # use an SSH tunnel, also when there is Tailscale
#   scripts/solio-login-remote.sh <url>           # opens another address (e.g. a Google sign-in link)
#
# Needs: xvfb x11vnc novnc websockify chromium (apt). Passkeys do NOT work through it:
# on Google's page choose "Try another way" -> password.
set -u
DIR="$(cd "$(dirname "$0")/.." && pwd)"
IP=""
if [ "${1:-}" = "--ssh" ]; then shift; else IP="$(tailscale ip -4 2>/dev/null | head -1)"; fi
URL="${1:-https://fpl.solioanalytics.com/}"

MISSING=""
for c in Xvfb:xvfb x11vnc:x11vnc websockify:websockify chromium:chromium; do
  command -v "${c%%:*}" >/dev/null || MISSING="$MISSING ${c##*:}"
done
[ -d /usr/share/novnc ] || MISSING="$MISSING novnc"
if [ -n "$MISSING" ]; then echo "First install:$MISSING   (sudo apt install$MISSING)"; exit 1; fi
PORT=6080; DISP=:99; MAX_MIN=30
W="$(mktemp -d)"; trap 'kill $(jobs -p) 2>/dev/null; sleep 1; rm -rf "$W"' EXIT

if pgrep -f "chromium.*$DIR/chrome_profile" >/dev/null; then
  echo "The Solio browser profile is in use (is a run going?). Try again in a minute."; exit 1
fi
PW="$(tr -dc 'a-z0-9' </dev/urandom | head -c 8)"
x11vnc -storepasswd "$PW" "$W/pass" >/dev/null 2>&1
Xvfb $DISP -screen 0 1280x860x24 -nolisten tcp >/dev/null 2>&1 &
sleep 2
DISPLAY=$DISP chromium --user-data-dir="$DIR/chrome_profile" --no-first-run \
  --window-position=0,0 --window-size=1280,860 "$URL" >/dev/null 2>&1 &
CHROME=$!
x11vnc -display $DISP -rfbauth "$W/pass" -localhost -rfbport 5999 -forever -shared -quiet >/dev/null 2>&1 &
sleep 1
websockify --web /usr/share/novnc "${IP:-127.0.0.1}:$PORT" localhost:5999 >/dev/null 2>&1 &
sleep 2

echo
if [ -n "$IP" ]; then
  echo "Remote browser ready. On a phone or laptop with Tailscale on:"
  echo "  Open:      http://$IP:$PORT/vnc.html   -> Connect"
else
  HOST="$(echo "${SSH_CONNECTION:-}" | cut -d' ' -f3)"  # the address you used to log in here
  echo "Remote browser ready. It can only be reached from this server itself, so use an SSH tunnel:"
  echo "  1. On your laptop, in a new terminal (keep it open):"
  echo "       ssh -L $PORT:localhost:$PORT $(id -un)@${HOST:-<this server>}"
  echo "  2. Open on that laptop:  http://localhost:$PORT/vnc.html   -> Connect"
fi
echo "  Password:  $PW   (only valid for this session)"
echo
echo "Log in, then press Enter here (or it closes by itself after $MAX_MIN minutes)."
read -r -t $((MAX_MIN * 60)) _ || true
# Close Chromium gently so the profile (login) is saved.
kill "$CHROME" 2>/dev/null
for _ in $(seq 20); do kill -0 "$CHROME" 2>/dev/null || break; sleep 1; done
echo "Closed. Check the login with: cd $DIR && ~/.local/bin/uv run solio-login"
