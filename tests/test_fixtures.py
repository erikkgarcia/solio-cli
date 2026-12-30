import unittest

from solio_cli.chips import parse_match, parse_plan, parse_rows
from solio_cli.branches import combine, make_tree, reduce, within
from solio_cli.cleanup import weeks_added
from solio_cli.fixtures import _is_right
from solio_cli.scenarios import WhatIfError, parse, parse_fixture, tidy

CHANCES = {"EVE-TOT": {"week": 30, "chances": {25: 3, 30: 82, 32: 3, 35: 6, 36: 6}}, "FUL-LIV": {"week": 25, "chances": {25: 60, 30: 19, 32: 7, 35: 7, 36: 7}},
           "IPS-CRY": {"week": 30, "chances": {25: 2, 26: 2, 30: 81, 32: 3, 35: 6, 36: 6}},
           "MCI-MUN": {"week": 32, "chances": {25: 7, 26: 7, 30: 18, 32: 28, 35: 20, 36: 20}}}
ONE, TWO = "FUL-LIV or IPS-CRY moves from GW30", "EVE-TOT or MCI-MUN moves from GW30"


def options(text, start, end):
    from unittest.mock import patch
    with patch("solio_cli.scenarios.saved_chances", return_value=CHANCES):
        return within(parse(tidy(text)), start, end)


class Fixtures(unittest.TestCase):
    def test_wording(self):
        self.assertEqual(tidy("Fulham v Liverpool: gw25 60, gw30 40", None, CHANCES), "FUL-LIV: GW25 60%, GW30 40%")
        self.assertEqual(tidy("ful-liv moves", None, CHANCES), "FUL-LIV: GW25 60%, GW30 19%, GW32 7%, GW35 7%, GW36 7%")
        full = tidy(ONE, None, CHANCES)
        self.assertEqual(tidy(full, None, CHANCES), full)
        self.assertNotIn("GW30 ", full.partition(":")[2])
        for bad in ("ARS-LIV moves", "FUL-LIV: GW25 60%, GW30 10%", "FUL-LIV or IPS-CRY moves", "FUL-LIV or MCI-MUN or IPS-CRY moves from GW30"):
            with self.assertRaises(WhatIfError, msg=bad):
                tidy(bad, None, CHANCES)

    def test_only_what_shows_in_the_plan(self):
        found = options(ONE, 19, 29)["options"]
        self.assertEqual([(o["label"], round(o["chance"], 2)) for o in found], [("FUL-LIV in GW25", 0.6), ("FUL-LIV or IPS-CRY not in GW19–29", 0.4)])
        self.assertAlmostEqual(sum(o["chance"] for o in found), 1)
        with self.assertRaises(WhatIfError):
            options(ONE, 19, 24)

    def test_exactly_one_of_two_moves(self):
        leaves = combine([options(ONE, 19, 36), options(TWO, 19, 36)], 19, 36)
        self.assertAlmostEqual(sum(leaf["chance"] for leaf in leaves), 1)
        for leaf in leaves:
            for a, b in (("FUL-LIV", "IPS-CRY"), ("EVE-TOT", "MCI-MUN")):
                self.assertEqual((leaf["where"][a] == 30) + (leaf["where"][b] == 30), 1)

    def test_no_club_plays_two_moved_matches_in_a_week(self):
        chances = {"FUL-LIV": {"week": 25, "chances": {25: 50, 26: 50}}, "LIV-NEW": {"week": 25, "chances": {25: 50, 26: 50}}}
        both = [within(parse(tidy(f"{m}: GW25 50%, GW26 50%", None, chances)), 19, 29) for m in chances]
        leaves = combine(both, 19, 29)
        self.assertEqual([round(leaf["chance"], 2) for leaf in leaves], [0.5, 0.5])
        self.assertTrue(all(len(set(leaf["where"].values())) == 2 for leaf in leaves))

    def test_unlikely_weeks_stay_with_their_match(self):
        text = "FUL-LIV or IPS-CRY moves from GW30: FUL-LIV GW25 60%, FUL-LIV GW32 21%, IPS-CRY GW25 2%, IPS-CRY GW26 2%, IPS-CRY GW32 15%"
        u = within(parse_fixture(text, {}), 20, 30)
        self.assertEqual([(o["moved"], round(o["chance"], 3)) for o in u["options"]], [("FUL-LIV", 0.6), ("FUL-LIV", 0.21), ("IPS-CRY", 0.19)])

    def test_fewer_combinations_keep_all_the_chance(self):
        every = combine([options(ONE, 19, 36), options(TWO, 19, 36)], 19, 36)
        few = reduce(every, 6)
        self.assertEqual(len(few), 6)
        self.assertAlmostEqual(sum(leaf["chance"] for leaf in few), 1)
        early = sum(leaf["chance"] for leaf in few if leaf["where"]["FUL-LIV"] == 25)
        self.assertTrue(0.5 < early < 0.75)

    def test_a_match_is_in_no_week_until_its_week_is_known(self):
        tree = make_tree(combine([options(ONE, 19, 36)], 19, 36), 18, 36)
        self.assertEqual(tree["after"], 24)
        self.assertEqual(sorted((str(b["board"]["FUL-LIV"]), str(b["board"]["IPS-CRY"])) for b in tree["branches"]),
                         [("25", "30"), ("30", "None"), ("None", "30")])
        self.assertAlmostEqual(sum(b["weight"] for b in tree["branches"]), 1)

    def test_place_on_the_board(self):
        self.assertTrue(_is_right("A", 25, {}, [30, 31], 36))        # already played
        self.assertTrue(_is_right("A", None, {"A": 32}, [25, 26], 29))  # after the plan
        self.assertFalse(_is_right("A", None, {"A": 25}, [25, 26], 29))
        self.assertFalse(_is_right("A", 25, {"A": 30}, [25, 26], 36))

    def test_a_longer_plan_is_noticed(self):
        node = lambda gw: {"kind": "planNode", "lines": [f"GW{gw}"]}  # noqa: E731
        self.assertEqual(weeks_added({"nodes": {"a": node(18), "b": node(29), "c": node(36)}}, {"a", "b"}), 7)
        self.assertEqual(weeks_added({"nodes": {"a": node(18), "b": node(29)}}, {"a", "b"}), 0)

    def test_chips_in_different_weeks_per_branch(self):
        cells = ["", "#1", "18–36", "1286.0", "±63", "FH29,30 WC31 TC32 BB36", "", "", ""]
        self.assertEqual(parse_rows([cells])[0]["chips"], [["FH", 29], ["FH", 30], ["WC", 31], ["TC", 32], ["BB", 36]])

    def test_own_chip_plan(self):
        want = [["FH", 29], ["WC", 32], ["BB", 34], ["TC", 35]]
        for text in ("WC32 BB34 TC35 FH29", "fh29, wc 32 / bb GW34; TC gw35"):
            self.assertEqual(parse_plan(text), want)
        for bad in ("", "WC32 banana", "WC32 WC33", "WC32 BB32", "XX20"):
            with self.assertRaises(WhatIfError, msg=bad):
                parse_plan(bad)
        self.assertEqual(parse_match("FUL-LIV GW25"), ("FUL-LIV", 25))


if __name__ == "__main__":
    unittest.main()
