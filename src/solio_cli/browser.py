"""Browser management utilities."""

import contextlib
import fcntl
import shutil
import time
from collections.abc import Iterator

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from .config import CHROME_PROFILE_DIR, PROJECT_ROOT

# Debian's own Chromium (same build as the one used for manual logins), so the saved
# login in chrome_profile/ stays readable. Falls back to Playwright's bundled browser.
SYSTEM_CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")

# The Solio layout was mapped at this window size; keep it fixed so the page looks the same every run.
VIEWPORT = {"width": 1600, "height": 1000}


_lock = None  # open file; the lock is released when it is closed or the program ends


class ProfileBusy(Exception):
    """Another run is using the saved browser profile."""


def _lock_profile(wait_s: float) -> None:
    """Only one browser can use the profile at a time: wait for the other run to finish."""
    global _lock
    file = open(PROJECT_ROOT / ".profile.lock", "w")
    end = time.time() + wait_s
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.time() >= end:
                file.close()
                raise ProfileBusy("another Solio run is using the browser profile") from None
            time.sleep(2)
    _lock = file


def _unlock_profile(*_) -> None:
    global _lock
    if _lock:
        _lock.close()
        _lock = None


def create_browser_context(headless: bool = True, wait_s: float = 1500, sharp: bool = False) -> tuple[Playwright, BrowserContext]:
    """Start Chromium with the persistent profile (keeps the Solio login).

    Waits up to wait_s seconds for another run to finish, then raises ProfileBusy.
    sharp: pictures with twice as many pixels each way, for live.py. The page itself is laid out the same.
    Returns (playwright, context); the caller must close both.
    """
    _lock_profile(wait_s)
    try:
        return _launch(headless, sharp)
    except BaseException:
        _unlock_profile()
        raise


@contextlib.contextmanager
def browser_page(headless: bool = True, wait_s: float = 1500, sharp: bool = False) -> Iterator[Page]:
    """A page in the browser of create_browser_context(), which is closed afterwards."""
    playwright, context = create_browser_context(headless, wait_s, sharp)
    try:
        yield context.pages[0] if context.pages else context.new_page()
    finally:
        context.close()
        playwright.stop()


def _launch(headless: bool, sharp: bool = False) -> tuple[Playwright, BrowserContext]:
    print(f"Using persistent Chrome profile at: {CHROME_PROFILE_DIR}")
    p = sync_playwright().start()
    try:
        context = _open(p, headless, sharp)
    except BaseException:
        p.stop()
        raise
    context.on("close", _unlock_profile)
    return p, context


def _open(p: Playwright, headless: bool, sharp: bool) -> BrowserContext:
    return p.chromium.launch_persistent_context(
        user_data_dir=str(CHROME_PROFILE_DIR),
        executable_path=SYSTEM_CHROMIUM,
        headless=headless,
        viewport=VIEWPORT,
        device_scale_factor=2 if sharp else 1,
        chromium_sandbox=True,  # Playwright turns it off by default; the page is on the internet
        args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
        ],
    )
