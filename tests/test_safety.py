import contextlib
import copy
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from solio_cli import browser, cleanup, edits, login, main, plan, scenarios, settings, solve, whatif


def whole():
    nodes = {"root": {"kind": "rootNode", "lines": []}, "base": {"kind": "infoNode", "lines": []}}
    edges, before = [["root", "base"]], "base"
    for gw in range(19, 38):
        nodes[f"g{gw}"] = {"kind": "planNode", "lines": [f"GW{gw}"]}
        edges.append([before, f"g{gw}"])
        before = f"g{gw}"
    return {"nodes": nodes, "edges": edges}


def add(tree, after, name, middle=False):
    """A branch with one gameweek in it. middle: like Solio's first branch, which goes between `after` and the rest of the plan."""
    tree["nodes"] |= {name: {"kind": "infoNode", "lines": [name]}, name + "gw": {"kind": "planNode", "lines": ["GW22"]}}
    if middle:
        tree["edges"] = [[name, b] if a == after else [a, b] for a, b in tree["edges"]]
    tree["edges"] += [[after, name], [name, name + "gw"]]


class CleanUp(unittest.TestCase):
    def setUp(self):
        self.tree, self.deleted, self.chosen = whole(), [], None
        self.file = Path(tempfile.mkdtemp()) / "state.json"

        def click(_page, node, _inner=None):
            self.chosen = node

        def delete(**_):
            self.deleted.append(self.chosen)
            before = next(a for a, b in self.tree["edges"] if b == self.chosen)  # like Solio: what comes after it stays, one place up
            after = plan.children(self.tree, self.chosen)
            del self.tree["nodes"][self.chosen]
            self.tree["edges"] = [e for e in self.tree["edges"] if self.chosen not in e] + [[before, i] for i in after]
        button = mock.MagicMock()
        button.first.click.side_effect = delete
        button.or_.return_value.count.return_value = 0
        self.page = mock.MagicMock()
        self.page.get_by_role.return_value = button
        for name, new in {"BRANCHES_FILE": self.file, "read_tree": lambda _: copy.deepcopy(self.tree), "whole_plan": lambda _: copy.deepcopy(self.tree),
                          "open_optimise_tab": mock.Mock(), "set_horizon": mock.Mock(), "click_node": click}.items():
            for module in (plan, cleanup, whatif):  # everywhere it is used
                if hasattr(module, name):
                    p = mock.patch.object(module, name, new)
                    p.start()
                    self.addCleanup(p.stop)
        p = mock.patch.object(cleanup, "reset_minutes")
        p.start()
        self.addCleanup(p.stop)

    def clean(self):
        with contextlib.redirect_stdout(io.StringIO()):
            cleanup.clean_up(self.page)

    def test_removes_its_own_branches_and_keeps_yours(self):
        cleanup.save_state(self.page)
        add(self.tree, "g20", "ours")
        cleanup.remember(["ours"])
        add(self.tree, "oursgw", "inside")
        cleanup.remember(["inside"])
        add(self.tree, "g21", "yours")
        self.clean()
        self.assertEqual(sorted(self.deleted), ["inside", "insidegw", "ours", "oursgw"])
        self.assertEqual(self.deleted[0], "ours")
        self.assertIn("yoursgw", self.tree["nodes"])
        self.assertFalse(self.file.exists())

    def test_your_branch_further_on_than_ours(self):
        cleanup.save_state(self.page)
        add(self.tree, "g20", "ours", middle=True)
        cleanup.remember(["ours"])
        add(self.tree, "g24", "yours", middle=True)
        self.clean()
        self.assertEqual(sorted(self.deleted), ["ours", "oursgw"])
        self.assertTrue({"yours", "yoursgw", "g25", "g37"} <= set(self.tree["nodes"]))

    def test_nothing_made(self):
        cleanup.save_state(self.page)
        add(self.tree, "g21", "yours")
        self.clean()
        self.assertEqual(self.deleted, [])

    def test_a_missing_gameweek_is_noticed(self):
        cleanup.save_state(self.page)
        del self.tree["nodes"]["g30"]
        with self.assertRaises(scenarios.WhatIfError):
            self.clean()
        self.assertTrue(self.file.exists())

    def test_refused_run_leaves_nothing(self):
        two = [scenarios.parse("Haaland out GW20-23: 15%"), scenarios.parse("Saka out GW21: 20%")]
        with self.assertRaises(scenarios.WhatIfError), contextlib.redirect_stdout(io.StringIO()):
            whatif.run(self.page, two, {"horizon_weeks": 12}, False, 2)
        self.assertFalse(self.file.exists())


class Checks(unittest.TestCase):
    def test_player_missing_from_the_file(self):
        rows = [{"Name": "Saka", "Team": "Arsenal", "20_xMins": "0", "21_xMins": ""}]
        self.assertEqual(len(edits.wrong_minutes(rows, {(20, "player", "Haaland", None): "out"})), 1)
        self.assertEqual(edits.wrong_minutes(rows, {(g, "player", "Saka", None): "out" for g in (20, 21)}), [])

    def test_old_pages(self):
        folder = Path(tempfile.mkdtemp())
        for n in range(5):
            (folder / f"results_{n}.html").touch()
            (folder / f"results_{n}.json").touch()
        with mock.patch.object(solve, "OUTPUT_DIR", folder):
            solve.remove_old_pages(2)
        self.assertEqual(sorted(f.name for f in folder.glob("*.html")), ["results_3.html", "results_4.html"])
        self.assertEqual(len(list(folder.glob("*.json"))), 5)


class Team(unittest.TestCase):
    def page(self, window, shown):
        page = mock.MagicMock()
        page.get_by_role.return_value.filter.return_value.count.return_value = window
        page.evaluate.return_value = shown
        return page

    def test_window(self):
        with self.assertRaises(login.NoTeam):
            login.check_team(self.page(1, False))
        login.check_team(self.page(0, True))
        login.check_team(self.page(0, False), timeout_s=0)  # unsure: go on as before


class Settings(unittest.TestCase):
    def load(self, text):
        folder = Path(tempfile.mkdtemp())
        (folder / "solver_settings.yaml").write_text(text)
        with mock.patch.object(settings, "PROJECT_ROOT", folder):
            return settings.load_solver_settings(verbose=False)

    def test_mistakes(self):
        for text in ("horizon_weeks: 12\n  preset: [safe", "horizn_weeks: 12", "horizon_weeks: twelve", "risk_preference: 7", "just text", "preset: 3"):
            with self.subTest(text), self.assertRaises(settings.SettingsError):
                self.load(text)

    def test_good(self):
        self.assertEqual(self.load("horizon_weeks: 12\npreset:\n"), {"horizon_weeks": 12, "preset": None})
        self.assertEqual(self.load("# nothing\n"), settings.get_default_settings())


class Alerts(unittest.TestCase):
    def alert(self, **patches):
        with mock.patch.object(sys, "argv", ["solio"]), mock.patch.object(main, "_alert") as alert, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(main, "load_solver_settings", patches.get("settings", mock.Mock(return_value={}))), \
                mock.patch.object(main, "create_browser_context", patches.get("browser")):
            self.assertEqual(main.main(), 1)
        alert.assert_called_once()
        return alert.call_args.args[0]

    def test_every_failure_is_told(self):
        self.assertEqual(self.alert(browser=mock.Mock(side_effect=browser.ProfileBusy("busy"))), "run skipped")
        self.assertEqual(self.alert(browser=mock.Mock(side_effect=RuntimeError("no chromium"))), "run failed")
        self.assertEqual(self.alert(settings=mock.Mock(side_effect=settings.SettingsError("typo"))), "settings not understood")
        with mock.patch.object(main, "open_solio", side_effect=login.NoTeam("which team")):
            self.assertEqual(self.alert(browser=mock.Mock(return_value=(mock.MagicMock(), mock.MagicMock()))), "choose your team in Solio")


if __name__ == "__main__":
    unittest.main()
