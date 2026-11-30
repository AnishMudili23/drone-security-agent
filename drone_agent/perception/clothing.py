"""Do two clothing descriptions describe the same person?

The VLM words the same outfit differently from frame to frame. On the real night clip
(person_walking_night), one walker was described as "dark coat", then "dark jacket", then just
"jacket". With exact-string comparison the tracker made three people out of one, which raised three
NIGHT_PERSON alerts.

So two descriptions only *conflict* when they say something incompatible:

* clearly different colours ("red jacket" vs "blue jacket"), or
* clearly different kinds of garment ("uniform" vs "hoodie").

Missing information never conflicts: "jacket" is compatible with "dark jacket". Near-synonyms are
grouped: coat/jacket/raincoat/hoodie are all outerwear, and dark/black/navy are all "dark".
Accessories (hat, cap, mask) are ignored. The parser keeps only the first garment phrase, so
"dark coat and hat" may show up as "dark coat" in one frame and "hat" in the next.
"""
from __future__ import annotations

_COLOUR_GROUPS = {
    "dark": {"dark", "black", "navy", "charcoal", "dark-colored", "dark-coloured"},
    "light": {"light", "white", "cream", "beige", "light-colored", "light-coloured"},
    "grey": {"grey", "gray"},
    "red": {"red", "maroon", "burgundy"},
    "blue": {"blue", "light-blue"},
    "green": {"green", "olive"},
    "yellow": {"yellow", "hi-vis", "high-vis", "neon"},
    "orange": {"orange"},
    "brown": {"brown", "tan", "khaki"},
    "pink": {"pink", "purple"},
}
_COLOUR_OF = {w: g for g, words in _COLOUR_GROUPS.items() for w in words}

_GARMENT_CLASS = {
    "coat": "outerwear", "jacket": "outerwear", "raincoat": "outerwear", "hoodie": "outerwear",
    "shirt": "top", "t-shirt": "top",
    "vest": "vest",
    "uniform": "uniform",
    "clothes": None, "clothing": None,              # generic: any garment
}
_ACCESSORIES = {"hat", "cap", "mask"}


def _parse(desc: str) -> tuple[set[str], str | None, bool]:
    words = desc.lower().split()
    colours = {_COLOUR_OF[w] for w in words if w in _COLOUR_OF}
    noun = words[-1] if words else ""
    return colours, _GARMENT_CLASS.get(noun), noun in _ACCESSORIES


def clothing_specific(desc: str | None) -> bool:
    """A description precise enough to suggest the same person across a long gap: a colour AND a garment
    ("dark hoodie", "red jacket"). "jacket", "dark clothing" or "hat" are not."""
    if not desc:
        return False
    colours, garment, accessory = _parse(desc)
    return bool(colours) and garment is not None and not accessory


def clothing_compatible(a: str | None, b: str | None) -> bool:
    """True unless the two descriptions clearly describe different outfits."""
    if not a or not b or a == b:
        return True
    ca, ga, acc_a = _parse(a)
    cb, gb, acc_b = _parse(b)
    if acc_a != acc_b:
        return True   # "red cap" vs "blue jacket": different items, could be one person
    if ga and gb and ga != gb:
        return False  # "uniform" vs "hoodie"
    if ca and cb and not (ca & cb):
        return False  # "red jacket" vs "blue jacket"
    return True
