"""Turn visible test failures into bounded repository search queries."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SearchFeedback:
    query: str
    paths: tuple[str, ...]
    symbols: tuple[str, ...]


def from_test_failure(issue: str, test_name: str, output: str, max_chars: int = 4000) -> SearchFeedback:
    """Use only the test output available during the agent run, never hidden evaluation tests."""
    visible = output[-max_chars:]
    paths = tuple(dict.fromkeys(re.findall(r'File ["\']([^"\']+\.py)["\']|([\w./-]+\.py):\d+', visible)))
    flat_paths = tuple(dict.fromkeys(item for pair in paths for item in pair if item))
    symbols = tuple(dict.fromkeys(re.findall(r"\bin ([A-Za-z_]\w*)\b", visible)))
    errors = tuple(dict.fromkeys(re.findall(r"\b(?:AssertionError|[A-Za-z_]+Error|[A-Za-z_]+Exception)\b", visible)))
    query = " ".join((test_name, *flat_paths, *symbols, *errors))
    return SearchFeedback(query, flat_paths, symbols)
