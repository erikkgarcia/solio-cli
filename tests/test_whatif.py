import unittest

from solio_cli.branches import changes, combine, make_tree, which_checks, with_chance
from solio_cli.edits import wrong_minutes
from solio_cli.plan import shape
from solio_cli.scenarios import WhatIfError, parse, team_code, tidy
from solio_cli.whatif import split

HAALAND, SAKA = "Haaland out GW18-22: 15%", "Saka back: GW20 20%, GW21 40%, GW22 25%, GW23 15%"


class WhatIf(unittest.TestCase):
    def test_parse(self):
        u = parse("Wilson (Fulham) out GW18: 25%")
        self.assertEqual([(o["label"], o["chance"]) for o in u["options"]], [("Wilson plays", 0.75), ("Wilson out GW18", 0.25)])
        self.assertEqual(u["options"][1]["club"], "Fulham")
        self.assertEqual(parse("Man Utd weaker by 20%: 30%")["options"][1]["change"], -0.2)
        for bad in ("Saka", "Saka out: 20%", "Saka out GW22-20: 20%", "Saka out GW20: 100%", "Saka back: GW20 50%, GW21 40%",
                    "Saka back: GW20 100%", "Saka back: GW20 50%, GW20 50%", "Man Utd weaker by 80%: 30%", "Saka out GW39: 20%"):
            with self.assertRaises(WhatIfError, msg=bad):
                parse(bad)

    PLAYERS = [("Haaland", "Man City"), ("Groß", "Brighton"), ("Ødegaard", "Arsenal"), ("Saka", "Arsenal"), ("B.Fernandes", "Man Utd"),
               ("Wilson", "Leeds United"), ("Wilson", "Brentford")]

    def test_loose_wording(self):
        for loose, strict in {
            HAALAND: HAALAND, SAKA: SAKA, "Man Utd weaker by 20%: 30%": "Man Utd weaker by 20%: 30%",
            "haaland injured gw19 to 22 15%": "Haaland out GW19-22: 15%",
            "Haaland is suspended for gameweek 19: 15": "Haaland out GW19: 15%",
            "Haaland out GW19\u2013GW22: 15 %": "Haaland out GW19-22: 15%",
            "gross banned GW19 25%": "Groß out GW19: 25%", "odegaard out GW19: 5%": "Ødegaard out GW19: 5%",
            "b fernandes out GW19: 5%": "B.Fernandes out GW19: 5%",
            "wilson (leeds) out GW19: 5%": "Wilson (Leeds United) out GW19: 5%",
            "saka returns gw20: 60 and gw21: 40": "Saka back: GW20 60%, GW21 40%",
            "Manchester United worse: 30%": "Man Utd weaker by 20%: 30%", "man city 10% better: 25%": "Man City stronger by 10%: 25%",
        }.items():
            self.assertEqual(tidy(loose, self.PLAYERS), strict)
            parse(strict)

    def test_unclear_wording_is_refused_with_a_hint(self):
        for bad, hint in {"Halland out GW19: 15%": "Did you mean Haaland", "Bruno Fernandes out GW19: 15%": "Did you mean B.Fernandes",
                          "Wilson out GW19: 5%": "Write Wilson (Leeds United) or Wilson (Brentford)", "Saka (Brighton) out GW19: 5%": "Did you mean Saka (Arsenal)",
                          "Man Utd weaker 30%": "how much and how likely", "Haaland out: 15%": "write the gameweeks", "Haaland out GW19-22": "how likely",
                          "Haaland out GW18 20": "how likely", "Haaland GW19": "Write it like", "Arsenla worse: 30%": "Did you mean Arsenal",
                          "Haaland back GW20": "return weeks"}.items():
            with self.assertRaises(WhatIfError, msg=bad) as e:
                tidy(bad, self.PLAYERS)
            self.assertIn(hint, str(e.exception))
        self.assertEqual(tidy("Nobody out GW19: 5%"), "Nobody out GW19: 5%")  # no saved list: Solio checks the name later

    def test_team_names(self):
        for code, names in {"MUN": ["Man U", "Man. United", "Manchester Utd.", "man utd"], "MCI": ["Man. City", "Manchester City FC"], "CRY": ["Palace", "C. Palace"],
                            "BHA": ["Brighton & Hove Albion", "Brighton and Hove Albion"], "BOU": ["AFC Bournemouth", "A.F.C. Bournemouth", "B'mouth"],
                            "NFO": ["Nott'm Forest", "Notts Forest", "Forest"], "TOT": ["Spurs", "Tottenham", "Hotspur"], "SUN": ["Sunderland AFC"],
                            "LEE": ["Leeds", "Leeds Utd"], "NEW": ["Newcastle Utd"], "WOL": ["Wolverhampton Wanderers FC"], "HUL": ["Hull City AFC"]}.items():
            for name in names:
                self.assertEqual(team_code(name), code, name)
        for unclear in ("City", "United", "Man", "Reds", "Blues", "FC", "Albion"):
            self.assertIsNone(team_code(unclear), unclear)

    def test_coming_gameweek_is_not_a_branch(self):
        later, now = split(["Haaland 80% out GW18", "saka out GW20-22: 15%", "gross 30 gw18", "Ødegaard out GW18: 50%", "Man Utd worse: 30%",
                            "Haaland out GW20: 10%"], self.PLAYERS, 18)
        self.assertEqual([u["text"] for u in later], ["Saka out GW20-22: 15%", "Man Utd weaker by 20%: 30%", "Haaland out GW20: 10%"])
        self.assertEqual([(p["name"], p["minutes"], p["part"], p["gw"]) for p in now], [("Haaland", 0, 80, 18), ("Groß", 30, 100, 18), ("Ødegaard", 0, 50, 18)])
        for bad, hint in {"Haaland 80% out": "add the gameweek, like \"Haaland 80% out GW18\"", "Halland out GW18": "Did you mean Haaland", "Haaland 40% GW18": "what the percentage"}.items():
            with self.assertRaises(WhatIfError, msg=bad) as e:
                split([bad], self.PLAYERS, 18)
            self.assertIn(hint, str(e.exception))

    def test_all_combinations(self):
        leaves = combine([parse(HAALAND), parse(SAKA)], 19, 29)
        self.assertEqual([round(x["chance"], 4) for x in leaves], [0.17, 0.34, 0.2125, 0.1275, 0.03, 0.06, 0.0375, 0.0225])

    def test_only_one_line_per_player_and_only_later_gameweeks(self):
        with self.assertRaises(WhatIfError):
            combine([parse(HAALAND), parse("Haaland back: GW20 50%, GW21 50%")], 19, 29)
        with self.assertRaises(WhatIfError):
            combine([parse("Haaland out GW18: 15%")], 19, 29)

    def test_branches_split_when_the_news_is_known(self):
        tree = make_tree(combine([parse(SAKA)], 19, 29), 18, 29)
        self.assertEqual((tree["after"], len(tree["branches"]), tree["branches"][0]["weight"]), (18, 1, 1.0))
        split = tree["branches"][0]["next"]
        self.assertEqual((split["after"], [round(b["weight"], 2) for b in split["branches"]]), (19, [0.2, 0.8]))
        later = split["branches"][1]["next"]
        self.assertEqual((later["after"], [round(b["weight"], 2) for b in later["branches"]]), (20, [0.5, 0.5]))
        self.assertEqual(split["branches"][0]["edits"][(20, "player", "Saka", None)], "full")
        self.assertEqual(split["branches"][1]["edits"][(20, "player", "Saka", None)], "out")

    def test_every_branch_gets_exactly_its_changes(self):
        uncertainties = [parse(HAALAND), parse(SAKA), parse("Man Utd weaker by 20%: 30%")]
        expected = {tuple(x["labels"]): x["changes"] for x in combine(uncertainties, 19, 29)}
        got = {}

        def walk(tree, edits, chance):
            for b in tree["branches"]:
                if b["next"]:
                    walk(b["next"], edits | b["edits"], chance * b["weight"])
                else:
                    self.assertEqual(len(b["leaves"]), 1)
                    got[tuple(b["leaves"][0])] = edits | b["edits"]
        walk(make_tree(combine(uncertainties, 19, 29), 18, 29), {}, 1)
        self.assertEqual(got, expected)

    def test_checks(self):
        u = [parse(HAALAND), parse(SAKA)]
        self.assertEqual(which_checks(u), [(0, 1, 0.99), (1, 0, 0.99), (1, 3, 0.99)])
        self.assertAlmostEqual(sum(o["chance"] for o in with_chance(u[1], 3, 0.99)["options"]), 1)
        self.assertEqual(changes(u[0]["options"][0], 19, 29), {})

    def test_minutes_are_checked(self):
        what = {(19, "player", "Haaland", None): "out", (20, "player", "Haaland", None): "full", (19, "team", "MUN", None): -0.2}
        self.assertEqual(wrong_minutes([{"Name": "Haaland", "19_xMins": "0.00", "20_xMins": "85"}], what), [])
        self.assertEqual(wrong_minutes([{"Name": "Haaland", "19_xMins": "85", "20_xMins": "0"}], what), ["Haaland GW19", "Haaland GW20"])
        wilsons = [{"Name": "Wilson", "Team": "Brentford", "19_xMins": "0"}, {"Name": "Wilson", "Team": "Leeds United", "19_xMins": "60"}]
        self.assertEqual(wrong_minutes(wilsons, {(19, "player", "Wilson", "Leeds United"): "out"}), ["Wilson GW19"])
        self.assertEqual(wrong_minutes(wilsons, {(19, "player", "Wilson", "Brentford"): "out"}), [])

    def test_shape_ignores_points(self):
        tree = {"nodes": {"a": {"kind": "planNode", "lines": ["GW18", "60"]}, "e": {"kind": "evaluationNode", "lines": []}}, "edges": [["a", "e"]]}
        self.assertEqual(shape(tree), {"nodes": ["a"], "edges": []})


if __name__ == "__main__":
    unittest.main()
