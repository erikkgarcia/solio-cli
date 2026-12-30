import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from solio_cli import cleanup
from solio_cli.cost import check_squad, compare, cost_text, describe, parse, parse_all
from solio_cli.limits import matches
from solio_cli.scenarios import WhatIfError

PLAYERS = [("Haaland", "Man City"), ("Groß", "Brighton"), ("Saka", "Arsenal"), ("Raya", "Arsenal"), ("Wilson", "Leeds United"), ("Wilson", "Brentford")]


def plan(points, *moves):
    return {"now": [], "points": points, "moves": [list(m) for m in moves]}


class Wording(unittest.TestCase):
    def test_wording(self):
        for text, want in {"keep Haaland": "keep Haaland", "Don’t sell haaland": "keep Haaland", "never sell gross": "keep Groß", "avoid Saka": "avoid Saka",
                           "never buy saka": "avoid Saka", "without Saka": "avoid Saka", "don't buy Saka": "avoid Saka", "ban Saka": "avoid Saka"}.items():
            self.assertEqual(describe(parse(text, PLAYERS)), want, text)
        wilson = parse("avoid wilson (leeds)", PLAYERS)
        self.assertEqual((wilson["name"], wilson["club"]), ("Wilson", "Leeds United"))
        self.assertEqual(parse(describe(wilson, club=True), PLAYERS), wilson)

    def test_refused_with_a_hint(self):
        for text, hint in {"Haaland": "not understood", "Haaland out": "not understood", "keep Halland": "Did you mean Haaland", "avoid Wilson": "Wilson (Brentford)",
                           "keep Haaland GW19-22": "whole plan", "avoid Saka 50%": "whole plan"}.items():
            with self.assertRaises(WhatIfError, msg=text) as e:
                parse(text, PLAYERS)
            self.assertIn(hint, str(e.exception), text)
        with self.assertRaises(WhatIfError):
            parse_all(["keep Haaland", "avoid haaland"], PLAYERS)

    def test_only_players_it_makes_sense_for(self):
        check_squad(parse_all(["keep Haaland", "avoid Saka"], PLAYERS), ["Haaland", "Raya"], PLAYERS)
        check_squad(parse_all(["keep Wilson (Leeds)"], PLAYERS), ["Haaland"], PLAYERS)  # a shared name: not known who it is
        for text in ("keep Saka", "avoid Haaland"):
            with self.assertRaises(WhatIfError, msg=text):
                check_squad(parse_all([text], PLAYERS), ["Haaland", "Raya"], PLAYERS)

    def test_rows(self):
        self.assertTrue(matches("Haaland", "Haaland", None))
        self.assertTrue(matches("Wilson(LEE)", "Wilson", "Leeds United"))
        self.assertFalse(matches("Wilson(BRE)", "Wilson", "Leeds United"))
        self.assertFalse(matches("Hall", "Haaland", None))


class Compare(unittest.TestCase):
    def solve(self, plans, texts):
        asked = []

        def solved(limits):
            asked.append(" + ".join(describe(x) for x in limits))
            return plans[asked[-1]]
        return compare(parse_all(texts, PLAYERS), PLAYERS, solved), asked

    def test_costs(self):
        plans = {"": plan(100, (19, "Haaland", "Saka")), "keep Haaland": plan(97.9, (20, "Raya", "Saka")), "avoid Saka": plan(97, (19, "Haaland", "X")),
                 "keep Haaland + avoid Saka": plan(94.3)}
        result, asked = self.solve(plans, ["keep Haaland", "avoid Saka"])
        self.assertEqual([x["cost"] for x in result["limits"]], [2.1, 3])
        self.assertEqual(result["together"]["cost"], 5.7)
        self.assertEqual(len(asked), 4)

    def test_nothing_is_solved_twice(self):
        result, asked = self.solve({"": plan(100, (19, "X", "Y"))}, ["keep Haaland", "avoid Saka"])
        self.assertEqual(asked, [""])
        self.assertTrue(all(x["same"] and x["cost"] == 0 for x in [*result["limits"], result["together"]]))
        result, asked = self.solve({"": plan(100, (19, "X", "Saka")), "avoid Saka": plan(98, (19, "X", "Y"))}, ["keep Haaland", "avoid Saka"])
        self.assertEqual(asked, ["", "avoid Saka"])  # the plan without Saka keeps Haaland as well
        self.assertEqual(result["together"]["cost"], 2)
        self.assertFalse(result["together"]["same"])

    def test_a_shared_name_is_always_solved(self):
        _, asked = self.solve({"": plan(100), "avoid Wilson": plan(100)}, ["avoid Wilson (Leeds)"])
        self.assertEqual(asked, ["", "avoid Wilson"])

    def test_a_plan_that_ignores_the_limit_is_an_error(self):
        wrong = plan(100, (19, "Haaland", "X"))
        with self.assertRaises(WhatIfError):
            self.solve({"": wrong, "keep Haaland": wrong}, ["keep Haaland"])

    def test_text(self):
        self.assertIn("costs nothing", cost_text({"cost": 0, "same": True}))
        self.assertIn("less than 1", cost_text({"cost": -0.3, "same": False}))
        self.assertIn("2.1 points", cost_text({"cost": 2.1, "same": False}))


class CleanUp(unittest.TestCase):
    def test_kept_until_really_removed(self):
        file = Path(tempfile.mkdtemp()) / "cost_state.json"
        limits = [{"what": "keep", "name": "Haaland", "club": None}]
        with mock.patch.multiple(cleanup, LIMITS_FILE=file, reload=mock.DEFAULT, set_limits=mock.DEFAULT, still_set=mock.DEFAULT) as m, \
                contextlib.redirect_stdout(io.StringIO()):
            cleanup.remove_limits(mock.MagicMock())
            m["set_limits"].assert_not_called()
            cleanup.save_limits(limits)
            self.assertEqual(json.loads(file.read_text()), limits)
            m["still_set"].return_value = True
            with self.assertRaises(WhatIfError):
                cleanup.remove_limits(mock.MagicMock())
            self.assertTrue(file.exists())
            m["still_set"].return_value = False
            cleanup.remove_limits(mock.MagicMock())
            self.assertFalse(file.exists())
            self.assertEqual(m["set_limits"].call_args.args[1:], (limits, False))


if __name__ == "__main__":
    unittest.main()
