"""--live: save what the hidden browser shows in output/live.jpg while a run is going, so another program can show it.
Only while someone is watching: that program touches output/live.watch. Nothing is changed in Solio.

output/live.txt says which step the run is at. If output/live.stop appears, the run stops at its next wait (Stopped), and what it made is removed
as after an error. Whoever starts a run should remove an old live.stop first."""

import contextlib
import os
import time

from playwright.sync_api import Page

from .config import OUTPUT_DIR

FILE = OUTPUT_DIR / "live.jpg"
WATCH = OUTPUT_DIR / "live.watch"
STEP = OUTPUT_DIR / "live.txt"
STOP = OUTPUT_DIR / "live.stop"
EVERY_S = 0.7
AWAY_S = 6  # seconds without a request before the pictures stop
WIDE = {"width": 2200, "height": 1200}
LOOK_S = 25  # how long the solved plan stays on the screen
STOPPED = 3  # exit code
_on = False
_showing = False
_last = 0.0
_steps = [0, 0]  # now, in total
_may_stop = True
_stopped = False


class Stopped(BaseException):
    """The user stopped the run. Not an Exception, so nothing takes it for a failure on the way out."""


# Solio doesn't zoom in when the window grows. This only changes how the tree is drawn, and gives back how it was.
FIT_JS = r"""() => {
  const view = document.querySelector('.react-flow__viewport'), box = document.querySelector('.react-flow').getBoundingClientRect();
  const old = view.style.transform, m = new DOMMatrix(getComputedStyle(view).transform);
  const nodes = [...document.querySelectorAll('.react-flow__node')].map(n => n.getBoundingClientRect()).filter(r => r.width);
  const x0 = Math.min(...nodes.map(r => r.left)), x1 = Math.max(...nodes.map(r => r.right));
  const y0 = Math.min(...nodes.map(r => r.top)), y1 = Math.max(...nodes.map(r => r.bottom));
  const k = Math.min((box.width - 80) / (x1 - x0), (box.height - 80) / (y1 - y0));
  const left = (x0 - box.left - m.e) / m.a, top = (y0 - box.top - m.f) / m.a, zoom = m.a * k;
  view.style.transform = `translate(${(box.width - (x1 - x0) * k) / 2 - left * zoom}px, ${(box.height - (y1 - y0) * k) / 2 - top * zoom}px) scale(${zoom})`;
  return old;
}"""


def watched() -> bool:
    """Whoever shows the picture touches WATCH each time it is asked for."""
    try:
        return time.time() - WATCH.stat().st_mtime < AWAY_S
    except OSError:
        return False


def begin(total: int) -> None:
    _steps[:] = [0, total]


def step(text: str, new: bool = True) -> None:
    """Say what the run is doing. new=False: still the same step."""
    if not _on:
        return
    _steps[0] += new
    _write(f"Step {_steps[0]} of {_steps[1]}: {text}")


def finish(text: str) -> None:
    """The last step, which also comes after an error or a stop."""
    if _on:
        _steps[0] = _steps[1]
        _write(f"Stopping: {text[0].lower()}{text[1:]}" if _stopped else f"Step {_steps[0]} of {_steps[1]}: {text}")


def _write(text: str) -> None:
    with contextlib.suppress(OSError):
        temp = STEP.with_suffix(".new")
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, STEP)


@contextlib.contextmanager
def no_stop():
    """For putting the plan back: that must never be interrupted."""
    global _may_stop
    before, _may_stop = _may_stop, False
    try:
        yield
    finally:
        _may_stop = before


def check_stop() -> None:
    global _stopped
    if _on and _may_stop and not _stopped and STOP.exists():  # only once: the clean-up afterwards waits too
        _stopped = True
        raise Stopped


def check(page: Page) -> None:
    """Make a new picture if someone is watching. Never stops a run."""
    global _showing, _last
    if not _on:
        return
    if not watched():
        if _showing:
            _showing = False
            FILE.unlink(missing_ok=True)
        return
    _showing = True
    if time.monotonic() - _last < EVERY_S:
        return
    try:
        temp = FILE.with_suffix(".tmp")
        # not Chrome's own screencast: that can't be sharper than the page's normal size
        temp.write_bytes(page.screenshot(type="jpeg", quality=75, timeout=5000))
        os.replace(temp, FILE)
    except Exception as e:
        print(f"(No live picture: {type(e).__name__})")
    _last = time.monotonic()


def start(page: Page) -> None:
    """From now on, every wait on this page also makes pictures if someone is watching, and looks if the run should stop."""
    global _on, _last, _stopped
    _on, _last, _stopped = True, float("-inf"), False
    wait = page.wait_for_timeout

    def wait_and_check(ms: float) -> None:
        end = time.monotonic() + ms / 1000
        check_stop()
        check(page)
        while (left := end - time.monotonic()) > 0:
            wait(min(left, EVERY_S) * 1000)
            check_stop()
            check(page)

    page.wait_for_timeout = wait_and_check
    check(page)


def look(page: Page) -> None:
    """Leave the solved plan on the screen for a moment, with the plan tree over the whole width. Only if someone is watching."""
    if not _showing:
        return
    size, closed, old = page.viewport_size, False, None
    try:
        page.get_by_role("button", name="Collapse detail panel").click(timeout=3000)
        closed = True
        page.set_viewport_size(WIDE)
        page.wait_for_timeout(1000)
        old = page.evaluate(FIT_JS)
        for _ in range(LOOK_S):
            if not _showing:  # they left
                break
            page.wait_for_timeout(1000)
    except Exception as e:
        print(f"(The plan could not be shown large: {type(e).__name__})")
    finally:
        if old is not None:
            page.evaluate("old => { document.querySelector('.react-flow__viewport').style.transform = old; }", old)
        if size:
            page.set_viewport_size(size)
        if closed:
            page.get_by_role("button", name="Expand detail panel").click(timeout=10000)
        page.wait_for_timeout(1000)


def stop() -> None:
    global _on, _showing
    _on = _showing = False
    for f in (FILE, WATCH, STEP, STOP):
        f.unlink(missing_ok=True)
