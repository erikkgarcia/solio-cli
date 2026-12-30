import unittest

from solio_cli.minutes import area, describe, parse, parse_all, shares, wanted
from solio_cli.scenarios import WhatIfError

PLAYERS = [("Haaland", "Man City"), ("Groß", "Brighton"), ("Wilson", "Leeds United"), ("Wilson", "Brentford"), ("B.Fernandes", "Man Utd")]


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
        for text, hint in {"Haaland 50%": "what the percentage is for", "Haaland 0% out": "1% to 100%", "Haaland 50/60/20": "can't go up", "Haaland 120/60/20": "can't go up", "Haaland": "not understood", "Haaland 120": "0 to 90", "Halland out": "Did you mean Haaland",
                           "Wilson out": "Wilson (Brentford)", "Haaland out GW18-20": "one gameweek", "Haaland maybe": "not understood"}.items():
            with self.assertRaises(WhatIfError, msg=text) as e:
                parse(text, PLAYERS)
            self.assertIn(hint, str(e.exception), text)
        with self.assertRaises(WhatIfError):
            parse_all(["Haaland out", "haaland 30"], PLAYERS)

    def test_chances(self):
        for text, part in {"Haaland 80% out": 80, "haaland is 80 % out GW18": 80, "Haaland out: 80%": 80, "Haaland out GW18: 80%": 80, "Haaland 80% chance of being rested": 80,
                           "Haaland 100% out": 100}.items():
            p = parse(text, PLAYERS)
            self.assertEqual((p["name"], p["minutes"], p["part"]), ("Haaland", 0, part), text)
        usual, turn = [1.0, 1.0, 0.7], 63
        sliders = lambda text: [round(x, 3) for x in wanted(parse(text, PLAYERS), usual, turn)]  # noqa: E731
        self.assertEqual(sliders("Haaland 80% out"), [0.2, 0.2, 0.14])
        self.assertEqual(sliders("Haaland 50/50%/35"), [0.5, 0.5, 0.35])
        self.assertEqual(sliders("Haaland 50% out"), [0.5, 0.5, 0.35])
        self.assertAlmostEqual(area(wanted(parse("Haaland 80% from the bench", PLAYERS), usual, turn), turn), 0.8 * 30 + 0.2 * area(usual, turn))

    def test_description_can_be_read_again(self):
        for text in ("Haaland out", "Haaland 45", "Haaland 80% out", "gross 70% bench", "Haaland 80/70/50", "wilson (leeds) 20% out"):
            p = parse(text, PLAYERS)
            self.assertEqual(parse(describe(p, club=True), PLAYERS), p, text)

    def test_sliders_give_the_minutes(self):
        for turn in (60, 63, 75):
            for minutes in (0, 10, 30, 45, 60, 80, 90):
                s = shares(minutes, turn)
                self.assertAlmostEqual(area(s, turn), minutes)
                self.assertTrue(1 >= s[0] >= s[1] >= s[2] >= 0)
        self.assertEqual(shares(30, 63)[1:], [0, 0])  # from the bench: never on the pitch long enough for 60 minutes


if __name__ == "__main__":
    unittest.main()
