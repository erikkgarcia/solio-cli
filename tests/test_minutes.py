import unittest

from solio_cli.minutes import describe, parse, parse_all, shares
from solio_cli.whatif import WhatIfError

PLAYERS = [("Haaland", "Man City"), ("Groß", "Brighton"), ("Wilson", "Leeds United"), ("Wilson", "Brentford"), ("B.Fernandes", "Man Utd")]


def area(s, turn):
    return turn / 2 * (s[0] + s[1]) + (90 - turn) / 2 * (s[1] + s[2])


class Minutes(unittest.TestCase):
    def test_wording(self):
        for text, minutes in {"Haaland out": 0, "haaland rested": 0, "Haaland is injured": 0, "Haaland 0": 0, "Haaland 30": 30, "Haaland: 30 min": 30,
                              "haaland plays 30 minutes": 30, "Haaland from the bench": 30, "Haaland 20 from the bench": 20, "Haaland bench": 30,
                              "Haaland comes on 25'": 25, "Haaland out GW18": 0, "Haaland GW18: 45": 45, "Haaland 45 min in GW18": 45}.items():
            p = parse(text, PLAYERS)
            self.assertEqual((p["name"], p["minutes"], p["gw"]), ("Haaland", minutes, 18 if "18" in text else None), text)
        self.assertEqual(describe(parse("gross 15", PLAYERS)), "Groß 15 min")
        self.assertEqual(parse("wilson (leeds) out", PLAYERS)["club"], "Leeds United")
        self.assertEqual(parse("b fernandes 60", PLAYERS)["name"], "B.Fernandes")

    def test_refused_with_a_hint(self):
        for text, hint in {"Haaland out: 50%": "instead of a percentage", "Haaland": "not understood", "Haaland 120": "0 to 90", "Halland out": "Did you mean Haaland",
                           "Wilson out": "Wilson (Brentford)", "Haaland out GW18-20": "one gameweek", "Haaland maybe": "not understood"}.items():
            with self.assertRaises(WhatIfError, msg=text) as e:
                parse(text, PLAYERS)
            self.assertIn(hint, str(e.exception), text)
        with self.assertRaises(WhatIfError):
            parse_all(["Haaland out", "haaland 30"], PLAYERS)

    def test_sliders_give_the_minutes(self):
        for turn in (60, 63, 75):
            for minutes in (0, 10, 30, 45, 60, 80, 90):
                s = shares(minutes, turn)
                self.assertAlmostEqual(area(s, turn), minutes)
                self.assertTrue(1 >= s[0] >= s[1] >= s[2] >= 0)
        self.assertEqual(shares(30, 63)[1:], [0, 0])  # from the bench: never on the pitch long enough for 60 minutes


if __name__ == "__main__":
    unittest.main()
