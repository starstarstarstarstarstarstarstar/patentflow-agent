"""Where exactly in a text does a quote sit?

The rules compare a quote with a text after both are "normalised" (`rules.normalize`): line
breaks and runs of spaces become one space, curly quotation marks become straight ones,
letters become lower case, and a few look-alike characters are made the same. That is right
for deciding WHETHER the quote is there. But a citation needs the place in the ORIGINAL text,
and normalising changes the length of a text, so position 40 of the normalised text is not
position 40 of the original.

`find_quote` bridges the two. It normalises the text one character at a time and remembers,
for every character that comes out, which original character it came from. A match found in
the normalised text can then be walked back to the original.

One safety check keeps this honest. Normalising character by character is not always the same
as normalising the whole text at once (an accent written as a separate character joins the
letter before it only when the two are normalised together). So the character-by-character
result is compared with `rules.normalize(text)`, and when they differ `find_quote` gives up
and returns None. The caller then marks the whole chunk and says so. A position that may be
wrong is never returned.
"""

from __future__ import annotations

from prooflayer.verify.rules import _END_MARKS, normalize, splice_pieces

# A character that normalising leaves alone and that joins with nothing. One is put on each
# side of the character being normalised, because `normalize` strips spaces at the two ends and
# a lone space would vanish. With the fences a space comes back as " ".
_FENCE = "|"


def normalized_with_origins(text: str) -> tuple[str, list[int]] | None:
    """`rules.normalize(text)`, and for each character of it the index it came from in `text`.

    None when the character-by-character result is not what `rules.normalize` gives for the
    whole text (see the module docstring).
    """
    out: list[str] = []
    origins: list[int] = []
    for index, char in enumerate(text):
        piece = normalize(_FENCE + char + _FENCE)[1:-1]
        for c in piece:
            if c == " ":
                # Runs of spaces collapse to one, and a text does not start with a space.
                if not out or out[-1] == " ":
                    continue
            out.append(c)
            origins.append(index)
    if out and out[-1] == " ":  # ... and does not end with one
        out.pop()
        origins.pop()
    if "".join(out) != normalize(text):
        return None
    return "".join(out), origins


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """`(start, end)` such that `text[start:end]` is the quote as the document wrote it.

    The first place the quote occurs is returned, the same one the rules looked at.
    None when the quote is not in the text, or when its place cannot be worked out safely.
    """
    quote_norm = normalize(quote)
    if not quote_norm:
        return None
    mapped = normalized_with_origins(text)
    if mapped is None:
        # Second chance: the quote may be in the text exactly as written.
        start = text.find(quote)
        return (start, start + len(quote)) if quote and start >= 0 else None
    text_norm, origins = mapped
    at = text_norm.find(quote_norm)
    if at < 0:
        return None
    first = origins[at]
    last = origins[at + len(quote_norm) - 1]
    return first, last + 1


def find_quote_pieces(text: str, quote: str) -> list[tuple[int, int]] | None:
    """The place of each part of the quote in `text`, as the rules found it (version 7).

    One `(start, end)` for a quote found whole, or found once its last punctuation mark is
    dropped (rule T); one per piece for a quote joined from pieces of the text (rule S). None
    when the quote is not there or a place cannot be worked out safely (see `find_quote`).
    """
    whole = find_quote(text, quote)
    if whole is not None:
        return [whole]
    mapped = normalized_with_origins(text)
    if mapped is None:
        return None
    text_norm, origins = mapped
    cut = normalize(quote).rstrip(" " + _END_MARKS)
    if not cut:
        return None
    at = text_norm.find(cut)
    if at >= 0 and len(cut) >= 20:
        return [(origins[at], origins[at + len(cut) - 1] + 1)]
    pieces = splice_pieces(cut, text_norm)
    if pieces is None:
        return None
    return [(origins[a], origins[b - 1] + 1) for a, b in pieces]
