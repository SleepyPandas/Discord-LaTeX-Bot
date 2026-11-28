import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import latex_module


_BANNED_ERROR_PHRASES = (
    "Fatal error occurred",
    "File ended while scanning",
    "Emergency stop",
    "Runaway argument",
    "main.tex:",
)


_TEXT_WITH_INLINE_MATH_CASES = (
    (
        r"Firma $\text{F}$ zatrudnia $160$ osób. Rozkład płac brutto pracowników "
        r"tej firmy przedstawia poniższy diagram."
    ),
    r"$A_{\text{x}}$ = $250 \text{ J}$",
    (
        r"Let $f(x) = x^2 + 1$ for all real $x$. We want the minimum of $f$ on $[-1, 2]$."
        "\n\n"
        r"Since $f'(x) = 2x$, the only critical point is $x = 0$, so the minimum is $f(0) = 1$."
    ),
)


def _toolchain_available() -> bool:
    return bool(shutil.which("pdflatex"))


def _png_width(path: str) -> int:
    return int.from_bytes(Path(path).read_bytes()[16:20], "big")


def _pgfplots_document(plot_expr: str) -> str:
    return (
        "\\documentclass{article}\n"
        "\\usepackage{pgfplots}\n"
        "\\pgfplotsset{compat=1.18}\n"
        "\\begin{document}\n"
        "\\begin{tikzpicture}\n"
        "\\begin{axis}[xlabel=$x$, ylabel=$y$]\n"
        f"\\addplot [thick, blue] {{{plot_expr}}};\n"
        "\\end{axis}\n"
        "\\end{tikzpicture}\n"
        "\\end{document}"
    )


class LatexFriendlyRegressionTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _toolchain_available():
            raise unittest.SkipTest("pdflatex is unavailable")

        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "smoke")
            result = latex_module.text_to_latex(r"\frac{1}{2}", output_base)
            if result is not True:
                raise unittest.SkipTest(f"renderer unavailable: {result}")

    def assertFriendlyFailure(self, expr: str, expected_substrings: tuple[str, ...]) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        for substring in expected_substrings:
            self.assertIn(substring, result)
        for banned_phrase in _BANNED_ERROR_PHRASES:
            self.assertNotIn(banned_phrase, result)

    def test_common_failure_messages_are_friendly(self):
        cases = (
            (
                r"\frac{1}{2",
                ("LaTeX syntax error (line 1):", r"Missing `}` to finish `\frac{...}{...}`."),
            ),
            (
                r"\text{hello",
                ("LaTeX syntax error (line 1):", r"Missing `}` to finish `\text{...}`."),
            ),
            (
                r"\sqrt{2",
                ("LaTeX syntax error (line 1):", r"Missing `}` to finish `\sqrt{...}`."),
            ),
            (
                "\\begin{aligned}\na&=b",
                ("LaTeX syntax error (line 1):", r"Missing `\end{aligned}` to close the environment."),
            ),
            (
                r"\begin{bmatrix}1 & 2",
                ("LaTeX syntax error (line 1):", r"Missing `\end{bmatrix}` to close the environment."),
            ),
            (
                r"\left( x+1",
                ("LaTeX syntax error (line 1):", r"Missing `\right` to match `\left`."),
            ),
            (
                r"$x+1",
                ("LaTeX syntax error (line 1):", "Missing closing `$` to finish the math expression."),
            ),
            (
                r"\foo + 1",
                ("LaTeX command error (line 1):", r"`\foo` is undefined."),
            ),
            (
                "\\usepackage{minted}\n\\begin{document}x\\end{document}",
                ("Unsupported LaTeX feature (line 1):", "package `minted` requires shell escape"),
            ),
            (
                r"\frac{\foo}{2}",
                ("LaTeX command error (line 1):", r"`\foo` is undefined."),
            ),
            (
                r"\alpha + \beta + \unknowncmd + \gamma",
                ("LaTeX command error (line 1):", r"`\unknowncmd` is undefined."),
            ),
        )

        for expr, expected_substrings in cases:
            with self.subTest(expr=expr):
                self.assertFriendlyFailure(expr, expected_substrings)

    def test_common_success_cases_still_render(self):
        cases = (
            r"\frac{1}{2}",
            r"\text{hello}",
            r"\begin{aligned}a&=b\end{aligned}",
            r"\begin{bmatrix}1 & 2\\3 & 4\end{bmatrix}",
            r"\begin{align*} 1 &= 1 \\ \implies 1 &= (1 + 1) - 1 \end{align*}",
            r"\begin{gather*} x = 1 \end{gather*}",
            "\\begin{tikzcd}\nA \\arrow[r] & B\n\\end{tikzcd}",
        )

        for expr in cases:
            with self.subTest(expr=expr):
                with tempfile.TemporaryDirectory() as temp_dir:
                    output_base = str(Path(temp_dir) / "success")
                    result = latex_module.text_to_latex(expr, output_base)

                self.assertIs(result, True)

    def test_inputs_missing_known_packages_render(self):
        cases = (
            "\\begin{tikzcd}\nA \\arrow[r, \"f\"] \\arrow[d] & B \\arrow[d] \\\\\nC \\arrow[r] & D\n\\end{tikzcd}",
            (
                "\\begin{tikzpicture}\n"
                "\\begin{axis}[xlabel=$x$, ylabel=$y$]\n"
                "\\addplot[domain=-2:2] {x^2};\n"
                "\\end{axis}\n"
                "\\end{tikzpicture}"
            ),
            r"\begin{circuitikz}\draw (0,0) to[R=$R_1$] (2,0);\end{circuitikz}",
            r"\mathscr{F}",
            r"\cancel{x} + \cancelto{0}{y}",
            r"\bm{v} \cdot \bm{w}",
            r"f \coloneqq g",
            (
                "\\documentclass{article}\n"
                "\\usepackage[fleqn]{amsmath}\n"
                "\\begin{document}\n"
                "$a \\coloneqq b$\n"
                "\\end{document}"
            ),
        )

        for expr in cases:
            with self.subTest(expr=expr):
                with tempfile.TemporaryDirectory() as temp_dir:
                    output_base = str(Path(temp_dir) / "auto_package")
                    result = latex_module.text_to_latex(expr, output_base)

                self.assertIs(result, True)

    def test_circuitikz_renders_tightly_cropped(self):
        expr = r"\begin{circuitikz}\draw (0,0) to[R=$R_1$] (2,0) to[C] (4,0);\end{circuitikz}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "circuitikz_crop")
            result = latex_module.text_to_latex(expr, output_base, dpi=300)
            self.assertIs(result, True)
            png_bytes = Path(output_base + ".png").read_bytes()

        self.assertTrue(png_bytes.startswith(b"\x89PNG"))
        width, height = struct.unpack(">II", png_bytes[16:24])
        self.assertLess(width, 1000)
        self.assertLess(height, 1000)

    def test_auto_added_command_packages_render_on_dvipng_fast_path(self):
        if not (shutil.which("latex") and shutil.which("dvipng")):
            self.skipTest("latex or dvipng is unavailable")

        for expr in (r"\mathscr{F}", r"\cancel{x}", r"\bm{x}", r"a \coloneqq b"):
            with self.subTest(expr=expr):
                render_request = latex_module._prepare_render_request(expr, 300)
                self.assertTrue(latex_module._is_dvipng_fast_path_eligible(render_request.source_expr))

                png_bytes = latex_module.InlineDviPngRenderer().compile(
                    render_request.latex_code,
                    transparent=True,
                    dpi=300,
                )

                self.assertTrue(png_bytes.startswith(b"\x89PNG"))

    def test_errors_after_auto_added_packages_point_at_user_lines(self):
        cases = (
            (
                "\\begin{tikzcd}\nA \\arrow[r] & B\n\\end{tikzcd}\n\\vspace{abc}",
                "LaTeX syntax error (line 4):",
            ),
            (
                "\\begin{document}\n\\begin{tikzcd}\nA \\arrow[r] & B\n\\end{tikzcd}\n\\vspace{abc}\n\\end{document}",
                "LaTeX syntax error (line 5):",
            ),
            (
                "\\documentclass{article}\n\\begin{document}\n$\\mathscr{F}$\n\\vspace{abc}\n\\end{document}",
                "LaTeX syntax error (line 4):",
            ),
        )

        for expr, expected_prefix in cases:
            with self.subTest(expr=expr):
                self.assertFriendlyFailure(expr, (expected_prefix, "Missing number, treated as zero."))

    def test_text_with_inline_math_renders_with_dvipng(self):
        for expr in _TEXT_WITH_INLINE_MATH_CASES:
            with self.subTest(expr=expr):
                with tempfile.TemporaryDirectory() as temp_dir:
                    output_base = str(Path(temp_dir) / "text_dvipng")
                    with patch.object(
                        latex_module,
                        "Latex2PNG",
                        side_effect=AssertionError("dvipng fast path should not fall back"),
                    ):
                        result = latex_module.text_to_latex(expr, output_base)

                self.assertIs(result, True)

    def test_text_with_inline_math_renders_with_pdflatex(self):
        for expr in _TEXT_WITH_INLINE_MATH_CASES:
            with self.subTest(expr=expr):
                with tempfile.TemporaryDirectory() as temp_dir:
                    output_base = str(Path(temp_dir) / "text_pdflatex")
                    with patch.object(latex_module, "_is_dvipng_fast_path_eligible", return_value=False):
                        result = latex_module.text_to_latex(expr, output_base)

                self.assertIs(result, True)

    def test_short_text_with_inline_math_shrinks_to_natural_width(self):
        expr = r"$A_{\text{x}}$ = $250 \text{ J}$"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "text_short")
            with patch.object(latex_module, "_is_dvipng_fast_path_eligible", return_value=False):
                result = latex_module.text_to_latex(expr, output_base)
            width = _png_width(output_base + ".png")

        self.assertIs(result, True)
        self.assertLess(width, 600)

    def test_nested_command_does_not_blame_outer_command(self):
        expr = r"\frac{\foo}{2}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_nested")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn(r"`\foo` is undefined", result)
        self.assertNotIn(r"`\frac`", result)

    def test_multiline_failure_shows_snippet(self):
        expr = "\\begin{align*}\n1 &= 1 \\\\\n\\badcmd &= 2\n\\end{align*}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_multiline")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn("LaTeX command error (line 3):", result)
        self.assertIn("`\\badcmd` is undefined.", result)
        # Verify 3-line context inside text code block: line before (2), target line (3), line after (4)
        self.assertIn("```text\n", result)
        self.assertIn("  2 | 1 &= 1 \\\\", result)
        self.assertIn("> 3 | \\badcmd &= 2", result)
        self.assertIn("  4 | \\end{align*}", result)
        self.assertIn("\n```", result)

    def test_multiline_failure_on_empty_line_shows_context_snippet(self):
        # Empty line following \\ causes a syntax error; verify empty line is preserved in snippet
        expr = "\\begin{align*}\n1 &= 1 \\\\\n\n2 &= 2\n\\end{align*}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_empty_line")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn("LaTeX syntax error (line 3):", result)
        self.assertIn("```text\n", result)
        self.assertIn("  2 | 1 &= 1 \\\\", result)
        self.assertIn("> 3 |", result)
        self.assertIn("  4 | 2 &= 2", result)
        self.assertIn("\n```", result)

    def test_undefined_command_with_nu_in_expression_identifies_correct_command(self):
        expr = r"R_{\mu \nu} - \frac{1}{2}Rg_{\mu \nu} + \Lamda g_{\mu \nu} = \kappa T_{\mu \nu}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_nu_typo")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn(r"`\Lamda` is undefined", result)
        self.assertNotIn(r"`\mu`", result)
        self.assertIn(r"Did you mean `\Lambda`?", result)

    def test_undefined_command_typo_suggests_close_command(self):
        self.assertFriendlyFailure(
            r"\frax{1}{2}",
            ("LaTeX command error (line 1):", r"`\frax` is undefined.", r"Did you mean `\frac`?"),
        )

    def test_unrecognisable_undefined_command_gets_no_suggestion(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_no_suggestion")
            result = latex_module.text_to_latex(r"\foo + 1", output_base)

        self.assertIsInstance(result, str)
        self.assertIn(r"`\foo` is undefined.", result)
        self.assertNotIn("Did you mean", result)

    def test_pgfplots_implicit_multiplication_gets_explicit_hint(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_pgfplots_multiplication")
            result = latex_module.text_to_latex(_pgfplots_document("2x"), output_base)

        self.assertIsInstance(result, str)
        self.assertIn(
            "LaTeX syntax error (line 7): pgfplots needs explicit multiplication: "
            "write `2*x` instead of `2x`.",
            result,
        )
        self.assertIn("> 7 | \\addplot [thick, blue] {2x};", result)
        self.assertNotIn("PGF Math Error", result)
        for banned_phrase in _BANNED_ERROR_PHRASES:
            self.assertNotIn(banned_phrase, result)

    def test_pgfplots_explicit_multiplication_renders(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "success_pgfplots_multiplication")
            result = latex_module.text_to_latex(_pgfplots_document("2*x"), output_base)

        self.assertIs(result, True)

    def test_real_compiler_no_line_to_end_error_not_truncated(self):
        expr = "\\begin{document}\n\\\\\n\\end{document}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_no_line_to_end")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn("There's no line here to end.", result)
        self.assertNotIn("There's no line here to.", result)

    def test_real_compiler_long_environment_name_error_not_truncated(self):
        env = "undefinedenvironmentwithaveryveryveryveryveryveryveryveryveryveryveryverylongname"
        expr = f"\\begin{{document}}\n\\begin{{{env}}}\n\\end{{{env}}}\n\\end{{document}}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_long_env")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn(env, result)
        self.assertIn("is unavailable in this renderer", result)

    def test_real_compiler_standard_tex_error_extracted(self):
        expr = "\\begin{document}\n\\vspace{abc}\n\\end{document}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_standard_tex_error")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn("Missing number, treated as zero.", result)
        self.assertNotIn("incomplete or unsupported in this renderer", result)

    def test_real_compiler_long_undefined_command_extracted_not_truncated(self):
        long_cmd = "\\thisisaveryveryveryveryveryveryveryveryveryverylongundefinedcommandname"
        expr = f"\\frac{{1}}{{{long_cmd}}}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_long_cmd")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn(long_cmd, result)
        self.assertIn("is undefined.", result)

    def test_real_compiler_snippet_with_backticks_preserves_code_block(self):
        # When user code contains comments or text with triple backticks, the snippet codeblock must remain valid
        triple_bt = chr(96) * 3
        expr = f"\\begin{{align*}}\n1 &= 1 \\\\\n% {triple_bt}\n\\badcmd &= 2\n\\end{{align*}}"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_backticks")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn("LaTeX command error (line 4):", result)
        self.assertIn("```text\n", result)
        self.assertTrue(result.endswith("\n```"))
        # Check that the code block has not prematurely closed
        snippet_body = result[result.index("```text\n") + len("```text\n") : -len("\n```")]
        self.assertNotIn(triple_bt, snippet_body)
        self.assertIn("> 4 | \\badcmd &= 2", snippet_body)
        self.assertIn("  5 | \\end{align*}", snippet_body)

    def test_unicode_math_symbols_from_user_logs_render(self):
        cases = (
            r"x = \frac{-b±\sqrt{b²-4ac}}{2a}",
            r"\frac{100π² + 9.0402}{1.4626}",
            "e = mc²",
            "f_lim(BMS)+ε_0(505)",
            "√{b²-4ac} + ∛8 + aₙ₊₁ + x⁻¹ + e^π ≤ ∞",
            r"\text{café naïve, angle 90°, π ≈ 3.14}",
        )

        for expr in cases:
            with self.subTest(expr=expr):
                with tempfile.TemporaryDirectory() as temp_dir:
                    output_base = str(Path(temp_dir) / "unicode_success")
                    result = latex_module.text_to_latex(expr, output_base)

                self.assertIs(result, True)

    def test_unmapped_unicode_character_gets_friendly_error(self):
        self.assertFriendlyFailure(
            "☃ + 1",
            (
                "LaTeX syntax error (line 1):",
                "`☃` (U+2603) isn't supported by this renderer",
            ),
        )

    def test_unicode_math_failure_snippet_shows_original_text(self):
        expr = "a = π\n\\badcmd"
        with tempfile.TemporaryDirectory() as temp_dir:
            output_base = str(Path(temp_dir) / "failure_unicode_snippet")
            result = latex_module.text_to_latex(expr, output_base)

        self.assertIsInstance(result, str)
        self.assertIn("LaTeX command error (line 2):", result)
        self.assertIn("  1 | a = π", result)
        self.assertIn("> 2 | \\badcmd", result)
        self.assertNotIn(r"\ensuremath", result)


if __name__ == "__main__":
    unittest.main()
