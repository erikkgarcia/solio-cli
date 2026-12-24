import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

from solio_cli import base_team as b

NAMES = "Raya Leno A B C D E Saka Palmer Groß F G H I J".split()


def team(**kw):
    return {"synced_at": "x", "valid_until": "2026-12-26T11:00:00Z", "gameweek": 17, "chip": None, "bank": 8,
            "free_transfers": 1, "players": [{"name": n, "club": "Arsenal", "position": p, "paid": 50}
                                            for n, p in zip(NAMES, b.SLOTS)], **kw}


def slots():
    return [{"name": n.upper(), "paid": 50} for n in NAMES]


class BaseTeam(unittest.TestCase):
    def test_same_team_needs_nothing(self):
        self.assertEqual(b.plan_swaps(slots(), team()["players"]), [])
        self.assertEqual(b.differences({"slots": slots(), "bank": 8, "ft": 1}, team()), [])

    def test_swap_stays_in_position(self):
        t = team()
        t["players"][7]["name"] = "Wirtz"
        self.assertEqual([(i, p["name"]) for i, p in b.plan_swaps(slots(), t["players"])], [(7, "Wirtz")])

    def test_wildcard_ignores_free_transfers_only(self):
        shown = {"slots": slots(), "bank": 7, "ft": 3}
        self.assertEqual(b.differences(shown, team(chip="WC", free_transfers=None)), ["money in the bank"])
        self.assertEqual(len(b.differences(shown, team())), 2)

    def test_club_names(self):
        for solio, fpl, same in (("Leeds United", "Leeds", True), ("Tottenham Hotspur", "Spurs", True),
                                 ("Nottingham Forest", "Nott'm Forest", True), ("Man City", "Man Utd", False),
                                 ("Manchester City", "Man City", True), ("Chelsea", "Ipswich Town", False)):
            self.assertEqual(b._same_club(solio, fpl), same, (solio, fpl))

    def test_chip_transfers_spelling_and_position(self):
        t = team(chip="WC", names=[["Munoz", "MID"], ["Muñoz", "DEF"], ["Ødegaard", "MID"], ["Martinez", "GK"]])
        squad = [{"Raya": "MARTINEZ", "A": "MUÑOZ", "Palmer": "ØDEGAARD"}.get(n, n.upper()) for n in NAMES]
        self.assertEqual(b.chip_transfers(squad, t), [{"out": "Raya", "in": "Martinez"}, {"out": "A", "in": "Muñoz"},
                                                      {"out": "Palmer", "in": "Ødegaard"}])

    def test_old_file_is_ignored(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump(team(), f)
            f.flush()
            os.environ["SOLIO_TEAM_FILE"] = f.name
            self.addCleanup(os.environ.pop, "SOLIO_TEAM_FILE")
            self.assertTrue(b.load_team(datetime(2026, 12, 26, 10, tzinfo=timezone.utc)))
            self.assertIsNone(b.load_team(datetime(2026, 12, 26, 11, tzinfo=timezone.utc)))


if __name__ == "__main__":
    unittest.main()
