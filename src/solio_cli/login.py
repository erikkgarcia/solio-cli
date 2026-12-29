"""Login check for Solio FPL.

Solio signs in with Google. That can't be automated (passkeys, 2-step checks), so the script
only CHECKS the saved login in chrome_profile/. To log in again, run scripts/solio-login-remote.sh
(opens Solio in a browser you can control from another device) or `solio-login --gui` on a
machine with a screen.
"""

import argparse
import re
import time

from playwright.sync_api import Page

from .browser import create_browser_context
from .config import PROJECT_ROOT, SOLIO_URL

LOGIN_HELP = (
    f"Not logged in to Solio, or the login has expired. In {PROJECT_ROOT}, run:\n"
    "  uv run solio-login --gui          on a computer with a screen\n"
    "  scripts/solio-login-remote.sh     on a server without a screen: follow the steps it prints\n"
    "Then click 'Continue with Google'."
)


class NotLoggedIn(Exception):
    """The saved Solio login is missing or expired."""


class NoTeam(Exception):
    """Solio is open, but asks which FPL team is yours (seen after a deadline)."""


TEAM_SHOWN_JS = r"""() => [...document.querySelectorAll('.react-flow__node-planNode')]
  .some(n => { const m = n.innerText.match(/(\d+(?:\.\d+)?)\s*pts/); return m && parseFloat(m[1]) > 0; })"""


def check_team(page: Page, timeout_s: float = 15) -> None:
    """Raises NoTeam when the "Find your team" window is open. Never chooses a team: that is up to the user."""
    window = page.get_by_role("dialog").filter(has_text=re.compile("find your team", re.I))
    end = time.time() + timeout_s
    while time.time() < end:
        if window.count() and window.first.is_visible():
            raise NoTeam("Solio asks which FPL team is yours, so there is no plan to work with. "
                         "Open Solio, choose your team in the window \"Find your team\", and try again")
        if page.evaluate(TEAM_SHOWN_JS):
            return
        page.wait_for_timeout(500)


def login_state(page: Page, timeout_s: float = 45) -> str:
    """Return 'in' or 'out', waiting until the page shows one or the other."""
    google = page.get_by_role("button", name="Continue with Google")
    app_ready = page.get_by_role("tab", name="OPTIMISE")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if google.count() and google.first.is_visible():
            return "out"
        if app_ready.count() and app_ready.first.is_visible():
            # The sign-in box can pop up a moment after the app appears: look once more.
            time.sleep(3)
            if google.count() and google.first.is_visible():
                return "out"
            return "in"
        time.sleep(0.5)
    raise TimeoutError("Solio page did not finish loading (no app and no sign-in box)")


def open_solio(page: Page, team: bool = True) -> None:
    """Open Solio and make sure we're logged in; raises NotLoggedIn otherwise. team: your plan is needed too (else NoTeam)."""
    print(f"Navigating to {SOLIO_URL}...")
    page.goto(SOLIO_URL, wait_until="domcontentloaded", timeout=60000)
    if login_state(page) == "out":
        raise NotLoggedIn(LOGIN_HELP)
    print("Logged in (saved session).")
    if team:
        check_team(page)


def main() -> int:
    """`solio-login`: check the login, or (with --gui) open a window to log in by hand."""
    ap = argparse.ArgumentParser(description="Check or renew the Solio login")
    ap.add_argument("--gui", action="store_true",
                    help="Open a visible browser to log in by hand (needs a screen)")
    args = ap.parse_args()

    playwright, context = create_browser_context(headless=not args.gui)
    try:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(SOLIO_URL, wait_until="domcontentloaded", timeout=60000)
        state = login_state(page)
        if state == "in":
            print("Logged in: the saved session works.")
            return 0
        if not args.gui:
            print(LOGIN_HELP)
            return 1
        print("Log in with Google in the browser window. Waiting up to 10 minutes...")
        deadline = time.time() + 600
        while time.time() < deadline:
            time.sleep(5)
            try:
                if login_state(page, timeout_s=5) == "in":
                    print("Logged in. The session is saved for future runs.")
                    return 0
            except TimeoutError:
                pass
        print("Gave up waiting for the login.")
        return 1
    finally:
        context.close()
        playwright.stop()


if __name__ == "__main__":
    raise SystemExit(main())
