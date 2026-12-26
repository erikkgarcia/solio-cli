import unittest

from solio_cli.market import MarketError, merge, parse_cards


def card(home, away, *teams):
    return {"when": "Sat 26 Dec 18:30", "teams": [{"team": t, "value": v, "change": c, "down": d}
                                                   for t, (v, c, d) in zip((home, away), teams)]}


class Market(unittest.TestCase):
    def test_views(self):
        goals = parse_cards([card("HUL", "LIV", (1.098, "0.10", False), (2.374, "0.28", False))])
        clean = parse_cards([card("HUL", "LIV", (0.073, "2.8%", True), (0.312, "3.7%", True))])
        self.assertEqual((goals[0], clean[0]), ("goals", "clean"))
        m = merge([(w, *v) for w in ("1d", "8h") for v in (goals, clean)])
        self.assertEqual(m[0]["clean"], [7.3, 31.2])
        self.assertEqual(m[0]["change"]["1d"], {"goals": [0.10, 0.28], "clean": [-2.8, -3.7]})

    def test_incomplete_matches_are_left_out(self):
        goals = parse_cards([card("HUL", "LIV", (1.1, "0.10", False), (2.4, "0.28", False))])
        self.assertEqual(merge([("1d", *goals), ("8h", *goals)]), [])

    def test_changed_page(self):
        with self.assertRaises(MarketError):
            parse_cards([card("HUL", "LIV", (None, "", False), (None, "", False))])


if __name__ == "__main__":
    unittest.main()
