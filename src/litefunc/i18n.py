"""Texts in the language of whoever is calling. Each file in static/locales is a language: the page uses them too."""

import json
import re
from contextvars import ContextVar
from pathlib import Path

DEFAULT = "en"  # where nobody has asked for a language, nor chosen one in the settings
LANGUAGES: dict[str, dict[str, str]] = {
    f.stem: json.loads(f.read_text(encoding="utf-8")) for f in sorted((Path(__file__).parent / "static/locales").glob("*.json"))
}
language: ContextVar[str] = ContextVar("language", default=DEFAULT)


def choose_language(accepted: str, otherwise: str | None = None) -> str:
    """The first available language in an Accept-Language header or in the LANG variable, or else the other one."""
    for item in accepted.split(","):
        code = item.partition(";")[0].strip().lower().replace("_", "-")
        for candidate in (code, code.partition("-")[0]):
            if candidate in LANGUAGES:
                return candidate
    return otherwise or DEFAULT


def t(key: str, /, **values) -> str:
    # not str.format: some texts contain braces. One pass, so the values are never interpreted
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), LANGUAGES[language.get()][key])
