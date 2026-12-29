import unittest

from solio_cli.insight import parse_analysis
from solio_cli.notify import format_results_ntfy
from solio_cli.parser import parse_results_data

TEXT = """PLANS
Analysis
GW18–29
Weak Spots
2 weak spots
KEY BETS
BETTING FOR
PLAYERS
Gibbs-White
+40.8 pts
You: 12/12 GWs (C 1) · Field: 27% EO
TEAMS
NFO
Offence
+40.0 pts
You 4.7 vs field 1.4 pts/GW
BETTING AGAINST
PLAYERS
Wirtz
-39.6 pts
You: not owned · Field: 60% EO
WEAK SPOTS
2 weak spots
Starters projected to score less than a similar-priced or cheaper alternative.
Rogers
5.1 pts/GW
Wirtz +10.7 pts · £8.1m
+1 more weak spot (showing the biggest upgrades)
"""


def result(points, alternatives):
    return parse_results_data({"gameweeks": [{"gameweek": "GW18", "points": 60.0, "transfers": []},
                                             {"gameweek": "GW19", "points": 61.0, "transfers": []}],
                               "evaluation": {"points": points}, "alternatives": alternatives})


class Insight(unittest.TestCase):
    def test_analysis(self):
        a = parse_analysis(TEXT)
        self.assertEqual(a["for"], [{"player": "Gibbs-White", "points": 40.8, "you": "12/12 GWs (C 1)", "field": 27}])
        self.assertEqual([(b["player"], b["points"], b["you"]) for b in a["against"]], [("Wirtz", -39.6, "not owned")])
        self.assertEqual(a["weak"], [{"player": "Rogers", "points": 5.1, "better": "Wirtz", "gain": 10.7, "price": 8.1}])
        self.assertEqual((a["weak_total"], a["weeks"]), (2, "GW18–29"))

    def test_no_weak_spots(self):
        text = TEXT[:TEXT.index("WEAK SPOTS")] + "WEAK SPOTS\nNo weak spots\n"
        self.assertEqual((parse_analysis(text)["weak"], parse_analysis(text)["weak_total"]), ([], 0))

    def test_changed_page(self):
        self.assertIsNone(parse_analysis("Analysis\nsomething else"))
        self.assertIsNone(parse_analysis(TEXT.replace(" pts · £8.1m", " points")))

    def test_next_best(self):
        move = [{"out": "Tavernier", "in": "Szoboszlai"}]
        r = result(775.4, [{"points": 772.8, "transfers": move}])
        self.assertEqual(r.next_best, "Tavernier → Szoboszlai (2.6 pts behind)")
        self.assertEqual(format_results_ntfy(r)[1].count("Next best"), 1)
        self.assertEqual(result(775.4, [{"points": 775.4, "transfers": move}]).next_best, "Tavernier → Szoboszlai (equal)")
        self.assertEqual(result(775.0, [{"points": 775.4, "transfers": move}]).next_best, "Tavernier → Szoboszlai (0.4 pts ahead)")
        self.assertNotIn("Next best", format_results_ntfy(result(775.4, []))[1])


if __name__ == "__main__":
    unittest.main()
