"""File patterns of a profile's `code_sources` (spec: docs/specs/documents.md, Code
archives): which files of an archive are read, and in which language."""

import re
from dataclasses import dataclass


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """A `/` separated glob as a regular expression matching a whole path.

    `*` matches any characters inside one segment, `?` one character, `**` any number of
    whole segments (none included); a pattern ending with `/**` matches everything under
    that folder, never the folder name alone.
    """
    parts: list[str] = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("/**", index) and index + 3 == len(pattern):
            parts.append("/.+")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(parts))


@dataclass(frozen=True)
class IncludeRule:
    pattern: str
    language: str


class Selector:
    """Picks the files to read: matched by no `exclude` pattern and by an `include`
    pattern, the first matching `include` giving the language."""

    def __init__(self, include: list[IncludeRule], exclude: list[str]) -> None:
        self._include = [(compile_pattern(rule.pattern), rule.language) for rule in include]
        self._exclude = [compile_pattern(pattern) for pattern in exclude]

    def language(self, path: str) -> str | None:
        """The language of the file at `path`; None when it is not read."""
        if any(pattern.fullmatch(path) for pattern in self._exclude):
            return None
        return next(
            (language for pattern, language in self._include if pattern.fullmatch(path)), None
        )
