import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from command_suggestions import KNOWN_COMMANDS, suggest_command


class SuggestCommandTestCase(unittest.TestCase):
    def test_suggests_close_known_commands(self):
        cases = (
            (r"\frax", r"\frac"),
            (r"\Lamda", r"\Lambda"),
            (r"\alpah", r"\alpha"),
            (r"\rightarow", r"\rightarrow"),
            (r"\sqr", r"\sqrt"),
        )
        for name, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(suggest_command(name), expected)

    def test_accepts_name_without_backslash(self):
        self.assertEqual(suggest_command("frax"), r"\frac")

    def test_returns_none_for_nonsense_names(self):
        for name in (r"\foo", r"\badcmd", r"\unknowncmd", r"\qwerty", r"\x", "\\", ""):
            with self.subTest(name=name):
                self.assertIsNone(suggest_command(name))

    def test_returns_none_for_known_commands(self):
        for name in (r"\frac", r"\Lambda", "alpha"):
            with self.subTest(name=name):
                self.assertIsNone(suggest_command(name))

    def test_known_commands_are_bare_names(self):
        for command in KNOWN_COMMANDS:
            with self.subTest(command=command):
                self.assertRegex(command, r"^[A-Za-z]+$")


if __name__ == "__main__":
    unittest.main()
