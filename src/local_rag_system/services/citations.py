"""Checks that the citations in an answer point at sources that were really supplied."""

import re

_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)
# [1] or [1, 2], but not a Markdown link such as [1](https://...).
_CITATION = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\](?!\()")


def invalid_citations(answer: str, source_count: int) -> list[int]:
    """Return cited numbers that have no source, in ascending order.

    This proves only that a source exists, not that it supports the sentence.
    """
    text = _CODE.sub("", answer)
    cited = {int(n) for match in _CITATION.finditer(text) for n in match.group(1).split(",")}
    return sorted(n for n in cited if not 1 <= n <= source_count)
