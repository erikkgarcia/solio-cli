"""--live: save what the hidden browser shows in output/live.jpg while a run is going, so another program can show it. Nothing is changed in Solio."""

import base64
import os
import time

from playwright.sync_api import Page

from .config import OUTPUT_DIR

FILE = OUTPUT_DIR / "live.jpg"
WIDE = {"width": 2200, "height": 1200}
LOOK_S = 25  # how long the solved plan stays on the screen
_on = False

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


def start(page: Page) -> None:
    """Never stops a run."""
    global _on
    try:
        session = page.context.new_cdp_session(page)
        last = [0.0]

        def frame(event):
            try:
                if time.time() - last[0] > 0.4:
                    last[0] = time.time()
                    temp = FILE.with_suffix(".tmp")
                    temp.write_bytes(base64.b64decode(event["data"]))
                    os.replace(temp, FILE)
                session.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
            except Exception:  # the page is closing
                pass

        session.on("Page.screencastFrame", frame)
        session.send("Page.startScreencast", {"format": "jpeg", "quality": 70, "maxWidth": 2200, "maxHeight": 1500})
        _on = True
    except Exception as e:
        print(f"(No live picture: {type(e).__name__})")


def look(page: Page) -> None:
    """Leave the solved plan on the screen for a moment, with the plan tree over the whole width."""
    if not _on:
        return
    size, closed, old = page.viewport_size, False, None
    try:
        page.get_by_role("button", name="Collapse detail panel").click(timeout=3000)
        closed = True
        page.set_viewport_size(WIDE)
        page.wait_for_timeout(1000)
        old = page.evaluate(FIT_JS)
        page.wait_for_timeout(LOOK_S * 1000)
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
    global _on
    _on = False
    FILE.unlink(missing_ok=True)
