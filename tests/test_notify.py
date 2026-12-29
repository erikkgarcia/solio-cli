import io
import json
import os
import unittest
import urllib.error
from unittest import mock

from solio_cli import main, notify


class Notify(unittest.TestCase):
    def send(self, env, answer=None):
        """The request that was made, with only these settings."""
        reply = mock.MagicMock()
        reply.__enter__.return_value.status = 200
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("time.sleep"), \
                mock.patch("urllib.request.urlopen", side_effect=answer, return_value=reply) as go:
            try:
                notify.send_ntfy("Title", "æøå")
            finally:
                self.calls = go.call_count
            return go.call_args[0][0]

    def test_public_server_is_the_default(self):
        for url in ({}, {"NTFY_URL": ""}, {"NTFY_URL": "https://ntfy.sh/"}):
            r = self.send({"NTFY_TOPIC": " abc ", "NTFY_TOKEN": "", **url})
            self.assertEqual((r.full_url, json.loads(r.data)["topic"], r.get_header("Authorization")), ("https://ntfy.sh", "abc", None))

    def test_own_server(self):
        r = self.send({"NTFY_TOPIC": "abc", "NTFY_URL": "https://ntfy.example.com/", "NTFY_TOKEN": "tk_x"})
        self.assertEqual((r.full_url, r.get_header("Authorization")), ("https://ntfy.example.com", "Bearer tk_x"))

    def test_refused_is_explained_and_not_repeated(self):
        with self.assertRaisesRegex(RuntimeError, "NTFY_TOKEN"):
            self.send({"NTFY_TOPIC": "abc"}, urllib.error.HTTPError("", 403, "", {}, io.BytesIO()))
        self.assertEqual(self.calls, 1)

    def test_without_a_topic_a_run_still_succeeds(self):
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": ""}, clear=True), mock.patch("sys.argv", ["solio", "--no-solve"]), \
                mock.patch.object(main, "latest_results_file", return_value="x"), mock.patch.object(main, "parse_results_file"), \
                mock.patch.object(main, "format_results_text", return_value="plan"), mock.patch("builtins.print") as said, \
                mock.patch("urllib.request.urlopen") as go:
            self.assertEqual(main.main(), 0)
            main._alert("x", "y", True)
        go.assert_not_called()
        self.assertIn("not set up", str(said.call_args_list))
        self.assertNotIn("Could not send", str(said.call_args_list))


if __name__ == "__main__":
    unittest.main()
