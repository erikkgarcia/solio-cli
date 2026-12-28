import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from solio_cli import live


class Page:
    shots = 0

    def wait_for_timeout(self, ms):
        pass

    def screenshot(self, **_):
        self.shots += 1
        return b"picture"


class LiveTest(unittest.TestCase):
    def test_only_while_someone_watches(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(live, "FILE", Path(d) / "live.jpg"), \
                mock.patch.object(live, "WATCH", Path(d) / "live.watch"), mock.patch.object(live, "EVERY_S", 0.001):
            page = Page()
            live.start(page)
            live.look(page)  # nobody there: returns at once
            self.assertEqual(page.shots, 0)
            live.WATCH.touch()
            page.wait_for_timeout(1)
            self.assertGreater(page.shots, 0)
            self.assertEqual(live.FILE.read_bytes(), b"picture")
            old, shots = time.time() - live.AWAY_S - 1, page.shots
            os.utime(live.WATCH, (old, old))
            page.wait_for_timeout(1)
            self.assertEqual(page.shots, shots)
            self.assertFalse(live.FILE.exists())
            live.WATCH.touch()  # back again
            time.sleep(0.002)
            page.wait_for_timeout(1)
            self.assertGreater(page.shots, shots)
            live.stop()
            self.assertFalse(live.WATCH.exists() or live.FILE.exists())

    def test_steps_and_stop(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(live, FILE=Path(d) / "a", WATCH=Path(d) / "b", STEP=Path(d) / "c", STOP=Path(d) / "d", EVERY_S=0.001):
            page, said = Page(), lambda: live.STEP.read_text()
            live.start(page)
            live.begin(3)
            live.step("One")
            live.step("Two")
            live.step("Still two", new=False)
            self.assertEqual(said(), "Step 2 of 3: Still two")
            live.STOP.touch()
            with live.no_stop():
                page.wait_for_timeout(1)  # putting the plan back is never interrupted
            with self.assertRaises(live.Stopped):
                page.wait_for_timeout(1)
            page.wait_for_timeout(1)  # the clean-up afterwards goes on
            live.finish("Removing")
            self.assertEqual(said(), "Stopping: removing")
            live.stop()
            self.assertEqual(os.listdir(d), [])


if __name__ == "__main__":
    unittest.main()
