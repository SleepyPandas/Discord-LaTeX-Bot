import difflib

_SUGGESTION_CUTOFF = 0.75

KNOWN_COMMANDS = frozenset(
    {
        # Fractions and roots
        "frac", "dfrac", "tfrac", "cfrac", "binom", "dbinom", "tbinom", "sqrt",
        # Big operators and named functions
        "sum", "prod", "coprod", "int", "iint", "iiint", "oint",
        "bigcup", "bigcap", "bigoplus", "bigotimes", "bigvee", "bigwedge",
        "lim", "limsup", "liminf", "sup", "inf", "max", "min", "arg", "det",
        "gcd", "deg", "dim", "ker", "exp", "log", "ln", "lg",
        "sin", "cos", "tan", "sec", "csc", "cot",
        "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "coth",
        "operatorname",
        # Greek letters
        "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta",
        "eta", "theta", "vartheta", "iota", "kappa", "lambda", "mu", "nu",
        "xi", "pi", "varpi", "rho", "varrho", "sigma", "varsigma", "tau",
        "upsilon", "phi", "varphi", "chi", "psi", "omega",
        "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon",
        "Phi", "Psi", "Omega",
        # Binary operators and relations
        "pm", "mp", "times", "div", "cdot", "ast", "star", "circ", "bullet",
        "oplus", "otimes", "cup", "cap", "setminus", "wedge", "vee", "neg",
        "leq", "geq", "neq", "le", "ge", "ne", "ll", "gg", "approx", "equiv",
        "sim", "simeq", "cong", "propto", "subset", "subseteq", "supset",
        "supseteq", "in", "notin", "ni", "mid", "parallel", "perp",
        # Symbols
        "infty", "partial", "nabla", "forall", "exists", "nexists",
        "emptyset", "varnothing", "hbar", "ell", "Re", "Im", "aleph",
        "angle", "prime", "ldots", "cdots", "vdots", "ddots", "dots",
        # Arrows
        "to", "gets", "mapsto", "rightarrow", "leftarrow", "leftrightarrow",
        "Rightarrow", "Leftarrow", "Leftrightarrow", "longrightarrow",
        "longleftarrow", "Longrightarrow", "Longleftarrow", "longmapsto",
        "implies", "impliedby", "iff", "uparrow", "downarrow", "Uparrow",
        "Downarrow", "hookrightarrow",
        # Fonts and text
        "mathbb", "mathbf", "mathcal", "mathfrak", "mathrm", "mathit",
        "mathsf", "mathtt", "boldsymbol", "text", "textbf", "textit",
        "textrm", "emph",
        # Accents and decorations
        "hat", "widehat", "bar", "overline", "underline", "vec", "dot",
        "ddot", "tilde", "widetilde", "overbrace", "underbrace",
        "overrightarrow", "overset", "underset", "stackrel",
        # Delimiters and sizing
        "left", "right", "big", "Big", "bigg", "Bigg", "langle", "rangle",
        "lfloor", "rfloor", "lceil", "rceil", "lvert", "rvert", "lVert",
        "rVert", "vert", "Vert",
        # Layout
        "begin", "end", "quad", "qquad", "displaystyle", "color",
        "textcolor", "pmod", "bmod", "substack",
    }
)


def suggest_command(name: str) -> str | None:
    """Return the closest known command (with a leading backslash) to an unknown one."""
    bare_name = name.lstrip("\\")
    if not bare_name or bare_name in KNOWN_COMMANDS:
        return None
    matches = difflib.get_close_matches(bare_name, KNOWN_COMMANDS, n=1, cutoff=_SUGGESTION_CUTOFF)
    return "\\" + matches[0] if matches else None
