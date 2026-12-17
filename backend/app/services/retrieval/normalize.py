"""Match-time normalization for the V2 retrieval engine (contract 01 §2).

``match_key`` produces a comparison key only. It never writes back to the
original text, never reorders characters, and never deletes content that
carries meaning. The original string stays authoritative everywhere.

Rules implemented here (T02 step 1):

* NFC/NFKC compatibility differences collapse to one key.
* English case, full-width/half-width brackets and digits fold.
* Soft hyphens and PDF-inserted spaces between CJK and Latin runs are removed.
* Mathematical alphanumeric symbols (``𝑂``, ``𝑛``) fold to ASCII letters so a
  query and a page written with different math alphabets still compare equal.
* Content that must NOT be folded away: years, units and formulas are kept as
  data elsewhere; this function only decides whether two strings are the same
  *key*, so folding ``−``/``-`` is safe while dropping digits would not be.
"""

import re
import unicodedata

# Runs used when deciding whether a space is a PDF artefact (CJK next to Latin)
# or a meaningful word separator (Latin next to Latin).
_CJK = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_LATIN = r"A-Za-z0-9"

_PDF_SPACE = re.compile(rf"(?<=[{_CJK}])\s+(?=[{_LATIN}])|(?<=[{_LATIN}])\s+(?=[{_CJK}])")

# Unicode dash-like characters and minus signs that mean the same operator.
_DASHES = dict.fromkeys(
    "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\uff0d", "-"
)
# Full-width and CJK punctuation that has a plain ASCII equivalent for matching.
_PUNCT = {
    ord("（"): "(", ord("）"): ")", ord("［"): "[", ord("］"): "]",
    ord("｛"): "{", ord("｝"): "}", ord("，"): ",", ord("。"): ".",
    ord("："): ":", ord("；"): ";", ord("　"): " ",
}
# Soft hyphen (U+00AD), zero-width joiner/non-joiner, BOM and friends.
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"), None)


def match_key(text: str) -> str:
    """Return the comparison key for ``text``.

    The result is only ever compared against another ``match_key`` result. It is
    never rendered, never stored as the original text and never written back.
    """
    if not isinstance(text, str):
        raise TypeError("match_key requires a string")

    value = text.translate(_INVISIBLE)
    value = value.translate(_DASHES)
    value = value.translate(_PUNCT)
    # NFKC folds compatibility forms: full-width letters/digits, superscripts
    # and the Mathematical Alphanumeric Symbols block (𝑂 → O, 𝑛 → n).
    value = unicodedata.normalize("NFKC", value)
    value = value.casefold()
    # PDF extraction inserts a space when a CJK run touches a Latin run. The
    # same term is one key regardless of that space.
    value = _PDF_SPACE.sub("", value)
    return " ".join(value.split())


__all__ = ["match_key"]
