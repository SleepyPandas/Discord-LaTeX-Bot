import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from unicode_math import replace_unicode_math


class ReplaceUnicodeMathTestCase(unittest.TestCase):
    def test_replaces_single_symbols_with_ensuremath_commands(self):
        cases = {
            "π": r"\ensuremath{\pi}",
            "Δ": r"\ensuremath{\Delta}",
            "ε": r"\ensuremath{\varepsilon}",
            "±": r"\ensuremath{\pm}",
            "×": r"\ensuremath{\times}",
            "≤": r"\ensuremath{\leq}",
            "⋆": r"\ensuremath{\star}",
            "ℱ": r"\ensuremath{\mathcal{F}}",
            "ℝ": r"\ensuremath{\mathbb{R}}",
            "→": r"\ensuremath{\to}",
            "°": r"\ensuremath{^{\circ}}",
        }
        for symbol, expected in cases.items():
            with self.subTest(symbol=symbol):
                self.assertEqual(replace_unicode_math(symbol), expected)

    def test_distinguishes_lookalike_code_points(self):
        self.assertEqual(replace_unicode_math("\u00b5"), r"\ensuremath{\mu}")
        self.assertEqual(replace_unicode_math("\u2206"), r"\ensuremath{\Delta}")
        self.assertEqual(replace_unicode_math("\u2126"), r"\ensuremath{\Omega}")

    def test_merges_superscript_runs_into_one_superscript(self):
        self.assertEqual(replace_unicode_math("x²³"), r"x\ensuremath{^{23}}")
        self.assertEqual(replace_unicode_math("x⁻¹"), r"x\ensuremath{^{-1}}")
        self.assertEqual(replace_unicode_math("e = mc²"), r"e = mc\ensuremath{^{2}}")

    def test_merges_subscript_runs_into_one_subscript(self):
        self.assertEqual(replace_unicode_math("x₁₂"), r"x\ensuremath{_{12}}")
        self.assertEqual(replace_unicode_math("aₙ₊₁"), r"a\ensuremath{_{n+1}}")

    def test_keeps_adjacent_superscript_and_subscript_runs_separate(self):
        self.assertEqual(replace_unicode_math("x₁²"), r"x\ensuremath{_{1}}\ensuremath{^{2}}")

    def test_square_root_takes_number_letter_or_braced_argument(self):
        self.assertEqual(replace_unicode_math("√2"), r"\ensuremath{\sqrt{2}}")
        self.assertEqual(replace_unicode_math("√2.25"), r"\ensuremath{\sqrt{2.25}}")
        self.assertEqual(replace_unicode_math("√x"), r"\ensuremath{\sqrt{x}}")
        self.assertEqual(replace_unicode_math("√{x+1}"), r"\ensuremath{\sqrt{x+1}}")
        self.assertEqual(
            replace_unicode_math(r"√{\frac{1}{2}}"),
            r"\ensuremath{\sqrt{\frac{1}{2}}}",
        )

    def test_square_root_argument_is_converted_too(self):
        self.assertEqual(
            replace_unicode_math("√{b²-4ac}"),
            r"\ensuremath{\sqrt{b\ensuremath{^{2}}-4ac}}",
        )
        self.assertEqual(
            replace_unicode_math("√{√2}"),
            r"\ensuremath{\sqrt{\ensuremath{\sqrt{2}}}}",
        )

    def test_lone_square_root_becomes_surd(self):
        self.assertEqual(replace_unicode_math("√"), r"\ensuremath{\surd}")
        self.assertEqual(replace_unicode_math("√(x+1)"), r"\ensuremath{\surd}(x+1)")
        self.assertEqual(replace_unicode_math("√{x+1"), r"\ensuremath{\surd}{x+1")

    def test_cube_and_fourth_roots(self):
        self.assertEqual(replace_unicode_math("∛8"), r"\ensuremath{\sqrt[3]{8}}")
        self.assertEqual(replace_unicode_math("∜{x}"), r"\ensuremath{\sqrt[4]{x}}")

    def test_braces_replacement_after_superscript_or_subscript_marker(self):
        self.assertEqual(replace_unicode_math("e^π"), r"e^{\ensuremath{\pi}}")
        self.assertEqual(replace_unicode_math("x_α"), r"x_{\ensuremath{\alpha}}")
        self.assertEqual(replace_unicode_math("e^√2"), r"e^{\ensuremath{\sqrt{2}}}")

    def test_converts_quadratic_formula_from_production_log(self):
        self.assertEqual(
            replace_unicode_math(r"x = \frac{-b±\sqrt{b²-4ac}}{2a}"),
            r"x = \frac{-b\ensuremath{\pm}\sqrt{b\ensuremath{^{2}}-4ac}}{2a}",
        )

    def test_leaves_non_math_text_untouched(self):
        cases = (
            "café naïve Ångström straße señor",
            "Привет, мир",
            "中文 日本語 한국어",
            r"\text{Firma zatrudnia 160 osób}",
            r"\frac{1}{2} + \alpha^2",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(replace_unicode_math(text), text)

    def test_preserves_line_count(self):
        expr = "a² + b²\n= c²\n\n√2 ≈ 1.414"
        self.assertEqual(
            len(replace_unicode_math(expr).splitlines()),
            len(expr.splitlines()),
        )


if __name__ == "__main__":
    unittest.main()
