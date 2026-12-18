"""Send optimization results via email.

Supports two methods:
1. Gmail API (preferred) - Faster, more reliable delivery
2. SMTP (fallback) - Works without Gmail API setup
"""

import html
import os
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import TypedDict

from dotenv import load_dotenv

from .parser import SolveResults, format_results_text, latest_results_file, parse_results_file, settings_line

# Load environment variables from .env file
load_dotenv()


class EmailConfig(TypedDict):
    """Email configuration dictionary."""

    email_address: str
    email_password: str
    smtp_server: str
    smtp_port: int


def get_email_config() -> EmailConfig:
    """Get email configuration from environment variables.

    Required environment variables:
        EMAIL_ADDRESS: Your email address (sender and recipient)
        EMAIL_PASSWORD: Your email password or app password
        SMTP_SERVER: SMTP server address (default: smtp.gmail.com)
        SMTP_PORT: SMTP server port (default: 587)

    Returns:
        Dictionary with email configuration.

    Raises:
        ValueError: If required environment variables are missing.
    """
    email_address = os.environ.get("EMAIL_ADDRESS")
    email_password = os.environ.get("EMAIL_PASSWORD")

    if not email_address or not email_password:
        raise ValueError(
            "Missing required environment variables.\n"
            "Please set:\n"
            "  EMAIL_ADDRESS - your email address\n"
            "  EMAIL_PASSWORD - your email/app password\n"
            "\n"
            "For Gmail, create an App Password at:\n"
            "  https://myaccount.google.com/apppasswords"
        )

    return {
        "email_address": email_address,
        "email_password": email_password,
        "smtp_server": os.environ.get("SMTP_SERVER", "smtp.gmail.com"),
        "smtp_port": int(os.environ.get("SMTP_PORT", "587")),
    }


def send_email(subject: str, text_content: str, html_content: str | None = None,
               recipient: str | None = None, use_gmail_api: bool = True) -> None:
    """Send an email (Gmail API if authorised, otherwise SMTP). Recipient defaults to EMAIL_ADDRESS."""
    recipient = recipient or os.environ.get("EMAIL_ADDRESS")
    if not recipient:
        raise ValueError("EMAIL_ADDRESS is not set in .env")
    html_content = html_content or f"<pre>{html.escape(text_content)}</pre>"

    if use_gmail_api:
        try:
            from .gmail_api import is_gmail_api_authorized, send_email_gmail_api

            if is_gmail_api_authorized():
                send_email_gmail_api(to=recipient, subject=subject,
                                     text_content=text_content, html_content=html_content)
                return
            print("Gmail API not authorized, falling back to SMTP...")
        except ImportError:
            print("Gmail API dependencies not installed, using SMTP...")
        except Exception as e:
            print(f"Gmail API failed ({e}), falling back to SMTP...")

    config = get_email_config()
    _send_via_smtp(config, recipient, subject, text_content, html_content)


def send_results_email(results: SolveResults, recipient: str | None = None) -> None:
    """Email the optimisation result."""
    gain = f", {results.gain:+.1f} vs current" if results.gain is not None else ""
    subject = (f"Solio FPL: {results.gw_span} {results.total_points} pts{gain}, "
               f"{results.total_transfers} transfers - {datetime.now():%Y-%m-%d %H:%M}")
    send_email(subject, format_results_text(results), format_results_html(results), recipient)


def _send_via_smtp(
    config: EmailConfig,
    recipient: str,
    subject: str,
    text_content: str,
    html_content: str,
) -> None:
    """Send email via SMTP.

    Args:
        config: Email configuration with SMTP settings.
        recipient: Email recipient.
        subject: Email subject.
        text_content: Plain text body.
        html_content: HTML body.
    """
    sender = config["email_address"]

    # Create email message
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient

    msg.attach(MIMEText(text_content, "plain"))
    msg.attach(MIMEText(html_content, "html"))

    # Send email
    with smtplib.SMTP(config["smtp_server"], config["smtp_port"]) as server:
        server.starttls()
        server.login(sender, config["email_password"])
        server.sendmail(sender, recipient, msg.as_string())

    print(f"Email sent successfully via SMTP to {recipient}")


def format_results_html(results: SolveResults) -> str:
    """HTML version of the result for the email."""
    e = html.escape
    parts = ["""
<html><head><style>
 body { font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; }
 h1 { color: #1a472a; border-bottom: 2px solid #1a472a; padding-bottom: 10px; }
 .summary { background: #f5f5f5; padding: 15px; border-radius: 8px; margin-bottom: 20px; }
 .summary p { margin: 5px 0; }
 .gameweek { border: 1px solid #ddd; border-radius: 8px; margin-bottom: 12px; padding: 12px 15px; }
 .gw-title { font-size: 18px; font-weight: bold; }
 .pts { color: #059669; font-weight: bold; float: right; }
 .info { color: #555; font-size: 13px; margin: 4px 0 6px; }
 .transfer { margin: 4px 0; padding: 6px 8px; background: #e8f5e9; border-radius: 4px; }
 .out { color: #c62828; } .in { color: #2e7d32; } .arrow { margin: 0 8px; color: #666; }
 .none { color: #888; font-style: italic; font-size: 13px; }
</style></head><body>
<h1>⚽ Solio FPL Optimisation</h1>
"""]
    gain = ""
    if results.gain is not None:
        gain = (f"<p><strong>Your current plan:</strong> {results.current_plan_points} pts "
                f"(<strong>{results.gain:+.1f}</strong> with this plan)</p>")
    risk = f"<p><strong>Uncertainty:</strong> {e(results.risk)} pts</p>" if results.risk else ""
    parts.append(f"""
<div class="summary">
 <p><strong>Projected points ({e(results.gw_span)}):</strong> {results.total_points}</p>
 {gain}
 <p><strong>Transfers:</strong> {results.total_transfers} &nbsp; <strong>Bank at the end:</strong> {e(results.final_bank)}</p>
 {risk}
 <p><strong>Settings:</strong> {e(settings_line(results.settings, results.preset))}</p>
</div>""")
    for p in results.gameweek_plans:
        rng = f" <span style='color:#888;font-weight:normal'>({e(p.points_range)})</span>" if p.points_range else ""
        moves = "".join(
            f'<div class="transfer"><span class="out">{e(t.out_player)}</span>'
            f'<span class="arrow">→</span><span class="in">{e(t.in_player)}</span></div>'
            for t in p.transfers
        ) or '<p class="none">No transfers</p>'
        extra = (" | " + e(", ".join(p.extra))) if p.extra else ""
        parts.append(f"""
<div class="gameweek">
 <span class="gw-title">{e(p.gameweek)}</span><span class="pts">{p.points} pts{rng}</span>
 <p class="info">Transfers {e(p.free_transfers or '-')} | Bank {e(p.bank or '-')}{extra}</p>
 {moves}
</div>""")
    parts.append("</body></html>")
    return "".join(parts)


def main() -> None:
    """`solio-email`: send the most recent saved result."""
    f = latest_results_file()
    if not f:
        print("No results_*.json files in the output folder yet.")
        return
    print(f"Parsing: {f}")
    results = parse_results_file(f)
    print(format_results_text(results))
    print()
    try:
        send_results_email(results)
    except ValueError as err:
        print(f"Configuration error: {err}")
    except smtplib.SMTPException as err:
        print(f"Email sending failed: {err}")


if __name__ == "__main__":
    main()
