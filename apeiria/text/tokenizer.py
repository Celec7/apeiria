"""Tokenize searchable message text without loading resources at package import."""

import unicodedata
from dataclasses import dataclass

CJK_IDEOGRAPH_RANGES = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF))


@dataclass(frozen=True, slots=True)
class Token:
    """Preserve one normalized searchable token and its Unicode source span."""

    term: str
    start: int
    end: int


class Tokenizer:
    """Own one lazily initialized Jieba instance for retrieval work."""

    def __init__(self) -> None:
        """Load the bundled tokenizer dictionary only when retrieval is assembled."""
        import rjieba

        self._jieba = rjieba.Jieba()

    def tokenize(self, text: str) -> tuple[Token, ...]:
        """Return lexical spans while retaining Unicode code-point offsets."""
        result = list(self.words(text))
        seen = {(item.term, item.start, item.end) for item in result}
        for start, end in _cjk_spans(text):
            for size in (2, 3, 4):
                for offset in range(start, end - size + 1):
                    stop = offset + size
                    term = text[offset:stop].casefold()
                    key = (term, offset, stop)
                    if key not in seen:
                        result.append(Token(term=term, start=offset, end=stop))
                        seen.add(key)
        return tuple(sorted(result, key=lambda item: (item.start, item.end, item.term)))

    def words(self, text: str) -> tuple[Token, ...]:
        """Return dictionary words without overlapping CJK fallback n-grams."""
        result = []
        for surface, start, end in self._jieba.tokenize(text):
            term = unicodedata.normalize("NFC", surface).casefold()
            lexical = any(
                unicodedata.category(character)[0] in "LN" for character in term
            )
            if term and lexical:
                result.append(Token(term=term, start=start, end=end))
        return tuple(result)


def _cjk_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Find contiguous unified ideograph spans for overlapping fallback n-grams."""
    spans = []
    start: int | None = None
    for index, character in enumerate(text):
        codepoint = ord(character)
        is_cjk = any(
            lower <= codepoint <= upper for lower, upper in CJK_IDEOGRAPH_RANGES
        )
        if is_cjk and start is None:
            start = index
        elif not is_cjk and start is not None:
            spans.append((start, index))
            start = None
    if start is not None:
        spans.append((start, len(text)))
    return tuple(spans)
