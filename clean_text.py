"""Turn untrusted text (transaction descriptions, error messages) into safe plain text.

Merchants and other people write these strings, so they could contain hidden
characters or text meant to steer an AI. We can't make the *words* safe, but
we can remove what hides them: invisible characters, odd whitespace, huge length.
Steps, in order (spec section 3.5): NFKC normalize, drop control and invisible
characters, collapse whitespace, cut to 80 characters.
"""
import unicodedata

MAX_LEN = 80


def clean(text) -> str:
    if not isinstance(text, str):
        return ""
    # NFKC folds look-alike forms (full-width letters, ligatures) to plain ones.
    text = unicodedata.normalize("NFKC", text)
    out = []
    for ch in text:
        if ch.isspace():
            out.append(" ")  # tabs, newlines, no-break spaces all become one space
        elif unicodedata.category(ch)[0] != "C":
            # Category C* = control, format (zero-width, bidi overrides),
            # surrogates, private use, unassigned. All dropped.
            out.append(ch)
    collapsed = " ".join("".join(out).split())
    return collapsed[:MAX_LEN].strip()
