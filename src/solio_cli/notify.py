"""Phone notifications via ntfy (https://ntfy.sh).

Server and topic come from NTFY_URL / NTFY_TOPIC in .env. The topic acts as a password:
anyone who knows it can read and post, so pick a long random one and never print it.
"""

import json
import os
import time
import urllib.request

from .parser import SolveResults, settings_line

MAX_BYTES = 4000  # ntfy turns longer messages into attachments
PRIORITIES = {"min": 1, "low": 2, "default": 3, "high": 4, "max": 5, "urgent": 5}


def _ntfy_target() -> tuple[str, str, str | None]:
    url = os.environ.get("NTFY_URL") or "https://ntfy.sh"
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        raise ValueError("ntfy not configured: set NTFY_TOPIC (and optionally NTFY_URL) in .env")
    return url.rstrip("/"), topic, os.environ.get("NTFY_TOKEN") or None


def send_ntfy(title: str, message: str, priority: str = "default", tags: str = "",
              click: str | None = None) -> None:
    url, topic, token = _ntfy_target()
    if len(message.encode("utf-8")) > MAX_BYTES:
        message = message.encode("utf-8")[: MAX_BYTES - 3].decode("utf-8", "ignore") + "..."
    # JSON publishing keeps UTF-8 (æøå, dashes) intact in the title too.
    payload = {"topic": topic, "title": title, "message": message, "priority": PRIORITIES.get(priority, 3)}
    if tags:
        payload["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
    if click:
        payload["click"] = click
    data = json.dumps(payload).encode("utf-8")
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=data, method="POST",
                                         headers={"Content-Type": "application/json",
                                                  **({"Authorization": f"Bearer {token}"} if token else {})})
            with urllib.request.urlopen(req, timeout=20) as r:
                if 200 <= r.status < 300:
                    print("Notification sent (ntfy).")
                    return
        except Exception as e:  # network hiccup: retry (error text never contains the topic)
            last = type(e).__name__
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"ntfy send failed ({last})")


def format_results_ntfy(results: SolveResults) -> tuple[str, str]:
    """Short title + body for a phone. Emojis give the colour (the iPhone app shows plain text)."""
    span = results.gw_span.replace("–GW", "–")
    title = f"FPL {span}: {results.total_transfers} transfers · {results.total_points} pts"

    blocks = []
    for p in results.gameweek_plans:  # every gameweek, also the ones where you roll
        ft = f"  ·  {p.free_transfers} FT" if p.free_transfers else ""
        itb = f"  ·  {p.bank.lstrip('£')} ITB" if p.bank else ""
        lines = [f"📅 {p.gameweek}{ft}  ·  {p.points} pts{itb}"]
        lines += [f"{t.out_player} → {t.in_player}" for t in p.transfers] or ["🔁 Roll"]
        if p.extra:
            lines.append("🃏 " + ", ".join(p.extra))
        if p is results.gameweek_plans[0] and results.next_best:
            lines.append(f"⚖️ Next best: {results.next_best}")
        blocks.append("\n".join(lines))

    summary = [f"📊 {results.total_points} pts over {span}" + (f" ({results.risk})" if results.risk else ""),
               f"💰 Bank at the end {results.final_bank}",
               f"⚙️ {settings_line(results.settings, results.preset)}"]
    blocks.append("\n".join(summary))
    # A line with only a zero-width space: ntfy strips leading blank lines, this keeps a gap under the title.
    return title, "\u200b\n" + "\n\n".join(blocks)


def send_results_ntfy(results: SolveResults) -> None:
    title, body = format_results_ntfy(results)
    # No click action: tapping then behaves like other notifications (open / copy the text).
    send_ntfy(title, body, tags="soccer")  # tag "soccer" = ⚽ before the title
