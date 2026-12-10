"""Prefecture names as printed in the daily bulletins.

Bulletins up to mid 2020 use a font whose Greek capitals map to the wrong
characters (for example ATTIKHS comes out as "ΑΣΣΗΚΖ΢"). The mapping is fixed,
so each canonical name is garbled the same way and looked up exactly.
"""

from __future__ import annotations

NATIONAL = "ΠΑΝΕΛΛΗΝΙΟΣ ΣΤΑΘΜΙΣΜΕΝΟΣ Μ.Ο."

# The 51 prefectures in bulletin order, read from the bulletin of 2025-06-11.
PREFECTURES: tuple[str, ...] = (
    "ΑΤΤΙΚΗΣ", "ΑΙΤΩΛΙΑΣ ΚΑΙ ΑΚΑΡΝΑΝΙΑΣ", "ΑΡΓΟΛΙΔΟΣ", "ΑΡΚΑΔΙΑΣ", "ΑΡΤΗΣ", "ΑΧΑΪΑΣ",
    "ΒΟΙΩΤΙΑΣ", "ΓΡΕΒΕΝΩΝ", "ΔΡΑΜΑΣ", "ΔΩΔΕΚΑΝΗΣΟΥ", "ΕΒΡΟΥ", "ΕΥΒΟΙΑΣ", "ΕΥΡΥΤΑΝΙΑΣ",
    "ΖΑΚΥΝΘΟΥ", "ΗΛΕΙΑΣ", "ΗΜΑΘΙΑΣ", "ΗΡΑΚΛΕΙΟΥ", "ΘΕΣΠΡΩΤΙΑΣ", "ΘΕΣΣΑΛΟΝΙΚΗΣ", "ΙΩΑΝΝΙΝΩΝ",
    "ΚΑΒΑΛΑΣ", "ΚΑΡΔΙΤΣΗΣ", "ΚΑΣΤΟΡΙΑΣ", "ΚΕΡΚΥΡΑΣ", "ΚΕΦΑΛΛΗΝΙΑΣ", "ΚΙΛΚΙΣ", "ΚΟΖΑΝΗΣ",
    "ΚΟΡΙΝΘΙΑΣ", "ΚΥΚΛΑΔΩΝ", "ΛΑΚΩΝΙΑΣ", "ΛΑΡΙΣΗΣ", "ΛΑΣΙΘΙΟΥ", "ΛΕΣΒΟΥ", "ΛΕΥΚΑΔΟΣ",
    "ΜΑΓΝΗΣΙΑΣ", "ΜΕΣΣΗΝΙΑΣ", "ΞΑΝΘΗΣ", "ΠΕΛΛΗΣ", "ΠΙΕΡΙΑΣ", "ΠΡΕΒΕΖΗΣ", "ΡΕΘΥΜΝΗΣ",
    "ΡΟΔΟΠΗΣ", "ΣΑΜΟΥ", "ΣΕΡΡΩΝ", "ΤΡΙΚΑΛΩΝ", "ΦΘΙΩΤΙΔΟΣ", "ΦΛΩΡΙΝΗΣ", "ΦΩΚΙΔΟΣ",
    "ΧΑΛΚΙΔΙΚΗΣ", "ΧΑΝΙΩΝ", "ΧΙΟΥ",
)

# How the old font prints each capital. Letters not listed print correctly.
# Γ and Δ both print as Γ. No two prefecture names collide because of it (tested).
_GARBLE = str.maketrans({
    "Τ": "Σ", "Ι": "Η", "Η": "Ζ", "Σ": "΢", "Δ": "Γ",
    "Ε": "Δ", "Υ": "Τ", "Χ": "Υ", "Ζ": "Ε",
})


# A second, partial form of the same font fault, seen in late 2017: only three letters move.
_GARBLE_PARTIAL = str.maketrans({"Τ": "Σ", "Σ": "΢", "Υ": "Τ"})


def garble(name: str) -> str:
    return name.translate(_GARBLE)


def garble_partial(name: str) -> str:
    return name.translate(_GARBLE_PARTIAL)


_LOOKUP: dict[str, str] = {}
for _form in (lambda n: n, garble, garble_partial):
    for _name in PREFECTURES:
        _printed = _form(_name)
        if _LOOKUP.get(_printed, _name) != _name:
            raise AssertionError(f"{_printed} would map to two prefectures")
        _LOOKUP[_printed] = _name


def canonical(printed: str) -> str | None:
    """Canonical prefecture name for a name as printed, plain or garbled. None if unknown."""
    return _LOOKUP.get(" ".join(printed.split()))
