"""UI texts in French and English (ADR 0011; spec: docs/specs/ui.md, Language).

The catalogues `en.json` (reference) and `fr.json` sit next to this module. The
language is chosen per client in the header; French is the default.
"""

import json
import string
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from nicegui.slot import Slot


class Language(StrEnum):
    FR = "fr"
    EN = "en"


DEFAULT_LANGUAGE = Language.FR
REFERENCE_LANGUAGE = Language.EN
LANGUAGE_KEY = "language"
"""Key of the language in the client storage (volatile: lost on reload)."""
CATALOGUE_DIR = Path(__file__).parent
_BYTES_PER_MB = 1024 * 1024


class CatalogueError(Exception):
    """A catalogue cannot be used: core does not start."""

    def __init__(self, file: Path, key: str, problem: str) -> None:
        super().__init__(f"UI catalogue {file.name}: {key}: {problem}")
        self.file = file
        self.key = key


@dataclass(frozen=True)
class Plural:
    one: str
    other: str


type Entry = str | Plural


def placeholders(entry: Entry) -> frozenset[str]:
    """Names of the `str.format` fields of an entry, both forms of a plural."""
    texts = (entry.one, entry.other) if isinstance(entry, Plural) else (entry,)
    return frozenset(
        name for text in texts for _, name, _, _ in string.Formatter().parse(text) if name
    )


def plural_form(language: Language, count: int) -> str:
    """French takes `one` for 0 and 1, English for 1 only."""
    singular = count in (0, 1) if language is Language.FR else count == 1
    return "one" if singular else "other"


def _flatten(file: Path, node: object, prefix: str) -> dict[str, Entry]:
    if not isinstance(node, dict):
        raise CatalogueError(file, prefix or "(root)", "must be an object")
    entries: dict[str, Entry] = {}
    for name, value in node.items():
        key = f"{prefix}{name}"
        if isinstance(value, str):
            entries[key] = value
        elif isinstance(value, dict) and set(value) == {"one", "other"}:
            one, other = value["one"], value["other"]
            if not isinstance(one, str) or not isinstance(other, str):
                raise CatalogueError(file, key, "plural forms must be strings")
            entries[key] = Plural(one, other)
        elif isinstance(value, dict):
            entries.update(_flatten(file, value, f"{key}."))
        else:
            raise CatalogueError(file, key, "must be a string, a plural or an object")
    return entries


def _read(file: Path) -> dict[str, Entry]:
    try:
        content = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CatalogueError(file, "(file)", str(error)) from error
    entries = _flatten(file, content, "")
    for key, entry in entries.items():
        try:
            for text in (entry.one, entry.other) if isinstance(entry, Plural) else (entry,):
                text.format_map({name: "" for name in placeholders(entry)})
        except (ValueError, IndexError) as error:
            raise CatalogueError(file, key, f"bad template: {error}") from error
    return entries


class Translator:
    """Both catalogues, checked against the English one when loaded."""

    def __init__(
        self, catalogues: Mapping[Language, Mapping[str, Entry]], default: Language
    ) -> None:
        self._catalogues = catalogues
        self.default = default

    @classmethod
    def load(cls, directory: Path = CATALOGUE_DIR) -> "Translator":
        catalogues = {language: _read(directory / f"{language}.json") for language in Language}
        reference = catalogues[REFERENCE_LANGUAGE]
        for language, entries in catalogues.items():
            file = directory / f"{language}.json"
            for key, entry in entries.items():
                if key not in reference:
                    raise CatalogueError(file, key, f"not in {REFERENCE_LANGUAGE}.json")
                expected = reference[key]
                if isinstance(entry, Plural) != isinstance(expected, Plural):
                    raise CatalogueError(file, key, "plural in one catalogue only")
                if placeholders(entry) != placeholders(expected):
                    raise CatalogueError(file, key, "placeholders differ from en.json")
        return cls(catalogues, DEFAULT_LANGUAGE)

    def keys(self, language: Language = REFERENCE_LANGUAGE) -> frozenset[str]:
        return frozenset(self._catalogues[language])

    def has(self, key: str) -> bool:
        return key in self._catalogues[REFERENCE_LANGUAGE]

    def entry(self, language: Language, key: str) -> Entry | None:
        found = self._catalogues[language].get(key)
        return found if found is not None else self._catalogues[REFERENCE_LANGUAGE].get(key)

    def text(self, language: Language, key: str, **params: object) -> str:
        """The text of `key`; a missing key shows the key itself."""
        entry = self.entry(language, key)
        if entry is None:
            return key
        if isinstance(entry, Plural):
            entry = entry.other
        return entry.format_map(params)

    def plural(self, language: Language, key: str, count: int, **params: object) -> str:
        entry = self.entry(language, key)
        if not isinstance(entry, Plural):
            return key if entry is None else entry.format_map({"count": count, **params})
        form = entry.one if plural_form(language, count) == "one" else entry.other
        return form.format_map({"count": count, **params})


TRANSLATOR = Translator.load()


def current_language() -> Language:
    """The language of the client being drawn; the default outside a client."""
    stack = Slot.get_stack()
    if not stack:
        return TRANSLATOR.default
    value = stack[-1].parent.client.storage.get(LANGUAGE_KEY)
    return Language(value) if value in tuple(Language) else TRANSLATOR.default


def set_language(language: Language) -> None:
    """Remember the language for the current client only (lost on reload)."""
    Slot.get_stack()[-1].parent.client.storage[LANGUAGE_KEY] = language.value


def t(key: str, **params: object) -> str:
    return TRANSLATOR.text(current_language(), key, **params)


def tn(key: str, count: int, **params: object) -> str:
    return TRANSLATOR.plural(current_language(), key, count, **params)


def error_key(error: Exception) -> str | None:
    """The catalogue key of an error, from its class and, when one class covers
    several cases, its `reason`; None when the catalogue does not know it."""
    key = f"errors.{type(error).__name__}"
    reason = getattr(error, "reason", None)
    if isinstance(reason, StrEnum) and TRANSLATOR.has(f"{key}.{reason.value}"):
        return f"{key}.{reason.value}"
    return key if TRANSLATOR.has(key) else None


def error_text(error: Exception) -> str:
    """An error as the UI shows it: translated from its attributes, or its English
    message when the catalogue does not know it."""
    key = error_key(error)
    if key is None:
        return str(error)
    params: dict[str, object] = {
        name: value for name, value in vars(error).items() if not name.startswith("_")
    }
    status = params.get("status")
    if isinstance(status, str):
        params["status"] = t(f"status.{status}")
    size_bytes = params.get("size_bytes")
    if isinstance(size_bytes, int):
        params["size_mb"] = f"{size_bytes / _BYTES_PER_MB:.1f}"
    try:
        return t(key, **params)
    except (KeyError, IndexError, ValueError):
        return str(error)
