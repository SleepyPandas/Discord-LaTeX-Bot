import logging
import re
from dataclasses import dataclass, field
from io import BytesIO

from command_suggestions import suggest_command
from modified_packages import InlineDviPngRenderer, Latex2PNG
from PIL import Image, ImageChops
from unicode_math import replace_unicode_math

_logger = logging.getLogger(__name__)
_UNKNOWN_COMPILE_ERROR = (
    "LaTeX syntax error: this code is incomplete or unsupported in this renderer."
)

MAX_LATEX_INPUT_CHARS = 4000
MAX_RENDER_DPI = 300
_TEXT_MAX_WIDTH = "12cm"
# Padding around trimmed ink, in inches. Scales with DPI so margins look the same.
_PNG_PAD_INCHES = 0.05

_COMPILER_LOG_PREFIX = "Compilation failed with error logs:"
_STRUCTURED_STANDALONE_ENV_RE = re.compile(
    r"\\begin\{(?:tikzpicture|tikzcd|circuitikz|pgfpicture|axis)\}"
)
_CIRCUITIKZ_ENV_RE = re.compile(r"\\begin\{circuitikz\}")
_TOP_LEVEL_DISPLAY_MATH_ENV_RE = re.compile(
    r"\\begin\{(?:align\*?|gather\*?|multline\*?|flalign\*?|alignat\*?|equation\*?|displaymath|eqnarray\*?)\b"
)
_PREAMBLE_LINE_RE = re.compile(
    r"(?m)^\s*\\(?:usepackage|usetikzlibrary|RequirePackage|pgfplotsset|tikzset)\b"
)
_RAW_TIKZ_BODY_CMD_RE = re.compile(
    r"\\(?:draw|node|path|coordinate|filldraw|shade|fill|clip|scope|foreach)\b"
)
_TRUNCATED_COMPLEX_DOC_ERROR_RE = re.compile(
    r"file\s+ended\s+while\s+scanning\s+use\s+of\s+\\end\b",
    re.IGNORECASE,
)
_UNICODE_CHARACTER_NOT_SET_UP_RE = re.compile(
    r"Unicode character .*?\(U\+([0-9A-Fa-f]{4,6})\)\s*not set up",
    re.IGNORECASE,
)
_COMMAND_TOKEN_RE = re.compile(r"\\+[A-Za-z@]+")
_PGF_UNKNOWN_OPERATOR_RE = re.compile(r"PGF Math Error:\s*Unknown operator\b.*?\(in '([^']*)'\)")
# A number or ")" directly followed by a letter or "(", as in "2x" or "sin(x)cos(x)".
# Digits inside names like "log10" and scientific notation like "1e5" are left alone.
_IMPLICIT_MULTIPLICATION_RE = re.compile(
    r"(?:(?<![A-Za-z_\d.])(?:\d+(?:\.\d+)?|\.\d+)(?![eE][-+]?\d)|\))(?=[A-Za-z(])"
)
_ENVIRONMENT_TOKEN_RE = re.compile(r"\\(begin|end)\{([^}]+)\}")
_PACKAGE_IMPORT_RE = re.compile(
    r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]+)\}",
    re.IGNORECASE,
)
_COMMENT_RE = re.compile(r"(?<!\\)%.*$")
_SHELL_ESCAPE_PATTERNS = (
    (
        re.compile(
            r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\bminted\b[^}]*\}",
            re.IGNORECASE,
        ),
        "package `minted` requires shell escape, which this renderer disables.",
    ),
    (
        re.compile(
            r"\\(?:begin\{minted\}|mintinline\b|inputminted\b)",
            re.IGNORECASE,
        ),
        "the `minted` feature requires shell escape, which this renderer disables.",
    ),
    (
        re.compile(
            r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\bpythontex\b[^}]*\}",
            re.IGNORECASE,
        ),
        "package `pythontex` requires external code execution, which this renderer disables.",
    ),
    (
        re.compile(
            r"\\(?:begin\{pythontex\}|py\b|pyc\b|pyfile\b)",
            re.IGNORECASE,
        ),
        "the `pythontex` feature requires external code execution, which this renderer disables.",
    ),
)
_ENVIRONMENT_PACKAGES = {
    "tikzcd": "tikz-cd",
    "circuitikz": "circuitikz",
    "axis": "pgfplots",
    "semilogxaxis": "pgfplots",
    "semilogyaxis": "pgfplots",
    "loglogaxis": "pgfplots",
}
_COMMAND_PACKAGES = {
    r"\mathscr": "mathrsfs",
    r"\cancel": "cancel",
    r"\bcancel": "cancel",
    r"\xcancel": "cancel",
    r"\cancelto": "cancel",
    r"\bm": "bm",
    r"\coloneqq": "mathtools",
    r"\eqqcolon": "mathtools",
}
_PACKAGE_SETUP_LINES = {
    "pgfplots": (r"\pgfplotsset{compat=1.18}",),
}
_COMMAND_REFERENCE_RE = re.compile(r"\\(?:([A-Za-z@]+)|.)")
_COMMAND_CLOSE_HINTS = {
    r"\frac": r"Missing `}` to finish `\frac{...}{...}`.",
    r"\sqrt": r"Missing `}` to finish `\sqrt{...}`.",
    r"\text": r"Missing `}` to finish `\text{...}`.",
}
_IGNORE_WRAPPER_COMMANDS = {
    r"\displaystyle",
    r"\color",
    r"\begin",
    r"\end",
}
_FRIENDLY_ERROR_PREFIXES = (
    "input too long:",
    "dpi too large:",
    "latex dependency error:",
    "latex syntax error:",
    "latex command error:",
    "latex environment error:",
    "unsupported latex feature:",
)


@dataclass(frozen=True)
class PreflightIssue:
    category: str
    message: str
    line_no: int | None = None


@dataclass(frozen=True)
class RenderRequest:
    source_expr: str
    latex_code: str
    transparent: bool
    render_dpi: int
    input_kind: str
    generated_to_user_line: dict[int, int] = field(default_factory=dict)
    preflight_issue: PreflightIssue | None = None

_DVIPNG_FAST_PATH_BLOCKLIST = (
    r"\\documentclass\b",
    r"\\begin\{document\}",
    r"\\end\{document\}",
    r"\\usepackage\b",
    r"\\(?:re)?newcommand\b",
    r"\\providecommand\b",
    r"\\DeclareMathOperator\b",
    r"\\def\b",
    r"\\let\b",
    r"\\includegraphics\b",
    r"\\graphicspath\b",
    r"\\input\b",
    r"\\include\b",
    r"\\import\b",
    r"\\subimport\b",
    r"\\tikz\b",
    r"\\pgf(?:plots|keys)?\b",
    r"\\usetikzlibrary\b",
    r"\\begin\{(?:tikzpicture|tikzcd|circuitikz|pgfpicture|axis|figure|table|tabular\*?|tabularx|verbatim|lstlisting|minted|minipage|itemize|enumerate|description)\}",
    r"\\end\{(?:tikzpicture|tikzcd|circuitikz|pgfpicture|axis|figure|table|tabular\*?|tabularx|verbatim|lstlisting|minted|minipage|itemize|enumerate|description)\}",
)


# Should Fork or was it pork :)


def _matched_dvipng_block_pattern(expr: str) -> str | None:
    stripped = expr.strip()
    for pattern in _DVIPNG_FAST_PATH_BLOCKLIST:
        if re.search(pattern, stripped):
            return pattern
    return None


def _format_source_snippet(
    expr: str | None,
    line_no: int | None,
    context_lines: int = 1,
    max_line_length: int = 100,
    max_total_length: int = 350,
    require_multiline: bool = True,
    as_code_block: bool = False,
) -> str | None:
    """Format source code context snippet around the error line.

    Provides a multi-line visual snippet (default: 1 line before, target line,
    1 line after) with line numbers and a pointer ('>') marking the error line.
    Preserves empty lines in context, right-aligns line numbers to matching column widths,
    and trims context lines to stay within limits.

    Args:
        expr: The user's input LaTeX source code.
        line_no: 1-indexed target line number where the error occurred.
        context_lines: Number of context lines to display before and after (default: 1).
        max_line_length: Maximum character length for any single line before truncation.
        max_total_length: Maximum total character length for the entire formatted snippet.
        require_multiline: If True, returns None for single-line expressions to maintain
            compact formatting for simple inputs.
        as_code_block: If True, returns the snippet wrapped inside a Discord text code block
            (```text\\n...\\n```).

    Returns:
        Formatted multi-line snippet string, or None if invalid or single-line.
    """
    if not expr or line_no is None or isinstance(line_no, bool) or not isinstance(line_no, int):
        return None

    # Split lines supporting \n, \r\n, and \r line endings
    lines = expr.splitlines()
    total_lines = len(lines)
    if not lines or line_no < 1 or line_no > total_lines:
        return None

    # Single-line expressions return None when require_multiline=True
    # (even if input has a trailing newline or carriage return)
    if require_multiline and total_lines <= 1:
        return None

    # Calculate 1-indexed line range around the error target
    if not isinstance(context_lines, int) or isinstance(context_lines, bool):
        context_lines = 1
    else:
        context_lines = max(0, context_lines)

    start_line = max(1, line_no - context_lines)
    end_line = min(total_lines, line_no + context_lines)
    max_num_width = len(str(end_line))

    # Format each line within the context window
    formatted_lines: list[str] = []
    for curr_line in range(start_line, end_line + 1):
        raw_content = lines[curr_line - 1].strip()
        if len(raw_content) > max_line_length:
            if max_line_length <= 0:
                raw_content = ""
            elif max_line_length <= 3:
                raw_content = raw_content[:max_line_length]
            else:
                raw_content = raw_content[: max_line_length - 3] + "..."

        # Error line is marked with '>', while context lines are marked with ' '
        # Outer blockquote markers ('> ') are omitted so snippets render cleanly in monospace code blocks
        marker = ">" if curr_line == line_no else " "
        num_str = f"{curr_line:>{max_num_width}}"

        # Preserve empty lines without trailing whitespace after the pipe separator
        if raw_content:
            formatted_lines.append(f"{marker} {num_str} | {raw_content}")
        else:
            formatted_lines.append(f"{marker} {num_str} |")

    # If code block wrapping is requested, reserve space for ```text\n and \n``` (13 chars)
    target_max_total = max_total_length - 13 if as_code_block else max_total_length

    # If the combined snippet exceeds target_max_total, drop context lines furthest
    # from the target line first, ensuring the error line is never dropped.
    current_start = start_line
    current_end = end_line
    while len("\n".join(formatted_lines)) > target_max_total and len(formatted_lines) > 1:
        dist_start = abs(current_start - line_no)
        dist_end = abs(current_end - line_no)
        if dist_end >= dist_start:
            formatted_lines.pop()
            current_end -= 1
        else:
            formatted_lines.pop(0)
            current_start += 1

    # If even just the target line alone exceeds target_max_total, truncate it
    snippet_str = "\n".join(formatted_lines)
    if len(snippet_str) > target_max_total:
        if target_max_total <= 0:
            snippet_str = ""
        elif target_max_total <= 3:
            snippet_str = snippet_str[:target_max_total]
        else:
            snippet_str = snippet_str[: target_max_total - 3].rstrip("\r\n") + "..."

    if as_code_block:
        if max_total_length < 13:
            return snippet_str[:max(0, max_total_length)]
        snippet_sanitized = re.sub(r"`{3,}", lambda m: "\u200b".join(m.group(0)), snippet_str)
        return f"```text\n{snippet_sanitized}\n```"

    return snippet_str


def _format_user_error(
    prefix: str,
    message: str,
    line_no: int | None = None,
    snippet: str | None = None,
    max_length: int = 500,
) -> str:
    """Format a user-facing error message with optional line number and source snippet.

    Formats the source snippet inside a Discord code block (```text ... ```) to prevent
    Markdown escaping of LaTeX characters (such as '\\') and ensure monospace font alignment
    in Discord embeds.

    Args:
        prefix: Category header (e.g. 'LaTeX syntax error', 'LaTeX command error').
        message: Human-readable explanation of the compilation failure.
        line_no: 1-indexed source line number, if known.
        snippet: Pre-formatted source code snippet with line numbers and pointers.
        max_length: Maximum allowed message length before truncation (default: 500).

    Returns:
        Discord-ready formatted error string capped at max_length.
    """
    if max_length <= 0:
        return ""

    if line_no is None or isinstance(line_no, bool) or not isinstance(line_no, int) or line_no < 1:
        header = f"{prefix}: {message}"
    else:
        header = f"{prefix} (line {line_no}): {message}"

    if not snippet:
        if len(header) <= max_length:
            return header
        if max_length <= 3:
            return header[:max_length]
        return header[: max_length - 3] + "..."

    # Normalize snippet content by stripping surrounding newlines and any existing code block fences
    snippet_content = snippet.strip("\r\n")
    if snippet_content.strip().startswith("```") and snippet_content.strip().endswith("```"):
        fenced_lines = snippet_content.strip().splitlines()
        if len(fenced_lines) >= 2 and fenced_lines[0].startswith("```") and fenced_lines[-1].startswith("```"):
            snippet_content = "\n".join(fenced_lines[1:-1]).strip("\r\n")

    if not snippet_content:
        if len(header) <= max_length:
            return header
        if max_length <= 3:
            return header[:max_length]
        return header[: max_length - 3] + "..."

    # Sanitize triple-or-more backticks so they cannot prematurely close the Discord code block fence
    snippet_content = re.sub(r"`{3,}", lambda m: "\u200b".join(m.group(0)), snippet_content)

    open_fence = "\n```text\n"
    close_fence = "\n```"
    fence_overhead = len(open_fence) + len(close_fence)

    full_output = f"{header}{open_fence}{snippet_content}{close_fence}"
    if len(full_output) <= max_length:
        return full_output

    if max_length <= 3:
        return header[:max_length]

    # Check if there is enough space for header, code fence, and at least some snippet content
    available_snippet_len = max_length - len(header) - fence_overhead
    if available_snippet_len >= 3:
        raw_cut = snippet_content[: available_snippet_len - 3].rstrip("\r\n")
        truncated_snippet = raw_cut + "..."
        return f"{header}{open_fence}{truncated_snippet}{close_fence}"

    # If code block fence cannot fit cleanly with snippet, omit snippet and truncate header
    if len(header) <= max_length:
        return header
    return header[: max_length - 3] + "..."


def _format_preflight_issue(issue: PreflightIssue) -> str:
    return _format_user_error(issue.category, issue.message, issue.line_no)


def _strip_comments_preserving_lines(expr: str) -> str:
    return "\n".join(_COMMENT_RE.sub("", line) for line in expr.splitlines())


def _line_number_at_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, max(offset, 0)) + 1


def _split_leading_preamble_lines_with_index(content: str) -> tuple[list[str], str, int]:
    lines = content.splitlines()
    preamble: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(
            r"^\s*\\(?:usepackage|usetikzlibrary|RequirePackage|pgfplotsset|tikzset)\b",
            line,
        ):
            preamble.append(line)
            i += 1
        elif not line.strip():
            i += 1
        else:
            break
    body = "\n".join(lines[i:]).strip()
    return preamble, body, i + 1


def _identity_line_map(text: str) -> dict[int, int]:
    lines = text.splitlines() or [text]
    return {index: index for index in range(1, len(lines) + 1)}


def _offset_line_map(text: str, generated_start_line: int, user_start_line: int = 1) -> dict[int, int]:
    lines = text.splitlines() or [text]
    return {
        generated_start_line + index: user_start_line + index
        for index in range(len(lines))
    }


def _offset_mapping(mapping: dict[int, int], line_offset: int) -> dict[int, int]:
    return {line_no + line_offset: user_line for line_no, user_line in mapping.items()}


def _normalize_command_name(command: str | None) -> str | None:
    if not command:
        return None
    stripped = command.lstrip("\\")
    if not stripped:
        return None
    normalized = "\\" + stripped
    if normalized.startswith(r"\text@"):
        return r"\text"
    if normalized.endswith("@"):
        normalized = normalized[:-1]
    return normalized


def _format_missing_closing_brace_message(command: str | None) -> str:
    default_msg = "Missing `}` to close this group or command argument."
    normalized = _normalize_command_name(command)
    if normalized:
        return _COMMAND_CLOSE_HINTS.get(normalized, default_msg)
    return default_msg


def _extract_source_line(expr: str, line_no: int | None) -> str:
    if line_no is None:
        return expr
    lines = expr.splitlines()
    if 1 <= line_no <= len(lines):
        return lines[line_no - 1]
    return expr


def _extract_user_command(expr: str, line_no: int | None) -> str | None:
    source_line = _extract_source_line(expr, line_no)
    commands = [_normalize_command_name(match.group(0)) for match in _COMMAND_TOKEN_RE.finditer(source_line)]
    for command in commands:
        if command and command not in _IGNORE_WRAPPER_COMMANDS:
            return command
    return None


def _parse_imported_packages(expr: str) -> set[str]:
    packages: set[str] = set()
    for match in _PACKAGE_IMPORT_RE.finditer(expr):
        for package_name in match.group(1).split(","):
            normalized = package_name.strip().lower()
            if normalized:
                packages.add(normalized)
    return packages


def _user_defines_command(expr: str, command: str) -> bool:
    name = re.escape(command)
    return bool(
        re.search(
            rf"\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand|DeclareMathOperator)\*?"
            rf"\s*\{{?\s*{name}(?![A-Za-z@])",
            expr,
        )
        or re.search(rf"\\(?:[gex]?def|let)\s*{name}(?![A-Za-z@])", expr)
    )


def _required_package_lines(expr: str) -> list[str]:
    """Return preamble lines for known packages the input uses but does not import."""
    code = _strip_comments_preserving_lines(expr)
    required_packages: list[str] = []
    for match in _ENVIRONMENT_TOKEN_RE.finditer(code):
        if match.group(1) != "begin":
            continue
        package = _ENVIRONMENT_PACKAGES.get(match.group(2).strip())
        if package:
            required_packages.append(package)
    for match in _COMMAND_REFERENCE_RE.finditer(code):
        if not match.group(1):
            continue
        command = "\\" + match.group(1)
        package = _COMMAND_PACKAGES.get(command)
        if package and not _user_defines_command(code, command):
            required_packages.append(package)

    imported_packages = _parse_imported_packages(code)
    lines: list[str] = []
    for package in dict.fromkeys(required_packages):
        if package in imported_packages:
            continue
        lines.append(rf"\usepackage{{{package}}}")
        lines.extend(_PACKAGE_SETUP_LINES.get(package, ()))
    return lines


def _detect_unsupported_feature(expr: str) -> PreflightIssue | None:
    for pattern, message in _SHELL_ESCAPE_PATTERNS:
        match = pattern.search(expr)
        if match:
            return PreflightIssue(
                category="Unsupported LaTeX feature",
                message=message,
                line_no=_line_number_at_offset(expr, match.start()),
            )
    return None


def _detect_environment_balance_issue(expr: str) -> PreflightIssue | None:
    stack: list[tuple[str, int]] = []
    for match in _ENVIRONMENT_TOKEN_RE.finditer(expr):
        token_type = match.group(1)
        env_name = match.group(2).strip()
        line_no = _line_number_at_offset(expr, match.start())
        if token_type == "begin":
            stack.append((env_name, line_no))
            continue
        if not stack:
            return PreflightIssue(
                category="LaTeX syntax error",
                message=f"Unexpected `\\end{{{env_name}}}` without a matching `\\begin{{{env_name}}}`.",
                line_no=line_no,
            )
        open_env, open_line = stack[-1]
        if open_env != env_name:
            return PreflightIssue(
                category="LaTeX syntax error",
                message=f"Expected `\\end{{{open_env}}}`, but found `\\end{{{env_name}}}`.",
                line_no=line_no,
            )
        stack.pop()

    if stack:
        env_name, line_no = stack[-1]
        return PreflightIssue(
            category="LaTeX syntax error",
            message=f"Missing `\\end{{{env_name}}}` to close the environment.",
            line_no=line_no,
        )
    return None


def _detect_math_delimiter_issue(expr: str) -> PreflightIssue | None:
    single_dollar_open_line: int | None = None
    double_dollar_open_line: int | None = None
    bracket_stack: list[tuple[str, int]] = []
    i = 0
    line_no = 1
    while i < len(expr):
        if expr[i] == "\n":
            line_no += 1
            i += 1
            continue
        if expr.startswith(r"\\", i):
            i += 2
            continue
        if expr.startswith(r"\[", i):
            bracket_stack.append((r"\[", line_no))
            i += 2
            continue
        if expr.startswith(r"\]", i):
            if not bracket_stack or bracket_stack[-1][0] != r"\[":
                return PreflightIssue(
                    category="LaTeX syntax error",
                    message=r"Unexpected `\]` without a matching `\[`.",
                    line_no=line_no,
                )
            bracket_stack.pop()
            i += 2
            continue
        if expr.startswith(r"\(", i):
            bracket_stack.append((r"\(", line_no))
            i += 2
            continue
        if expr.startswith(r"\)", i):
            if not bracket_stack or bracket_stack[-1][0] != r"\(":
                return PreflightIssue(
                    category="LaTeX syntax error",
                    message=r"Unexpected `\)` without a matching `\(`.",
                    line_no=line_no,
                )
            bracket_stack.pop()
            i += 2
            continue
        if expr[i] == "$" and (i == 0 or expr[i - 1] != "\\"):
            if i + 1 < len(expr) and expr[i + 1] == "$" and (i == 0 or expr[i - 1] != "\\"):
                if double_dollar_open_line is None:
                    double_dollar_open_line = line_no
                else:
                    double_dollar_open_line = None
                i += 2
                continue
            if single_dollar_open_line is None:
                single_dollar_open_line = line_no
            else:
                single_dollar_open_line = None
        i += 1

    if bracket_stack:
        opener, opener_line = bracket_stack[-1]
        closer = r"\]" if opener == r"\[" else r"\)"
        return PreflightIssue(
            category="LaTeX syntax error",
            message=f"Missing `{closer}` to close the math block.",
            line_no=opener_line,
        )
    if double_dollar_open_line is not None:
        return PreflightIssue(
            category="LaTeX syntax error",
            message="Missing closing `$$` to finish the math block.",
            line_no=double_dollar_open_line,
        )
    if single_dollar_open_line is not None:
        return PreflightIssue(
            category="LaTeX syntax error",
            message="Missing closing `$` to finish the math expression.",
            line_no=single_dollar_open_line,
        )
    return None


def _detect_left_right_issue(expr: str) -> PreflightIssue | None:
    stack: list[int] = []
    for match in re.finditer(r"\\(?:left|right)\b", expr):
        token = match.group(0)
        line_no = _line_number_at_offset(expr, match.start())
        if token == r"\left":
            stack.append(line_no)
            continue
        if not stack:
            return PreflightIssue(
                category="LaTeX syntax error",
                message=r"Unexpected `\right` without a matching `\left`.",
                line_no=line_no,
            )
        stack.pop()
    if stack:
        return PreflightIssue(
            category="LaTeX syntax error",
            message=r"Missing `\right` to match `\left`.",
            line_no=stack[-1],
        )
    return None


def _detect_brace_issue(expr: str) -> PreflightIssue | None:
    stack: list[tuple[int, int]] = []
    i = 0
    line_no = 1
    while i < len(expr):
        char = expr[i]
        if char == "\n":
            line_no += 1
            i += 1
            continue
        if char == "\\":
            i += 2
            continue
        if char == "{":
            stack.append((line_no, i))
        elif char == "}":
            if not stack:
                return PreflightIssue(
                    category="LaTeX syntax error",
                    message="Unexpected `}` without a matching `{`.",
                    line_no=line_no,
                )
            stack.pop()
        i += 1

    if not stack:
        return None

    open_line, open_offset = stack[-1]
    command = None
    for match in _COMMAND_TOKEN_RE.finditer(expr[:open_offset]):
        command = match.group(0)
    return PreflightIssue(
        category="LaTeX syntax error",
        message=_format_missing_closing_brace_message(command),
        line_no=open_line,
    )


def _run_preflight_checks(expr: str) -> PreflightIssue | None:
    checked_expr = _strip_comments_preserving_lines(expr)
    for detector in (
        _detect_unsupported_feature,
        _detect_environment_balance_issue,
        _detect_math_delimiter_issue,
        _detect_left_right_issue,
        _detect_brace_issue,
    ):
        issue = detector(checked_expr)
        if issue:
            return issue
    return None


def text_to_latex(expr: str, output_file: str, dpi=300) -> bool | str:
    """
    Converts LaTeX input to a PNG file.
    Returns True on success, or a user-facing error string on failure.

    Precondition: The text must be properly formatted in LaTeX.

    Attributes:
     expr: str
     output_file: str
     dpi=(300 , optional) int | sets resolution
    """

    # Interaction input is LaTeX source, not a message command. Keep it intact
    # so command-like text is validated and rendered consistently.
    if len(expr) > MAX_LATEX_INPUT_CHARS:
        return (
            f"Input too long: {len(expr)} characters. "
            f"Max is {MAX_LATEX_INPUT_CHARS} characters."
        )
    if dpi > MAX_RENDER_DPI:
        return f"DPI too large: {dpi}. Max is {MAX_RENDER_DPI}."
    expr = remove_hazardous_latex(expr)
    render_request = _prepare_render_request(expr, dpi)

    if render_request.preflight_issue:
        user_error = _format_preflight_issue(render_request.preflight_issue)
        _logger.warning(
            "Latex2PNG rejected invalid input output_file=%s dpi=%s expr_len=%s latex_error=%s",
            output_file,
            dpi,
            len(expr),
            user_error,
        )
        return user_error

    try:
        png_data = _render_png_request(
            expr=render_request.source_expr,
            latex_code=render_request.latex_code,
            transparent=render_request.transparent,
            render_dpi=render_request.render_dpi,
            output_file=output_file,
        )
    except Exception as exc:
        normalized_error = _normalize_error_log(exc)
        truncated_input_error = _detect_truncated_complex_input_error(
            render_request.source_expr,
            normalized_error,
        )
        if truncated_input_error:
            _logger.warning(
                "Latex2PNG rejected truncated structured input output_file=%s dpi=%s expr_len=%s",
                output_file,
                dpi,
                len(expr),
            )
            _logger.debug(
                "Latex2PNG raw compiler output output_file=%s\n%s",
                output_file,
                normalized_error,
            )
            return truncated_input_error

        user_error = find_latex_error(
            normalized_error,
            render_request=render_request,
        )

        if user_error:
            _logger.warning(
                "Latex2PNG compile failed output_file=%s dpi=%s expr_len=%s latex_error=%s",
                output_file,
                dpi,
                len(expr),
                user_error,
            )
        else:
            _logger.warning(
                "Latex2PNG compile failed output_file=%s dpi=%s expr_len=%s err=%s",
                output_file,
                dpi,
                len(expr),
                exc,
            )

        _logger.debug(
            "Latex2PNG raw compiler output output_file=%s\n%s",
            output_file,
            normalized_error,
        )
        return user_error or _UNKNOWN_COMPILE_ERROR

    png_bytes = _coerce_png_bytes(png_data, output_file)
    if not _content_suggests_tikz(render_request.source_expr):
        png_bytes = _trim_and_pad_png(
            png_bytes,
            dpi=render_request.render_dpi,
            transparent=render_request.transparent,
        )

    with open(output_file + '.png', 'wb') as f:
        f.write(png_bytes)

    _logger.debug("PNG generated output_file=%s.png", output_file)
    return True


def _trim_and_pad_png(png_bytes: bytes, dpi: int, transparent: bool) -> bytes:
    """Crop to real ink, then add a DPI-scaled uniform margin.

    Prevents left/right glyph clipping from tight TeX boxes while keeping a
    consistent visual border at every render size.
    """
    if not png_bytes:
        return png_bytes

    try:
        image = Image.open(BytesIO(png_bytes))
        image.load()
    except Exception:
        _logger.warning("Failed to open PNG for trim/pad; returning original bytes")
        return png_bytes

    pad_px = max(1, int(round(dpi * _PNG_PAD_INCHES)))

    if transparent:
        rgba = image.convert("RGBA")
        bbox = rgba.getchannel("A").getbbox()
        if bbox is None:
            return png_bytes
        cropped = rgba.crop(bbox)
        padded = Image.new(
            "RGBA",
            (cropped.width + 2 * pad_px, cropped.height + 2 * pad_px),
            (0, 0, 0, 0),
        )
        padded.paste(cropped, (pad_px, pad_px))
    else:
        rgb = image.convert("RGB")
        # Treat near-white as background so anti-aliased fringe still trims cleanly.
        bg_threshold = 250
        r, g, b = rgb.split()
        ink_mask = ImageChops.lighter(
            ImageChops.lighter(
                r.point(lambda p: 255 if p < bg_threshold else 0),
                g.point(lambda p: 255 if p < bg_threshold else 0),
            ),
            b.point(lambda p: 255 if p < bg_threshold else 0),
        )
        bbox = ink_mask.getbbox()
        if bbox is None:
            return png_bytes
        cropped = rgb.crop(bbox)
        padded = Image.new(
            "RGB",
            (cropped.width + 2 * pad_px, cropped.height + 2 * pad_px),
            (255, 255, 255),
        )
        padded.paste(cropped, (pad_px, pad_px))

    buffer = BytesIO()
    padded.save(buffer, format="PNG")
    return buffer.getvalue()


def _is_full_document(expr: str) -> bool:
    return r"\documentclass" in expr or r"\begin{document}" in expr


def _looks_like_raw_tikz_body(expr: str) -> bool:
    """True when expr looks like TikZ drawing commands without a wrapping tikzpicture env."""
    if not expr or expr.strip() == "":
        return False
    if _STRUCTURED_STANDALONE_ENV_RE.search(expr):
        return False
    return bool(_RAW_TIKZ_BODY_CMD_RE.search(expr))


def _split_leading_preamble_lines(content: str) -> tuple[list[str], str]:
    """Split leading usepackage / tikz preamble lines from the rest of the body."""
    preamble, body, _body_start_line = _split_leading_preamble_lines_with_index(content)
    return preamble, body


def _content_suggests_tikz(latex_code: str) -> bool:
    if _STRUCTURED_STANDALONE_ENV_RE.search(latex_code):
        return True
    return _looks_like_raw_tikz_body(latex_code)


def _documentclass_options_for_content(latex_code: str) -> str:
    # `standalone`'s `tikz` option enables `multi=tikzpicture`, leaving
    # `circuitikz` environments uncropped on a full page; `circuitikz` loads
    # `tikz` itself, so plain `[border=6pt]` crops tightly.
    if _CIRCUITIKZ_ENV_RE.search(_strip_comments_preserving_lines(latex_code)):
        return "[border=6pt]"
    return "[tikz,border=6pt]" if _content_suggests_tikz(latex_code) else "[varwidth,border=4pt]"


def _needs_standalone_document_shell(expr: str) -> bool:
    """
    True when input is not already a full document but needs a standalone file shell
    (TikZ / pgfplots fragments, raw TikZ commands, or leading preamble-only imports).
    """
    stripped = expr.strip()
    if not stripped:
        return False
    if _is_full_document(stripped):
        return False
    if _STRUCTURED_STANDALONE_ENV_RE.search(stripped):
        return True
    if _PREAMBLE_LINE_RE.search(stripped):
        return True
    if _looks_like_raw_tikz_body(stripped):
        return True
    return False


def _is_dvipng_fast_path_eligible(expr: str) -> bool:
    stripped = expr.strip()
    if not stripped or _is_full_document(stripped):
        return False

    return _matched_dvipng_block_pattern(stripped) is None


def _structured_document_kind(expr: str) -> str:
    stripped = expr.strip()
    return "TikZ document" if _content_suggests_tikz(stripped) else "LaTeX document"


def _detect_truncated_complex_input_error(expr: str, log_text: str) -> str:
    stripped = expr.strip()
    if len(stripped) != MAX_LATEX_INPUT_CHARS:
        return ""
    if not (_is_full_document(stripped) or _needs_standalone_document_shell(stripped)):
        return ""
    if not _TRUNCATED_COMPLEX_DOC_ERROR_RE.search(log_text):
        return ""

    return (
        f"Input too long: {_structured_document_kind(stripped)} exceeded the "
        f"{MAX_LATEX_INPUT_CHARS} character limit and was truncated."
    )


def _render_png_request(
        expr: str,
        latex_code: str,
        transparent: bool,
        render_dpi: int,
        output_file: str,
):
    if transparent and _is_dvipng_fast_path_eligible(expr):
        try:
            return InlineDviPngRenderer().compile(
                latex_code,
                transparent=transparent,
                dpi=render_dpi,
            )
        except Exception as exc:
            _logger.info(
                "InlineDviPngRenderer failed output_file=%s dpi=%s expr_len=%s; retrying pdflatex",
                output_file,
                render_dpi,
                len(expr),
            )
            _logger.debug(
                "InlineDviPngRenderer raw compiler output output_file=%s\n%s",
                output_file,
                _normalize_error_log(exc),
            )

    return Latex2PNG().compile(
        latex_code,
        transparent=transparent,
        compiler='pdflatex',
        dpi=render_dpi,
    )


def _prepare_render_request(expr: str, dpi: int) -> RenderRequest:
    stripped = expr.strip()
    preflight_issue = _run_preflight_checks(stripped)
    if (
        preflight_issue
        and len(stripped) == MAX_LATEX_INPUT_CHARS
        and (_is_full_document(stripped) or _needs_standalone_document_shell(stripped))
    ):
        preflight_issue = None
    # Full documents own their preamble, so their Unicode handling is left to the user.
    render_expr = expr if r"\documentclass" in stripped else replace_unicode_math(expr)
    if _is_full_document(stripped) or _needs_standalone_document_shell(stripped):
        latex_code, line_map = _normalize_full_document_with_line_map(render_expr)
        return RenderRequest(
            source_expr=stripped,
            latex_code=latex_code,
            transparent=False,
            render_dpi=dpi,
            input_kind="structured",
            generated_to_user_line=line_map,
            preflight_issue=preflight_issue,
        )
    inline_expr = remove_superfluous(render_expr)
    latex_code, line_map = _build_inline_document_with_line_map(
        inline_expr,
        is_text=_is_text_with_inline_math(render_expr.strip()),
    )
    return RenderRequest(
        source_expr=stripped,
        latex_code=latex_code,
        transparent=True,
        render_dpi=dpi,
        input_kind="inline",
        generated_to_user_line=line_map,
        preflight_issue=preflight_issue,
    )


def _maybe_wrap_raw_tikz_body(body: str) -> str:
    body = body.strip()
    if not body:
        return body
    if _STRUCTURED_STANDALONE_ENV_RE.search(body):
        return body
    if _looks_like_raw_tikz_body(body):
        return "\\begin{tikzpicture}\n" + body + "\n\\end{tikzpicture}"
    return body


def _normalize_first_documentclass_if_needed(latex_code: str) -> str:
    match = re.search(r"\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}", latex_code)
    if not match:
        return latex_code
    if match.group(1).strip().lower() == "standalone":
        return latex_code
    opts = _documentclass_options_for_content(latex_code)
    return re.sub(
        r"\\documentclass(?:\[[^\]]*\])?\{[^}]+\}",
        rf"\\documentclass{opts}{{standalone}}",
        latex_code,
        count=1,
    )


def _maybe_wrap_raw_tikz_body_with_line_map(
    body: str,
    body_start_line: int,
) -> tuple[str, dict[int, int]]:
    body = body.strip()
    if not body:
        return body, {}
    body_map = _offset_line_map(body, 1, body_start_line)
    if _STRUCTURED_STANDALONE_ENV_RE.search(body):
        return body, body_map
    if _looks_like_raw_tikz_body(body):
        wrapped_body = "\\begin{tikzpicture}\n" + body + "\n\\end{tikzpicture}"
        return wrapped_body, _offset_mapping(body_map, 1)
    return body, body_map


def _find_begin_document(text: str) -> tuple[int, int] | None:
    """Return (offset, line number) of the first uncommented `\\begin{document}`."""
    line_start = 0
    for line_no, line in enumerate(text.splitlines(keepends=True), start=1):
        column = _COMMENT_RE.sub("", line).find(r"\begin{document}")
        if column != -1:
            return line_start + column, line_no
        line_start += len(line)
    return None


def _insert_lines_before_document_body(text: str, lines: list[str]) -> tuple[str, dict[int, int]]:
    location = _find_begin_document(text)
    if not lines or location is None:
        return text, _identity_line_map(text)

    offset, begin_line_no = location
    head, tail = text[:offset], text[offset:]
    head_line_count = begin_line_no - 1
    if head and not head.endswith("\n"):
        head += "\n"
        head_line_count += 1

    generated = head + "\n".join(lines) + "\n" + tail
    line_map = {line_no: line_no for line_no in range(1, head_line_count + 1)}
    line_map.update(_offset_line_map(tail, head_line_count + len(lines) + 1, begin_line_no))
    return generated, line_map


def _normalize_full_document_with_line_map(expr: str) -> tuple[str, dict[int, int]]:
    latex_code = expr.strip()
    package_lines = _required_package_lines(latex_code)

    if r"\documentclass" in latex_code:
        return _insert_lines_before_document_body(
            _normalize_first_documentclass_if_needed(latex_code),
            package_lines,
        )

    if r"\begin{document}" in latex_code:
        opts = _documentclass_options_for_content(latex_code)
        document, document_map = _insert_lines_before_document_body(latex_code, package_lines)
        return (
            rf"\documentclass{opts}{{standalone}}" "\n" f"{document}",
            _offset_mapping(document_map, 1),
        )

    preamble_lines, body, body_start_line = _split_leading_preamble_lines_with_index(latex_code)
    body_wrapped, body_map = _maybe_wrap_raw_tikz_body_with_line_map(body, body_start_line)
    opts = _documentclass_options_for_content(latex_code)

    preamble_block = "".join(f"{line}\n" for line in [*preamble_lines, *package_lines])
    generated = (
        rf"\documentclass{opts}{{standalone}}" "\n"
        f"{preamble_block}"
        r"\begin{document}" "\n"
        f"{body_wrapped}\n"
        r"\end{document}"
    )
    line_map: dict[int, int] = {}
    if preamble_lines:
        line_map.update(_offset_line_map("\n".join(preamble_lines), 2, 1))
    line_map.update(_offset_mapping(body_map, len(preamble_lines) + len(package_lines) + 2))
    return generated, line_map


def _normalize_full_document(expr: str) -> str:
    return _normalize_full_document_with_line_map(expr)[0]


def _build_inline_document_with_line_map(
    expr: str,
    is_text: bool = False,
) -> tuple[str, dict[int, int]]:
    has_display_env = bool(_TOP_LEVEL_DISPLAY_MATH_ENV_RE.search(expr))
    if is_text and not has_display_env:
        opts = f"[border=4pt,varwidth={_TEXT_MAX_WIDTH}]"
        # A colour change inside the varwidth box stops it shrinking to the
        # text's natural width, so set the colour before the document starts.
        document_start = [r"\color{customtext}", r"\begin{document}"]
    else:
        opts = "[varwidth,border=4pt]" if has_display_env else "[border=4pt]"
        document_start = [r"\begin{document}", r"\color{customtext}"]
    header_lines = [
        rf"\documentclass{opts}{{standalone}}",
        r"\usepackage{amsmath}",
        r"\usepackage{amssymb}",
        r"\usepackage{amsfonts}",
        r"\usepackage{xcolor}",
        r"\definecolor{customtext}{HTML}{FFFFFF}",
        *_required_package_lines(expr),
        *document_start,
    ]
    generated = "\n".join([*header_lines, expr, r"\end{document}"])
    return generated, _offset_line_map(expr, len(header_lines) + 1)


def _build_inline_document(expr: str) -> str:
    return _build_inline_document_with_line_map(expr)[0]


def _coerce_png_bytes(png_data: list[bytes] | bytes, output_file: str) -> bytes:
    if isinstance(png_data, list):
        try:
            return b''.join(png_data)
        except TypeError:
            _logger.warning("png_data list contains non-bytes items output_file=%s", output_file)
            return b''.join([item if isinstance(item, bytes) else b'' for item in png_data])
    if isinstance(png_data, bytes):
        return png_data
    raise TypeError("png_data is neither a list nor bytes.")


_LOG_BOUNDARY_PREFIXES = (
    "! ",
    "==> Fatal error",
    "Type  H <return>",
    "See the ",
    "Transcript written on",
    "Output written on",
    "Here is how much of TeX's memory you used:",
)
_SECTION_HEADERS = ("[stdout]", "[stderr]", "[main.log]")
_FILE_LINE_ERROR_START_RE = re.compile(
    r'^(?:[A-Za-z]:[^\r\n:]*\.tex|\"[^\"]+\.tex\"|[^\r\n:]*\.tex):\s*\d+:'
)


def _unwrap_tex_log(log_text: str) -> str:
    """Unwrap hard-wrapped lines in TeX compilation logs (default 79/80 columns)."""
    log_text = log_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = log_text.split("\n")
    unwrapped_lines: list[str] = []
    i = 0
    num_lines = len(lines)

    while i < num_lines:
        current_line = lines[i]

        while len(lines[i]) in (79, 80) and (i + 1) < num_lines:
            next_line = lines[i + 1]

            if not next_line:
                break

            if any(next_line.startswith(header) for header in _SECTION_HEADERS):
                break

            if (
                any(next_line.startswith(prefix) for prefix in _LOG_BOUNDARY_PREFIXES)
                or re.match(r"^l\.\d+(?:\s+|$)", next_line)
                or re.match(r"^<(?:argument|recently read|inserted text|to be read again)>", next_line)
            ):
                break

            if _FILE_LINE_ERROR_START_RE.match(next_line):
                if not (
                    current_line.endswith(("/", "\\"))
                    or (("/" in current_line or "\\" in current_line) and " " not in current_line)
                ):
                    break

            current_line = current_line + next_line
            i += 1

        unwrapped_lines.append(current_line)
        i += 1

    return "\n".join(unwrapped_lines)


def _collect_error_message(first_line: str, remainder_text: str, pkg_name: str | None = None) -> str:
    """Collect full error message across continuation lines until a log boundary."""
    message_parts = [first_line.strip()]

    if remainder_text.startswith("\r\n"):
        remainder_text = remainder_text[2:]
    elif remainder_text.startswith(("\r", "\n")):
        remainder_text = remainder_text[1:]

    for line in remainder_text.splitlines():
        stripped = line.strip()
        if not stripped:
            break

        if (
            any(stripped.startswith(prefix) for prefix in _LOG_BOUNDARY_PREFIXES)
            or _FILE_LINE_ERROR_START_RE.match(stripped)
            or re.match(r"^l\.\d+(?:\s+|$)", stripped)
            or re.match(r"^<(?:argument|recently read|inserted text|to be read again)>", stripped)
            or re.match(r"^Your command was ignored\.", stripped)
            or any(stripped.startswith(header) for header in _SECTION_HEADERS)
            or re.match(r"^\s*\.\.\.\s*$", stripped)
        ):
            break

        if pkg_name and re.match(rf"^\({re.escape(pkg_name)}\)\s*", stripped):
            stripped = re.sub(rf"^\({re.escape(pkg_name)}\)\s*", "", stripped)
        elif re.match(r"^\(LaTeX\)\s*", stripped):
            stripped = re.sub(r"^\(LaTeX\)\s*", "", stripped)

        message_parts.append(stripped)

    return " ".join(part for part in message_parts if part)


def _normalize_error_log(error_log: str | Exception | bytes) -> str:
    """Normalize mixed error payloads into plain newline-separated log text."""
    if isinstance(error_log, Exception):
        error_log = str(error_log)
    elif isinstance(error_log, bytes):
        error_log = error_log.decode("utf-8", errors="replace")
    elif not isinstance(error_log, str):
        error_log = str(error_log)

    # Normalize line endings without unescaping literal \n, which would corrupt
    # LaTeX commands starting with \n (such as \nu, \nabla, \neq, \newcommand).
    error_log = error_log.replace("\r\n", "\n").replace("\r", "\n")

    if _COMPILER_LOG_PREFIX in error_log:
        error_log = error_log.split(_COMPILER_LOG_PREFIX, maxsplit=1)[1]

    unwrapped = _unwrap_tex_log(error_log)
    return unwrapped.strip()


def _match_known_compile_error(log_text: str) -> str:
    """Return a friendly known-error message for common dependency failures."""
    lowered = log_text.lower()
    normalized = re.sub(r"\s+", " ", lowered)

    package_missing_patterns = (
        r"latex error:\s*file\s+[`'\"]?[^\s`'\"]+\.sty[`'\"]?\s+not found",
        r"\.sty\s+not\s+found",
    )
    for pattern in package_missing_patterns:
        if re.search(pattern, normalized):
            return (
                "LaTeX dependency error: a required package is unavailable in this renderer. "
                "Try removing unsupported \\usepackage lines."
            )

    font_failure_patterns = (
        r"fontenc\.sty.*fatal error",
        r"latex font error",
        r"mktextfm",
        r"kpathsea.*font",
        r"font .* not loadable",
        r"font .* not found",
        r"metric \(tfm\) file not found",
    )
    for pattern in font_failure_patterns:
        if re.search(pattern, normalized):
            return (
                "LaTeX dependency error: required fonts are unavailable in this renderer. "
                "Try standard fonts or remove custom font settings."
            )

    return ""


def _extract_generated_line_number(log_text: str) -> int | None:
    line_match = re.search(
        r'(?:[A-Za-z]:[^\r\n:]*\.tex|\"[^\"]+\.tex\"|[^\r\n:]*\.tex):\s*(\d+):',
        log_text,
    )
    if line_match:
        return int(line_match.group(1))
    l_match = re.search(r"(?m)^l\.(\d+)\b", log_text)
    if l_match:
        return int(l_match.group(1))
    return None


def _map_generated_line_number(
    generated_line_no: int | None,
    render_request: RenderRequest | None,
) -> int | None:
    if generated_line_no is None or render_request is None:
        return generated_line_no
    return render_request.generated_to_user_line.get(generated_line_no)


def _find_snippet_line_for_generated_line(log_text: str, generated_line_no: int | None) -> str:
    if generated_line_no is None:
        return ""
    match = re.search(rf"(?m)^l\.{generated_line_no}\s+(.*)$", log_text)
    return match.group(1).strip() if match else ""


def _extract_last_command_from_snippet(snippet_line: str) -> str | None:
    commands = [
        _normalize_command_name(match.group(0))
        for match in _COMMAND_TOKEN_RE.finditer(snippet_line)
    ]
    valid_commands = [
        command for command in commands
        if command and command not in _IGNORE_WRAPPER_COMMANDS
    ]
    return valid_commands[-1] if valid_commands else None


_extract_command_from_snippet = _extract_last_command_from_snippet


def _extract_command_from_log_context(log_text: str) -> str | None:
    """Extract undefined command from TeX error context like <argument> or <recently read>."""
    arg_matches = re.finditer(
        r"(?:<argument>|<recently read>|<to be read again>|<inserted text>)\s*(.+?)(?=\r?\n\s*(?:l\.|\<|\Z)|$)",
        log_text,
        re.DOTALL,
    )
    for match in arg_matches:
        for line in match.group(1).splitlines():
            cmd = _extract_last_command_from_snippet(line)
            if cmd:
                return cmd
    return None


def _resolve_truncated_command_from_source(
    snippet_line: str,
    render_request: RenderRequest | None,
    user_line_no: int | None,
) -> str | None:
    """Recover a command name when TeX snippet output truncates it with an ellipsis."""
    if render_request is None or not snippet_line:
        return None
    source_line = _extract_source_line(render_request.source_expr, user_line_no)
    candidates = [
        _normalize_command_name(match.group(0))
        for match in _COMMAND_TOKEN_RE.finditer(source_line)
    ]
    valid_candidates = [c for c in candidates if c and c not in _IGNORE_WRAPPER_COMMANDS]
    if not valid_candidates:
        return None

    # Check for leading ellipsis: ...suffix
    leading_match = re.search(r"\.{3}([A-Za-z@]+)", snippet_line)
    if leading_match:
        suffix = leading_match.group(1)
        matches = [c for c in valid_candidates if c.lstrip("\\").endswith(suffix)]
        if len(matches) == 1:
            return matches[0]

    # Check for trailing ellipsis: \prefix...
    trailing_match = re.search(r"\\([A-Za-z@]+)\.{3}", snippet_line)
    if trailing_match:
        prefix = trailing_match.group(1)
        matches = [c for c in valid_candidates if c.lstrip("\\").startswith(prefix)]
        if len(matches) == 1:
            return matches[0]

    return None


def _find_user_line_for_command(expr: str | None, command: str | None) -> int | None:
    if not expr or not command:
        return None
    for idx, line in enumerate(expr.splitlines(), start=1):
        if re.search(rf"(?<![A-Za-z@]){re.escape(command)}(?![A-Za-z@])", line):
            return idx
    return None


def _extract_best_command(
    log_text: str,
    render_request: RenderRequest | None,
    user_line_no: int | None,
    generated_line_no: int | None,
) -> str | None:
    # 1. Prefer explicit TeX error context (<argument> or <recently read>)
    cmd = _extract_command_from_log_context(log_text)
    if cmd:
        return cmd

    # 2. Check the compiler snippet line l.<generated_line_no>
    snippet_line = _find_snippet_line_for_generated_line(log_text, generated_line_no)
    if snippet_line:
        resolved = _resolve_truncated_command_from_source(snippet_line, render_request, user_line_no)
        if resolved:
            return resolved
        cmd = _extract_last_command_from_snippet(snippet_line)
        if cmd:
            return cmd

    # 3. Check any l.<line> line in log_text
    any_line_match = re.search(r"(?m)^l\.(\d+)\s+(.*)$", log_text)
    if any_line_match:
        resolved = _resolve_truncated_command_from_source(any_line_match.group(2), render_request, user_line_no)
        if resolved:
            return resolved
        cmd = _extract_last_command_from_snippet(any_line_match.group(2))
        if cmd:
            return cmd

    # 4. Fall back to user source line only if exactly ONE candidate command exists
    if render_request is not None:
        source_line = _extract_source_line(render_request.source_expr, user_line_no)
        commands = [
            _normalize_command_name(match.group(0))
            for match in _COMMAND_TOKEN_RE.finditer(source_line)
        ]
        valid_commands = [c for c in commands if c and c not in _IGNORE_WRAPPER_COMMANDS]
        if len(valid_commands) == 1:
            return valid_commands[0]

    return None


def _format_pgf_unknown_operator_message(expression: str) -> str:
    explicit = _IMPLICIT_MULTIPLICATION_RE.sub(lambda match: match.group(0) + "*", expression)
    if explicit != expression:
        return f"pgfplots needs explicit multiplication: write `{explicit}` instead of `{expression}`."
    return (
        f"pgfplots couldn't read `{expression}`. "
        "Write multiplication explicitly with `*`, for example `2*x` instead of `2x`."
    )


def _format_environment_error(
    env_name: str,
    line_no: int | None,
    snippet: str | None = None,
) -> str:
    required_package = _ENVIRONMENT_PACKAGES.get(env_name.lower())
    if required_package:
        return _format_user_error(
            "LaTeX environment error",
            f"`{env_name}` requires `\\usepackage{{{required_package}}}` in the preamble.",
            line_no,
            snippet=snippet,
        )
    return _format_user_error(
        "LaTeX environment error",
        f"`{env_name}` is unavailable in this renderer or is missing a required package import.",
        line_no,
        snippet=snippet,
    )


def _classify_compile_error(
    log_text: str,
    render_request: RenderRequest | None,
) -> str:
    generated_line_no = _extract_generated_line_number(log_text)
    user_line_no = _map_generated_line_number(generated_line_no, render_request)
    lowered = log_text.lower()

    snippet = _format_source_snippet(
        render_request.source_expr if render_request else None,
        user_line_no,
    )

    unicode_match = _UNICODE_CHARACTER_NOT_SET_UP_RE.search(log_text)
    if unicode_match:
        code_point = unicode_match.group(1).upper()
        return _format_user_error(
            "LaTeX syntax error",
            f"`{chr(int(code_point, 16))}` (U+{code_point}) isn't supported by this renderer; "
            "replace it with a LaTeX command (for example `\\pi` for `π`).",
            user_line_no,
            snippet=snippet,
        )

    file_ended_match = re.search(
        r"file\s+ended\s+while\s+scanning\s+use\s+of\s+(\\[A-Za-z@]+)",
        log_text,
        re.IGNORECASE,
    )
    if file_ended_match:
        command = _normalize_command_name(file_ended_match.group(1))
        return _format_user_error(
            "LaTeX syntax error",
            _format_missing_closing_brace_message(command),
            user_line_no,
            snippet=snippet,
        )

    environment_match = re.search(
        r"environment\s+([^\s.]+)\s+undefined",
        log_text,
        re.IGNORECASE,
    )
    if environment_match:
        return _format_environment_error(
            environment_match.group(1),
            user_line_no,
            snippet=snippet,
        )

    if re.search(r"missing\s*\}\s*inserted", lowered):
        command = _extract_best_command(
            log_text,
            render_request,
            user_line_no,
            generated_line_no,
        )
        return _format_user_error(
            "LaTeX syntax error",
            _format_missing_closing_brace_message(command),
            user_line_no,
            snippet=snippet,
        )

    if re.search(r"missing\s*\$\s*inserted", lowered):
        return _format_user_error(
            "LaTeX syntax error",
            "Missing a math delimiter like `$...$` or `\\[...\\]`.",
            user_line_no,
            snippet=snippet,
        )

    if re.search(r"undefined\s+control\s+sequence", lowered):
        command = _extract_best_command(
            log_text,
            render_request,
            user_line_no,
            generated_line_no,
        )
        if command and render_request and render_request.source_expr:
            exact_user_line = _find_user_line_for_command(render_request.source_expr, command)
            if exact_user_line is not None:
                user_line_no = exact_user_line
                snippet = _format_source_snippet(render_request.source_expr, user_line_no)
        if command:
            message = f"`{command}` is undefined. Check the command name or add the required package."
            suggestion = suggest_command(command)
            if suggestion:
                message += f" Did you mean `{suggestion}`?"
            return _format_user_error(
                "LaTeX command error",
                message,
                user_line_no,
                snippet=snippet,
            )
        return _format_user_error(
            "LaTeX command error",
            "An undefined command was used. Check the command name or add the required package.",
            user_line_no,
            snippet=snippet,
        )

    pgf_operator_match = _PGF_UNKNOWN_OPERATOR_RE.search(log_text)
    if pgf_operator_match:
        return _format_user_error(
            "LaTeX syntax error",
            _format_pgf_unknown_operator_message(pgf_operator_match.group(1)),
            user_line_no,
            snippet=snippet,
        )

    package_error_match = re.search(
        r"(?:(?:\S+\.tex|\"[^\"]+\.tex\"):\s*\d+:\s*)?(?:!\s*)?(?:Package|Class|Module)\s+([A-Za-z0-9_-]+)\s+Error:\s*(.*)",
        log_text,
    )
    if package_error_match:
        pkg_name = package_error_match.group(1).strip()
        first_line = package_error_match.group(2)
        remainder = log_text[package_error_match.end():]
        full_message = _collect_error_message(first_line, remainder, pkg_name=pkg_name)
        sanitized_message = re.sub(r"\s+", " ", full_message).strip().rstrip(".")
        return _format_user_error(
            "LaTeX syntax error",
            f"[{pkg_name}] {sanitized_message}.",
            user_line_no,
            snippet=snippet,
        )

    latex_error_match = re.search(r"LaTeX Error:\s*(.*)", log_text)
    if latex_error_match:
        first_line = latex_error_match.group(1)
        remainder = log_text[latex_error_match.end():]
        full_message = _collect_error_message(first_line, remainder, pkg_name="LaTeX")
        sanitized_message = re.sub(r"\s+", " ", full_message).strip().rstrip(".")
        return _format_user_error(
            "LaTeX syntax error",
            sanitized_message + ".",
            user_line_no,
            snippet=snippet,
        )

    generic_error_match = re.search(
        r"(?m)^(?:!\s*|(?:[A-Za-z]:[^\r\n:]*\.tex|\"[^\"]+\.tex\"|[^\r\n:]*\.tex):\s*\d+:\s*(?:!\s*)?)(.+)$",
        log_text,
    )
    if generic_error_match:
        first_line = generic_error_match.group(1)
        remainder = log_text[generic_error_match.end():]
        full_message = _collect_error_message(first_line, remainder)
        sanitized_message = re.sub(r"\s+", " ", full_message).strip().rstrip(".")
        if sanitized_message and not any(
            token in sanitized_message.lower()
            for token in ("fatal error", "emergency stop", "runaway argument")
        ):
            return _format_user_error(
                "LaTeX syntax error",
                sanitized_message + ".",
                user_line_no,
                snippet=snippet,
            )

    if render_request and render_request.preflight_issue:
        return _format_preflight_issue(render_request.preflight_issue)

    if any(
        token in lowered
        for token in (
            "fatal error occurred",
            "emergency stop",
            "runaway argument",
            "missing \\endgroup inserted",
        )
    ):
        return _UNKNOWN_COMPILE_ERROR

    return ""


def find_latex_error(
    error_log: str | Exception | bytes,
    render_request: RenderRequest | None = None,
) -> str:
    """
    Will take an exception error, and parse the error into a str

    -NOTE- | Attributes are str, exception and bytes
    for different operating system compatability issues

    Attributes
        error_log: str | Exception | bytes
    """
    normalized_log = _normalize_error_log(error_log)
    known_error = _match_known_compile_error(normalized_log)
    if known_error:
        return known_error

    classified_error = _classify_compile_error(normalized_log, render_request)
    if classified_error:
        return classified_error
    return ""


def remove_superfluous(expr: str) -> str:
    """
    Takes a raw expression string and removes
    specified strings or uses alternate LaTeX syntax for
    compatability

    Attributes
        expr: str

    """

    # Remove any comments
    # Replace  \fill[blue] with \draw[fill=blue]

    expr = expr.strip()

    if r'\maketitle' in expr or r'\author' in expr or r'\title' in expr:
        expr = expr.replace(r'\maketitle', "")
        expr = expr.replace(r'\author', r'\bf')
        expr = expr.replace(r'\title', r'\bf')

    if r'\fill' in expr:
        expr = expr.replace(r'\fill[', r'\draw[fill=')

    return _ensure_math_delimiters(expr)


def _ensure_math_delimiters(expr: str) -> str:
    """Wrap plain math input in a broadly compatible display-style math mode."""
    stripped = expr.strip()
    display_batch_blocks = _extract_display_math_batch_blocks(stripped)
    if not stripped:
        result = stripped
    elif r"\documentclass" in stripped or r"\begin{document}" in stripped:
        result = stripped
    elif _TOP_LEVEL_DISPLAY_MATH_ENV_RE.search(stripped):
        result = stripped
    elif display_batch_blocks and len(display_batch_blocks) > 1:
        result = _wrap_display_math_batch(display_batch_blocks)
    elif _contains_explicit_display_math_blocks(stripped):
        result = _normalize_display_math_blocks(stripped)
    elif _is_text_with_inline_math(stripped):
        result = stripped
    elif _has_explicit_math_delimiters(stripped):
        result = stripped
    else:
        result = rf"$\displaystyle {stripped}$"

    return result


def _contains_explicit_display_math_blocks(expr: str) -> bool:
    return bool(
        re.search(r"(?s)\$\$.+?\$\$", expr)
        or re.search(r"(?s)\\\[.+?\\\]", expr)
    )


_DISPLAY_MATH_BLOCK_RE = re.compile(r"(?s)\$\$(.+?)\$\$|\\\[(.+?)\\\]")


def _extract_display_math_batch_blocks(expr: str) -> list[str] | None:
    blocks: list[str] = []
    cursor = 0

    for match in _DISPLAY_MATH_BLOCK_RE.finditer(expr):
        if expr[cursor:match.start()].strip():
            return None
        block = match.group(1) if match.group(1) is not None else match.group(2)
        blocks.append(block.strip())
        cursor = match.end()

    if not blocks or expr[cursor:].strip():
        return None

    return blocks


def _normalize_display_math_blocks(expr: str) -> str:
    expr = re.sub(
        r"(?s)\$\$(.+?)\$\$",
        lambda match: _wrap_display_math_content(match.group(1)),
        expr,
    )
    return re.sub(
        r"(?s)\\\[(.+?)\\\]",
        lambda match: _wrap_display_math_content(match.group(1)),
        expr,
    )


def _wrap_display_math_batch(blocks: list[str]) -> str:
    return (
        "$\\displaystyle \\begin{gathered}\n"
        + "\\\\\n".join(blocks)
        + "\n\\end{gathered}$"
    )


def _wrap_display_math_content(content: str) -> str:
    return "$\\displaystyle " + content.strip() + "$"


def _has_explicit_math_delimiters(expr: str) -> bool:
    if expr.startswith(r"\[") and expr.endswith(r"\]"):
        return True
    if expr.startswith(r"\(") and expr.endswith(r"\)"):
        return True
    if expr.startswith("$$") and expr.endswith("$$"):
        return True
    if expr.startswith("$") and expr.endswith("$"):
        return True
    return False


_MATH_SEGMENT_DELIMITERS = (("$$", "$$"), (r"\(", r"\)"), (r"\[", r"\]"), ("$", "$"))
_INLINE_MATH_OPENERS = ("$", r"\(")
_MATH_ONLY_CHARS = "^_"


def _math_segment_delimiters_at(expr: str, index: int) -> tuple[str, str] | None:
    for opener, closer in _MATH_SEGMENT_DELIMITERS:
        if expr.startswith(opener, index):
            return opener, closer
    return None


def _is_text_with_inline_math(expr: str) -> bool:
    """
    True when expr is prose with inline `$...$` or `\\(...\\)` math, so it should
    render in text mode instead of being wrapped in math mode.

    Math delimiters nested inside braces (e.g. `\\text{if $x$}` in a formula) are
    ignored, and `^` or `_` outside math means the input is really a formula.
    """
    has_inline_math = False
    has_outside_text = False
    closer: str | None = None
    brace_depth = 0
    i = 0
    while i < len(expr):
        if closer is None:
            delimiters = _math_segment_delimiters_at(expr, i) if brace_depth == 0 else None
            if delimiters:
                opener, closer = delimiters
                has_inline_math = has_inline_math or opener in _INLINE_MATH_OPENERS
                i += len(opener)
                continue
            char = expr[i]
            if brace_depth == 0 and char in _MATH_ONLY_CHARS:
                return False
            if char == "{":
                brace_depth += 1
            elif char == "}":
                brace_depth -= 1
            has_outside_text = has_outside_text or not char.isspace()
        elif expr.startswith(closer, i):
            i += len(closer)
            closer = None
            continue
        i += 2 if expr[i] == "\\" else 1

    return closer is None and has_inline_math and has_outside_text


def remove_hazardous_latex(expr: str) -> str:
    """ Basic regex removal for hazardous commands

    Attribute:
    expr: str

    """
    patterns = [
        r'(\\write18[^}]*)',  # \write18
        r'(\\openout[^}]*)',  # \openout
        r'(\\usepackage\{shellesc\})',
        # ...
    ]
    for pat in patterns:
        expr = re.sub(pat, "", expr, flags=re.IGNORECASE)
    return expr
