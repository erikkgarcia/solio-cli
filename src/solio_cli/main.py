"""`solio`: log-in check -> optimise on Solio -> print the plan and send it to ntfy."""

import argparse
import os
import sys

from dotenv import load_dotenv

from .base_team import BaseTeamError, load_team
from .config import DEBUG_DIR
from .browser import ProfileBusy, create_browser_context
from .notify import NOT_SET_UP, configured, send_ntfy, send_results_ntfy
from .login import NoTeam, NotLoggedIn, open_solio
from .parser import format_results_text, latest_results_file, parse_results_file
from .settings import SettingsError, load_solver_settings
from .solve import run_solve_on_page

load_dotenv()


def _alert(subject: str, text: str, enabled: bool) -> None:
    """Report a problem on ntfy, so scheduled runs don't fail silently."""
    if not enabled or not configured():
        return
    try:
        send_ntfy(f"Solio FPL: {subject}", text, priority="high", tags="warning")
    except Exception as e:
        print(f"(Could not send the alert: {e})")


def main() -> int:
    ap = argparse.ArgumentParser(description="Automate FPL optimisation using Solio Analytics")
    ap.add_argument("--no-notify", action="store_true", help="Don't send the ntfy notification")
    ap.add_argument("--test-notify", action="store_true", help="Only send a test notification")
    ap.add_argument("--no-solve", action="store_true",
                    help="Skip the solve and use the most recent saved result")
    ap.add_argument("--gui", action="store_true", help="Show the browser window (needs a screen)")
    ap.add_argument("--horizon", type=int, metavar="weeks", help="Gameweeks to plan ahead (1-19)")
    ap.add_argument("--preset", metavar="name",
                    help="Solio preset: default, 'high risk', 'low risk', optimistic, safe")
    ap.add_argument("--ddp", type=float, metavar="0-1", help="Disruption probability (0.0-1.0)")
    ap.add_argument("--risk", type=float, metavar="-1..1", help="Risk preference (-1 cautious .. 1 aggressive)")
    args = ap.parse_args()
    notify = not args.no_notify

    if args.test_notify:
        try:
            send_ntfy("Solio FPL", "Test: notifications work.", tags="soccer")
            return 0
        except Exception as e:
            print(f"ERROR: {e}")
            return 1

    if args.no_solve:
        results_file = latest_results_file()
        if not results_file:
            print("ERROR: no saved results (results_*.json) found")
            return 1
        print(f"Using most recent results: {results_file}")
    else:
        try:
            settings = load_solver_settings()
        except SettingsError as e:
            print(f"ERROR: {e}")
            _alert("settings not understood", f"{e}\n\nNo plan this time, because it would be made with other settings than yours.", notify)
            return 1
        overrides = {"horizon_weeks": args.horizon, "preset": args.preset,
                     "decision_disruption_probability": args.ddp, "risk_preference": args.risk}
        if args.preset and args.ddp is None:
            settings.pop("decision_disruption_probability", None)  # let the preset decide
        if args.preset and args.risk is None:
            settings.pop("risk_preference", None)
        settings.update({k: v for k, v in overrides.items() if v is not None})

        print("=" * 50 + "\nSOLIO FPL AUTOMATION\n" + "=" * 50 + "\n")
        print("Starting browser...")
        playwright = context = None
        try:
            playwright, context = create_browser_context(headless=not args.gui)
            page = context.pages[0] if context.pages else context.new_page()
            open_solio(page)
            results_file = run_solve_on_page(page, settings, load_team())["output_file"]
        except NotLoggedIn as e:
            print(f"\nERROR: {e}")
            _alert("login expired", str(e), notify)
            return 2
        except NoTeam as e:
            print(f"\nERROR: {e}")
            _alert("choose your team in Solio", f"{e}.\n\nNo plan this time.", notify)
            return 1
        except BaseTeamError as e:
            print(f"\nERROR: {e}")
            _alert("your FPL team was not entered", f"{e}.\n\nNo plan this time, because it would be for the wrong "
                   "team. Check the base team in Solio, or enter your transfers there by hand.", notify)
            return 1
        except ProfileBusy as e:
            print(f"\nERROR: {e}")
            _alert("run skipped", "Another Solio run was still going after 25 minutes, so there is no new plan this time.", notify)
            return 1
        except Exception as e:
            print(f"\nERROR: {type(e).__name__}: {e}")
            if not context:
                _alert("run failed", f"The browser could not start:\n{type(e).__name__}: {str(e)[:500]}", notify)
                return 1
            _alert("run failed", f"The Solio run failed:\n{type(e).__name__}: {e}\n\n"
                   f"The site may have changed. Screenshot in {DEBUG_DIR}.", notify)
            return 1
        finally:
            if context:
                context.close()
                playwright.stop()
                print("Browser closed.")

    results = parse_results_file(results_file)
    print()
    print(format_results_text(results))

    if notify and not args.no_solve and os.environ.get("SOLIO_PLAN_MESSAGE", "").lower() == "off":
        print("\nNo plan message (SOLIO_PLAN_MESSAGE=off).")
    elif notify and not configured():
        print(f"\n{NOT_SET_UP}")
    elif notify:
        print("\nSending notification...")
        try:
            send_results_ntfy(results)
        except Exception as e:
            print(f"Sending failed: {e}")
            return 1

    print("\n" + "=" * 50 + "\nDONE\n" + "=" * 50)
    return 0


if __name__ == "__main__":
    sys.exit(main())
