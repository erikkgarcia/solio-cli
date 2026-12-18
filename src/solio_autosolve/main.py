"""`solio`: log-in check -> optimise on Solio -> print the plan and send it (ntfy and/or email)."""

import argparse
import sys

from dotenv import load_dotenv

from .browser import create_browser_context
from .email_sender import send_email, send_results_email
from .notify import send_ntfy, send_results_ntfy
from .login import NotLoggedIn, open_solio
from .parser import format_results_text, latest_results_file, parse_results_file
from .settings import load_solver_settings
from .solve import run_solve_on_page

load_dotenv()


def _methods(settings: dict) -> list[str]:
    """How to deliver results/alerts: solver_settings.yaml `notify: ntfy | email | both`."""
    m = str(settings.get("notify") or "ntfy").strip().lower()
    return ["ntfy", "email"] if m == "both" else [m]


def _alert(subject: str, text: str, methods: list[str]) -> None:
    """Report a problem, so scheduled runs don't fail silently."""
    for m in methods:
        try:
            if m == "ntfy":
                send_ntfy(f"Solio FPL: {subject}", text, priority="high", tags="warning")
            elif m == "email":
                send_email(f"Solio FPL: {subject}", text)
        except Exception as e:
            print(f"(Could not send the {m} alert: {e})")


def main() -> int:
    ap = argparse.ArgumentParser(description="Automate FPL optimisation using Solio Analytics")
    ap.add_argument("--no-notify", "--no-email", dest="no_notify", action="store_true",
                    help="Don't send the phone notification / email")
    ap.add_argument("--no-solve", action="store_true",
                    help="Skip the solve and use the most recent saved result")
    ap.add_argument("--gui", action="store_true", help="Show the browser window (needs a screen)")
    ap.add_argument("--horizon", type=int, metavar="weeks", help="Gameweeks to plan ahead (1-19)")
    ap.add_argument("--preset", metavar="name",
                    help="Solio preset: default, 'high risk', 'low risk', optimistic, safe")
    ap.add_argument("--ddp", type=float, metavar="0-1", help="Disruption probability (0.0-1.0)")
    ap.add_argument("--risk", type=float, metavar="-1..1", help="Risk preference (-1 cautious .. 1 aggressive)")
    args = ap.parse_args()
    settings = load_solver_settings()
    methods = [] if args.no_notify else _methods(settings)

    if args.no_solve:
        results_file = latest_results_file()
        if not results_file:
            print("ERROR: no saved results (results_*.json) found")
            return 1
        print(f"Using most recent results: {results_file}")
    else:
        overrides = {"horizon_weeks": args.horizon, "preset": args.preset,
                     "decision_disruption_probability": args.ddp, "risk_preference": args.risk}
        if args.preset and args.ddp is None:
            settings.pop("decision_disruption_probability", None)  # let the preset decide
        if args.preset and args.risk is None:
            settings.pop("risk_preference", None)
        settings.update({k: v for k, v in overrides.items() if v is not None})

        print("=" * 50 + "\nSOLIO FPL AUTOMATION\n" + "=" * 50 + "\n")
        print("Starting browser...")
        playwright, context = create_browser_context(headless=not args.gui)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            open_solio(page)
            results_file = run_solve_on_page(page, settings)["output_file"]
        except NotLoggedIn as e:
            print(f"\nERROR: {e}")
            _alert("login expired", str(e), methods)
            return 2
        except Exception as e:
            print(f"\nERROR: {type(e).__name__}: {e}")
            _alert("run failed", f"The Solio run failed:\n{type(e).__name__}: {e}\n\n"
                   "The site may have changed. Screenshot in /srv/workspaces/solio-cli/debug/.", methods)
            return 1
        finally:
            context.close()
            playwright.stop()
            print("Browser closed.")

    results = parse_results_file(results_file)
    print()
    print(format_results_text(results))

    failed = False
    for m in methods:
        print(f"\nSending results ({m})...")
        try:
            if m == "ntfy":
                send_results_ntfy(results)
            elif m == "email":
                send_results_email(results)
            else:
                print(f"Unknown notify method '{m}' (use ntfy, email or both)")
                failed = True
        except Exception as e:
            print(f"Sending via {m} failed: {e}")
            failed = True
    if failed:
        return 1

    print("\n" + "=" * 50 + "\nDONE\n" + "=" * 50)
    return 0


if __name__ == "__main__":
    sys.exit(main())
