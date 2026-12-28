import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from solio_cli import live


class Session:
    def __init__(self):
        self.sent = []

    def on(self, *_):
        pass

    def send(self, what, *_):
        self.sent.append(what)


class Page:
    def __init__(self):
        self.session = Session()
        self.context = mock.Mock(new_cdp_session=lambda page: self.session)

    def wait_for_timeout(self, ms):
        pass


class LiveTest(unittest.TestCase):
    def test_only_while_someone_watches(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(live, "FILE", Path(d) / "live.jpg"), mock.patch.object(live, "WATCH", Path(d) / "live.watch"):
            page = Page()
            live.start(page)
            self.assertEqual(page.session.sent, [])
            live.look(page)  # nobody there: returns at once
            live.WATCH.touch()
            page.wait_for_timeout(1)
            self.assertEqual(page.session.sent, ["Page.startScreencast"])
            live.FILE.write_bytes(b"x")
            old = time.time() - live.AWAY_S - 1
            os.utime(live.WATCH, (old, old))
            page.wait_for_timeout(1)
            self.assertEqual(page.session.sent[1:], ["Page.stopScreencast"])
            self.assertFalse(live.FILE.exists())
            live.WATCH.touch()  # back again
            page.wait_for_timeout(1)
            self.assertEqual(page.session.sent[2:], ["Page.startScreencast"])
            live.stop()
            self.assertFalse(live.WATCH.exists())


if __name__ == "__main__":
    unittest.main()
