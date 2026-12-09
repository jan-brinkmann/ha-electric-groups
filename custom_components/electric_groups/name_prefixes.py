"""Read and normalize the shared name prefixes for the members overview."""

import logging
from pathlib import Path
from unicodedata import normalize

from homeassistant.core import HomeAssistant
from homeassistant.helpers.singleton import singleton
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

DATA_DEFAULT_NAME_PREFIXES = HassKey[tuple[str, ...]](f"{DOMAIN}.default_name_prefixes")
SIGNAL_NAME_PREFIXES_CHANGED = f"{DOMAIN}_name_prefixes_changed"
_DEFAULT_PREFIXES_FILE = Path(__file__).with_name("name_prefixes.txt")
_LOGGER = logging.getLogger(__name__)


def parse_name_prefixes(text: str) -> list[str]:
    """Split prefixes on commas or lines and deduplicate by normalized casing."""
    unique_prefixes: dict[str, str] = {}
    for value in text.replace(",", "\n").splitlines():
        if prefix := " ".join(value.split()):
            key = normalize("NFC", prefix).lower().upper()
            unique_prefixes.setdefault(key, prefix)
    return list(unique_prefixes.values())


def _read_default_name_prefixes() -> tuple[str, ...]:
    """Read the packaged UTF-8 list and use an empty default if unavailable."""
    try:
        text = _DEFAULT_PREFIXES_FILE.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ()
    except (OSError, UnicodeDecodeError) as err:
        _LOGGER.warning("Could not read default name prefixes (%s)", err)
        return ()
    return tuple(parse_name_prefixes(text))


@singleton(DATA_DEFAULT_NAME_PREFIXES, async_=True)
async def async_load_default_name_prefixes(hass: HomeAssistant) -> tuple[str, ...]:
    """Read the default file off the event loop once per Home Assistant instance."""
    return await hass.async_add_executor_job(_read_default_name_prefixes)
