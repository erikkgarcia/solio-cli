"""Browser management utilities."""

import shutil

from playwright.sync_api import BrowserContext, Playwright, sync_playwright

from .config import CHROME_PROFILE_DIR

# Debian's own Chromium (same build as the one used for manual logins), so the saved
# login in chrome_profile/ stays readable. Falls back to Playwright's bundled browser.
SYSTEM_CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")

# The Solio layout was mapped at this window size; keep it fixed so the page looks the same every run.
VIEWPORT = {"width": 1600, "height": 1000}


def create_browser_context(headless: bool = True) -> tuple[Playwright, BrowserContext]:
    """Start Chromium with the persistent profile (keeps the Solio login).

    Returns (playwright, context); the caller must close both.
    """
    print(f"Using persistent Chrome profile at: {CHROME_PROFILE_DIR}")
    p = sync_playwright().start()
    context = p.chromium.launch_persistent_context(
        user_data_dir=str(CHROME_PROFILE_DIR),
        executable_path=SYSTEM_CHROMIUM,
        headless=headless,
        viewport=VIEWPORT,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
        ],
    )
    return p, context
