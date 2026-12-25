import unittest

from solio_cli.chips import parse_rows


class Chips(unittest.TestCase):
    def test_rows_sorted_and_chips_in_order(self):
        def row(points, chips):
            return ["", "#1 / Safe", "17–35", points, "±62.5", chips, "Roll", "13", "1m ago"]
        plans = parse_rows([row("1279.0", "TC32 / BB25"), row("1281.4", "FH25 / BB26 / WC31 / TC32"), row("1300", "—")])
        self.assertEqual([p["points"] for p in plans], [1281.4, 1279.0])
        self.assertEqual(plans[1]["chips"], [["BB", 25], ["TC", 32]])


if __name__ == "__main__":
    unittest.main()
