import pytest

from local_rag_system.services.citations import invalid_citations


@pytest.mark.parametrize(
    ("answer", "sources", "expected"),
    [
        ("Fine [1][2].", 2, []),
        ("Wrong [3], [7] and [0].", 2, [0, 3, 7]),
        ("Grouped [1, 5].", 2, [5]),
        ("No sources at all [1].", 0, [1]),
        ("Code `a[9]` and a [9](https://example.com) link.", 1, []),
        ("```python\nx = a[42]\n```", 1, []),
        ("Unfinished block ```\nx = a[42]", 1, []),
    ],
)
def test_invalid_citations(answer: str, sources: int, expected: list[int]) -> None:
    assert invalid_citations(answer, sources) == expected
