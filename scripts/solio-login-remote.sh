#!/bin/bash
# Open Solio (or another URL) in a browser on this server that you can control from a phone or
# laptop over Tailscale, e.g. to renew the Google login. Uses the tool's own chrome_profile, so
# the login is saved for the script. Stops when you close the browser tab... or after 30 minutes.
#
#   scripts/solio-login-remote.sh                 # opens Solio
#   scripts/solio-login-remote.sh <url>           # opens another address (e.g. a Google sign-in link)
#
# Needs: xvfb x11vnc novnc websockify chromium (apt). Passkeys do NOT work through it:
# on Google's page choose "Try another way" -> password.
set -u
DIR="$(cd "$(dirname "$0")/.." && pwd)"
URL="${1:-https://fpl.solioanalytics.com/}"
IP="$(tailscale ip -4 2>/dev/null | head -1)"; IP="${IP:-127.0.0.1}"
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
websockify --web /usr/share/novnc "$IP:$PORT" localhost:5999 >/dev/null 2>&1 &
sleep 2

echo
echo "Remote browser ready (Tailscale must be on):"
echo "  Open:      http://$IP:$PORT/vnc.html   -> Connect"
echo "  Password:  $PW   (only valid for this session)"
echo
echo "Log in, then press Enter here (or it closes by itself after $MAX_MIN minutes)."
read -r -t $((MAX_MIN * 60)) _ || true
# Close Chromium gently so the profile (login) is saved.
kill "$CHROME" 2>/dev/null
for _ in $(seq 20); do kill -0 "$CHROME" 2>/dev/null || break; sleep 1; done
echo "Closed. Check the login with: cd $DIR && ~/.local/bin/uv run solio-login"
