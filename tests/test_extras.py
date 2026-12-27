import unittest

from solio_cli.extras import parse_rows

HEAD = ["", "Player", "Mins", "Crossed FKs", "DFK shots", "LHS corners", "RHS corners", "Set-piece xAG/90", "Pens taken/90", "Set-piece xG/90"]


class SetPieces(unittest.TestCase):
    def test_rows(self):
        p = parse_rows(HEAD, [["3", "Szoboszlai", "1191", "100%", "100%", "93%", "80%", "0.179", "0.0755", "0.06"], ["4", "", "", "", "", "", "", "", "", ""],
                              ["5", "New", "400", "–", "", "0%", "7%", "0", "0", "0"]])
        self.assertEqual(p[0], {"name": "Szoboszlai", "minutes": 1191, "free_kicks": 100, "direct": 100, "left": 93, "right": 80, "penalties": 0.0755})
        self.assertEqual((len(p), p[1]["free_kicks"]), (2, 0))

    def test_other_columns(self):
        with self.assertRaises(ValueError):
            parse_rows(["", "Player"], [])


if __name__ == "__main__":
    unittest.main()
