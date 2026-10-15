"""One content-rating vocabulary shared by catalogue sources and public views."""
from __future__ import annotations

from collections.abc import Iterable


SAFE = "safe"
MATURE = "mature"
SUGGESTIVE = "suggestive"
EXPLICIT = "explicit"
VALUES = (SAFE, MATURE, SUGGESTIVE, EXPLICIT)
PUBLIC_VALUES = (SAFE, MATURE)
_RANK = {value: rank for rank, value in enumerate(VALUES)}

_EXPLICIT = {"hentai", "хентай", "pornographic", "pornography", "порнография"}
_SUGGESTIVE = {"erotica", "эротика", "smut", "incest", "инцест"}
_MATURE = {
    "adult", "для взрослых", "mature",
    "ecchi", "этти",
    "sexual violence", "сексуальное насилие",
}


def normalize(value: object, *, fallback: str = SAFE) -> str:
    text = str(value or "").strip().casefold()
    return text if text in _RANK else fallback


def most_restrictive(*values: object) -> str:
    return max((normalize(value) for value in values), key=_RANK.__getitem__, default=SAFE)


def from_genres(genres: Iterable[object], *, mature: bool = False) -> str:
    words = {str(value or "").strip().casefold() for value in genres}
    if words & _EXPLICIT:
        return EXPLICIT
    if words & _SUGGESTIVE:
        return SUGGESTIVE
    return MATURE if mature or words & _MATURE else SAFE


def from_mangadex(value: object) -> str:
    return {
        "pornographic": EXPLICIT,
        "erotica": SUGGESTIVE,
        # MangaDex has a separate `erotica` tier. Its `suggestive` tier is the
        # broad age/content warning used by ordinary works such as Vinland
        # Saga, so it belongs with MangaLibre's public mature catalogue.
        "suggestive": MATURE,
        "safe": SAFE,
    }.get(str(value or "safe").casefold(), SAFE)


def is_public(value: object) -> bool:
    return normalize(value) in PUBLIC_VALUES
