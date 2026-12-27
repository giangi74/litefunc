"""The options of the whole service, chosen in the console and kept in data/settings.json."""

import json
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from urllib.parse import urlsplit

from litefunc.deployments import _replace
from litefunc.i18n import LANGUAGES, t

LOG_DAYS = (30, 90, 365)  # not less than the longest period of the dashboard
RANGES = {"concurrent": (1, 64, "options.concurrent_wrong"), "waiting": (0, 1000, "options.waiting_wrong")}
MAX_NAME = 40


@dataclass(frozen=True)
class Options:
    name: str = ""  # tells this server from the others
    language: str | None = None  # for whoever does not ask for one; None if nobody has chosen it
    functions_url: str = ""  # only shown: it decides nothing
    concurrent: int = 4  # functions that run together
    waiting: int = 20  # calls that wait for their turn
    log_days: int = 30
    schedules_stopped: str | None = None  # since when no schedule starts: empty if it is not known, None if they start

    def __post_init__(self):
        if not isinstance(self.name, str) or len(self.name) > MAX_NAME or not self.name.isprintable():
            raise ValueError(t("options.name_wrong", max=MAX_NAME))
        if self.language is not None and (not isinstance(self.language, str) or self.language not in LANGUAGES):
            raise ValueError(t("options.language_wrong", languages=", ".join(LANGUAGES)))
        if not isinstance(self.functions_url, str) or (self.functions_url and not _is_address(self.functions_url)):
            raise ValueError(t("options.functions_url_wrong"))
        for name, (lowest, highest, message) in RANGES.items():
            value = getattr(self, name)
            # bool is an int in Python
            if not isinstance(value, int) or isinstance(value, bool) or not lowest <= value <= highest:
                raise ValueError(t(message, lowest=lowest, highest=highest))
        if self.log_days not in LOG_DAYS or isinstance(self.log_days, bool):
            raise ValueError(t("options.log_days_wrong", days=", ".join(map(str, LOG_DAYS))))
        if self.schedules_stopped is not None and not isinstance(self.schedules_stopped, str):
            raise ValueError(t("options.schedules_wrong"))


def _is_address(text: str) -> bool:
    """Only the origin, as in the bar of the browser: the console adds the rest."""
    try:
        parts = urlsplit(text)
        port = parts.port  # ValueError if it is not one
    except ValueError:
        return False
    host = parts.hostname
    plain = f"{parts.scheme}://{f'[{host}]' if host and ':' in host else host}{f':{port}' if port else ''}"
    return parts.scheme in ("http", "https") and bool(host) and text.isascii() and " " not in text and text.lower() == plain


def read_options(data: Path, initial: Options) -> Options:
    """`initial` has the values that the file does not say. ValueError explains what is wrong with the file."""
    try:
        found = json.loads((data / "settings.json").read_bytes())
    except FileNotFoundError:
        return initial
    except OSError as e:  # its message would show the path on the disk
        raise ValueError(e.strerror) from e
    except (ValueError, RecursionError) as e:
        raise ValueError(t("options.not_json")) from e
    if not isinstance(found, dict):
        raise ValueError(t("options.not_json"))
    known = {field.name for field in fields(Options)}  # a later release can have written others
    return replace(initial, **{name: value for name, value in found.items() if name in known})


def write_options(data: Path, options: Options, initial: Options) -> None:
    before = asdict(initial)
    _replace(data / "settings.json", json.dumps({name: value for name, value in asdict(options).items() if value != before[name]}))
