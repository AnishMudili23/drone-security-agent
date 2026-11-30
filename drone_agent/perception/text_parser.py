"""Caption -> structured detections.

Turns a free-text frame description (simulated, or produced by the VLM) such as

    "Blue Ford F150 pickup truck entering through main gate"
    "Person in dark hoodie loitering near main gate"
    "Red Honda Civic parked in parking lot, two people walking toward warehouse"

into `Detection` objects (type, label, colour/make/model, action, zone, count).

Design notes
------------
* Deterministic + dependency-free so the pipeline is testable and runs at
  thousands of frames/sec. The VLM handles the *pixels -> words* step; this
  module handles the *words -> structure* step.
* Handles negation ("no vehicles", "without plates"), destination phrases
  ("walking toward warehouse" does not place the person *in* the warehouse),
  counts ("two people") and orphan clauses ("Person in hoodie, loitering").
* Vocabulary tables were first generated with Claude Code and then extended by
  hand while writing the scenario + tests (see docs/AI_TOOLS.md).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import PropertyConfig
from ..models import Detection

COLORS = [
    "white", "black", "blue", "red", "grey", "gray", "silver", "green", "yellow",
    "orange", "brown", "maroon", "beige", "navy", "dark", "golden",
]
VEHICLE_TYPES = {  # surface form -> canonical type
    "pickup truck": "truck", "pickup": "truck", "truck": "truck", "lorry": "truck",
    "sedan": "car", "hatchback": "car", "car": "car", "cars": "car",
    "suv": "suv", "minivan": "van", "van": "van", "vehicle": "vehicle", "vehicles": "vehicle",
    "motorcycle": "motorcycle", "motorbike": "motorcycle", "scooter": "scooter",
    "bicycle": "bicycle",
    # plurals / extra surface forms seen in real VLM captions
    "pickup trucks": "truck", "pickups": "truck", "trucks": "truck", "lorries": "truck",
    "semi-truck": "truck", "semi-trucks": "truck", "trailers": "truck", "trailer": "truck",
    "box trucks": "truck", "flatbed trucks": "truck", "sedans": "car", "hatchbacks": "car",
    "suvs": "suv", "vans": "van", "minivans": "van", "motorcycles": "motorcycle",
    "motorbikes": "motorcycle", "scooters": "scooter", "bicycles": "bicycle", "bikes": "bicycle",
    "bus": "bus", "buses": "bus",
}
PLURAL_VEHICLE_FORMS = {k for k in VEHICLE_TYPES if k.endswith("s") and k not in {"bus"}}
MAKES = {
    "ford": "ford", "toyota": "toyota", "honda": "honda", "tesla": "tesla",
    "chevrolet": "chevrolet", "chevy": "chevrolet", "hyundai": "hyundai",
    "maruti": "maruti", "tata": "tata", "mahindra": "mahindra", "bmw": "bmw",
    "audi": "audi", "mercedes": "mercedes", "nissan": "nissan", "kia": "kia",
}
MODELS = {  # model -> (make, canonical type)
    "f150": ("ford", "truck"), "f-150": ("ford", "truck"), "f 150": ("ford", "truck"),
    "camry": ("toyota", "car"), "fortuner": ("toyota", "suv"), "innova": ("toyota", "van"),
    "civic": ("honda", "car"), "city": ("honda", "car"), "activa": ("honda", "scooter"),
    "model 3": ("tesla", "car"), "tahoe": ("chevrolet", "suv"), "creta": ("hyundai", "suv"),
    "nexon": ("tata", "suv"), "scorpio": ("mahindra", "suv"), "swift": ("maruti", "car"),
}
VEHICLE_DESCRIPTORS = ["delivery", "police", "taxi", "garbage", "tow"]
PERSON_NOUNS = [
    "delivery person", "people", "person", "persons", "men", "man", "women", "woman",
    "individuals", "individual", "intruders", "intruder", "courier", "guard",
    "children", "child", "kids", "figure", "someone", "stranger", "pedestrian",
    "delivery driver", "drivers", "driver", "workers", "worker", "visitors", "visitor", "technician",
    "postman", "officer", "boy", "girl", "teenager", "teenagers",
]
ANIMAL_NOUNS = ["dog", "dogs", "cat", "cats", "deer", "cow", "cows", "monkey", "monkeys", "animal"]
PACKAGE_NOUNS = ["package", "parcel", "box", "bag"]
NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                "six": 6, "seven": 7, "eight": 8, "ten": 10, "several": 3, "multiple": 2,
                "group of": 3, "a few": 3, "a couple of": 2, "numerous": 8, "many": 8,
                "rows of": 10, "dozens of": 24, "a line of": 4}
# surface form -> canonical action, most specific first
ACTIONS = [
    ("climbing", "climbing"), ("climbed", "climbing"), ("jumping", "climbing"),
    ("scaling", "climbing"), ("tampering", "tampering"), ("forcing", "tampering"),
    ("breaking", "tampering"), ("prying", "tampering"),
    ("loitering", "loitering"), ("lurking", "loitering"), ("lingering", "loitering"),
    ("crouching", "crouching"), ("hiding", "crouching"), ("peering", "crouching"),
    ("running", "running"), ("fleeing", "running"),
    ("idling", "idling"), ("pulling in", "entering"), ("entering", "entering"),
    ("entered", "entering"), ("arriving", "entering"), ("driving in", "entering"),
    ("exiting", "exiting"), ("leaving", "exiting"), ("departing", "exiting"),
    ("driving out", "exiting"), ("parked", "parked"), ("parking", "parked"),
    ("stopped", "stopped"), ("standing", "standing"), ("waiting", "standing"),
    ("walking", "walking"), ("delivering", "delivering"), ("dropped", "delivering"),
    ("left package", "delivering"), ("carrying", "carrying"), ("crossing", "crossing"),
    ("sniffing", "crossing"), ("grazing", "crossing"), ("looking", "standing"),
]
_OBJECT_NOUNS = {w for w in [*VEHICLE_TYPES, *PERSON_NOUNS, *ANIMAL_NOUNS, *PACKAGE_NOUNS] if " " not in w}
CLOTHING_RE = re.compile(
    r"\b(?:in|wearing)\s+(?:a\s+|an\s+)?((?:[a-z-]+\s+){0,2}"
    r"(?:hoodie|jacket|shirt|t-shirt|uniform|coat|mask|cap|hat|clothes|clothing|vest|raincoat))\b"
)
NEGATIONS = {"no", "without", "zero", "nobody", "not", "devoid", "empty", "free"}  # "empty of people"
DESTINATION_WORDS = {"toward", "towards", "into the direction of"}
# Scenery, not location (real Qwen2.5-VL wording on the night walker clip):
#   "a fence on the right side", "possibly a street or a driveway".
# Such a mention is ignored unless a locative/action word ties it to an object ("climbing the fence").
HEDGE_WORDS = {"possibly", "perhaps", "maybe"}
SCENERY_AFTER = re.compile(r"^\s+(?:on|to)\s+the\s+(?:right|left)\b|^\s+in\s+the\s+(?:background|distance)\b")
LOCATIVE_WORDS = {"near", "at", "on", "by", "over", "along", "beside", "next", "in", "inside", "into", "through",
                  "climbing", "entering", "exiting", "leaving", "approaching", "from", "outside", "around",
                  "across", "under", "behind", "toward", "towards"}


def _find_words(text: str, words) -> list[tuple[int, str]]:
    """Return (position, word) for whole-word matches, longest phrase wins on overlap."""
    hits: list[tuple[int, int, str]] = []
    for w in sorted(words, key=len, reverse=True):
        for m in re.finditer(rf"(?<![a-z0-9-]){re.escape(w)}(?![a-z0-9-])", text):
            if not any(s <= m.start() < e for s, e, _ in hits):
                hits.append((m.start(), m.end(), w))
    return sorted((s, w) for s, _, w in hits)


NEG_FILLER = {"other", "visible", "any", "more", "signs", "sign", "of", "the", "such", "moving", "parked",
               "interacting", "with", "apparent", "obvious", "nearby", "additional", "further", "are", "is",
               "there", "were", "be", "seen", "present"}


def _negated(text: str, pos: int) -> bool:
    """Noun negation with a scope: 'no vehicles', 'no other visible vehicles',
    'not interacting with any vehicles' -> negated; but in 'SUV with no plates idling'
    the noun SUV is not. Every word between the negator and the noun must be filler."""
    prev = re.findall(r"[a-z']+", text[max(0, pos - 60):pos])[-6:]
    for i in range(len(prev) - 1, -1, -1):
        w = prev[i]
        if w in {"empty", "free", "devoid"} and (i + 1 >= len(prev) or prev[i + 1] != "of"):
            continue  # "an empty truck" is still a truck; only "empty of people" negates
        if w in NEGATIONS or w.endswith("n't"):
            # scope also spans coordinated nouns: "no vehicles or people", "no cars, trucks or vans"
            return all(x in NEG_FILLER or x in {"or", "nor", "and"} or x in _OBJECT_NOUNS for x in prev[i + 1:])
    return False


def _action_negated(text: str, pos: int) -> bool:
    """'not carrying', "isn't walking", 'is not moving' -> negated (tight 2-word window)."""
    prev = re.findall(r"[a-z']+", text[max(0, pos - 20):pos])[-2:]
    return any(p in {"not", "no", "never"} or p.endswith("n't") for p in prev)


@dataclass
class _Clause:
    text: str
    offset: int


class CaptionParser:
    def __init__(self, cfg: PropertyConfig):
        self.cfg = cfg
        self._zone_aliases = [(alias, key) for key, z in cfg.zones.items() for alias in z.aliases]

    # ---- zone ---------------------------------------------------------------
    def find_zone(self, text: str) -> str | None:
        best: tuple[int, int, str] | None = None
        for alias, key in self._zone_aliases:
            for m in re.finditer(rf"\b{re.escape(alias)}\b", text):
                before = text[max(0, m.start() - 12):m.start()].split()
                if before and before[-1] in DESTINATION_WORDS:
                    continue  # "walking toward warehouse" -> not *at* the warehouse
                if self._scenery_mention(text, m.start(), m.end()):
                    continue
                cand = (m.start(), -len(alias), key)
                if best is None or cand < best:
                    best = cand
        return best[2] if best else None

    @staticmethod
    def _scenery_mention(text: str, start: int, end: int) -> bool:
        """'... and a fence on the right side' / 'possibly a street or a driveway' describe the
        background, not where anyone is. Kept when a locative or action word links it to an object."""
        sentence_start = max(text.rfind(".", 0, start), text.rfind(",", 0, start)) + 1
        prev = re.findall(r"[a-z'-]+", text[sentence_start:start])
        if SCENERY_AFTER.match(text[end:end + 30]) and not (set(prev[-2:]) & LOCATIVE_WORDS):
            return True
        hedge = max((i for i, w in enumerate(prev[-6:]) if w in HEDGE_WORDS), default=None)
        if hedge is not None and not (set(prev[-6:][hedge + 1:]) & LOCATIVE_WORDS):
            return True
        return False

    # ---- main ---------------------------------------------------------------
    def parse(self, description: str, default_zone: str) -> list[Detection]:
        text = re.sub(r"^\s*frame\s*\d+\s*[:\-]\s*", "", description.strip(), flags=re.I).lower()
        text = text.replace("f-150", "f150").replace("f 150", "f150")
        # keep colour lists in one clause: "white, red, and blue trucks" -> "white/red/blue trucks"
        color_alt = "|".join(COLORS)
        text = re.sub(rf"\b({color_alt})((?:\s*,\s*(?:and\s+|or\s+)?(?:{color_alt}))+)\b",
                      lambda m: "/".join(re.findall(rf"{color_alt}", m.group(0))), text)
        text = re.sub(rf"\b({color_alt})\s+and\s+({color_alt})\b", r"\1/\2", text)
        # keep negated noun lists in one clause: "no cars, trucks or people" -> "no cars or trucks or people"
        text = re.sub(r"\b(no|without)\s+((?:[a-z]+\s*,\s*)+[a-z]+\s+(?:or|and|nor)\s+[a-z]+)",
                      lambda m: m.group(1) + " " + re.sub(r"\s*,\s*", " or ", m.group(2)), text)
        frame_zone = self.find_zone(text) or default_zone

        detections: list[Detection] = []
        prev: list[Detection] = []
        for clause in self._clauses(text):
            found = self._parse_clause(clause, frame_zone, text)
            if found:
                detections.extend(found)
                prev = found
                continue
            # orphan clause ("..., loitering near gate"): attach action/zone to previous objects
            action = self._first_action(clause)
            zone = self.find_zone(clause)
            for d in prev:
                if action and d.action is None:
                    d.action = action
                if zone and d.zone == frame_zone:
                    d.zone = zone
        return self._merge(detections)

    @staticmethod
    def _is_generic(d: Detection) -> bool:
        a = d.attributes
        if d.object_type == "vehicle":
            return not (a.get("color") or a.get("colors") or a.get("make") or a.get("model") or a.get("descriptor"))
        if d.object_type == "person":
            return not (a.get("clothing") or a.get("role"))
        return True

    def _merge(self, dets: list[Detection]) -> list[Detection]:
        """Long VLM descriptions mention the same group several times ("trucks ... the trucks ...").
        Merge a mention into an earlier one of the same kind/zone when either is generic;
        distinct specific objects (blue F150 vs red truck) stay separate."""
        out: list[Detection] = []
        for d in dets:
            kind = d.attributes.get("vehicle_type") if d.object_type == "vehicle" else d.label
            target = None
            for e in out:
                ekind = e.attributes.get("vehicle_type") if e.object_type == "vehicle" else e.label
                same_kind = ekind == kind or (d.object_type == "vehicle" and "vehicle" in (kind, ekind))
                if d.object_type == "person":
                    c1, c2 = e.attributes.get("clothing"), d.attributes.get("clothing")
                    if c1 and c2 and c1 != c2:  # two differently dressed people are two people
                        continue
                if e.object_type == d.object_type and e.zone == d.zone and same_kind and \
                        (self._is_generic(d) or self._is_generic(e) or e.label == d.label):
                    target = e
                    break
            if target is None:
                out.append(d)
                continue
            if d.object_type == "person" and d.attributes.get("_new") and not d.attributes.get("clothing"):
                # "a man and a woman": a second indefinite mention is another person, not a repeat
                target.count += d.count
                target.action = target.action or d.action
                continue
            if self._is_generic(target) and not self._is_generic(d):  # keep the more specific identity
                target.label, target.attributes = d.label, {**target.attributes, **d.attributes}
            else:
                for k, v in d.attributes.items():
                    target.attributes.setdefault(k, v)
            if target.attributes.get("vehicle_type") == "vehicle" and d.attributes.get("vehicle_type"):
                target.attributes["vehicle_type"] = d.attributes["vehicle_type"]
            target.count = max(target.count, d.count)
            target.action = target.action or d.action
        for d in out:
            d.attributes.pop("_new", None)
        return out

    def _clauses(self, text: str) -> list[str]:
        parts = re.split(r"[;.]|,\s*|\s+and\s+(?=(?:a|an|one|two|three|\d+)?\s*(?:[a-z]+\s){0,3}"
                         r"(?:person|people|man|woman|courier|van|car|truck|suv|dog|cat|deer|package))",
                         text)
        return [p.strip() for p in parts if p and p.strip()]

    def _first_action(self, clause: str, after: int = 0) -> str | None:
        hits = [(p, w) for p, w in _find_words(clause, [a for a, _ in ACTIONS]) if not _action_negated(clause, p)]
        canon = dict(ACTIONS)
        after_hits = [w for p, w in hits if p >= after]
        pool = after_hits or [w for _, w in hits]
        return canon[pool[0]] if pool else None

    @staticmethod
    def _count_before(clause: str, pos: int) -> int:
        """'two people', 'numerous white trucks', '3 cars' -> count (looks up to ~4 words back)."""
        before = clause[max(0, pos - 40):pos]
        best, best_at = 1, -1
        for word, n in NUMBER_WORDS.items():
            for m in re.finditer(rf"\b{word}\b", before):
                # nearest quantifier wins; skip articles that are far from the noun
                if n == 1 and len(before) - m.end() > 3:
                    continue
                if m.start() > best_at:
                    best, best_at = n, m.start()
        m = re.search(r"\b(\d+)\b(?!.*\d)", before)
        if m and m.start() > best_at:
            best = int(m.group(1))
        return best

    def _parse_clause(self, clause: str, frame_zone: str, full_text: str = "") -> list[Detection]:
        full_text = full_text or clause
        zone = self.find_zone(clause) or frame_zone
        out: list[Detection] = []

        # --- vehicles --------------------------------------------------------
        model_hits = [(p, w) for p, w in _find_words(clause, MODELS) if not _negated(clause, p)]
        make_hits = [(p, w) for p, w in _find_words(clause, MAKES) if not _negated(clause, p)]
        type_hits = [(p, w) for p, w in _find_words(clause, VEHICLE_TYPES) if not _negated(clause, p)]
        if model_hits or make_hits or type_hits:
            anchor = min(p for p, _ in (model_hits + make_hits + type_hits))
            model = model_hits[0][1] if model_hits else None
            make = MODELS[model][0] if model else (MAKES[make_hits[0][1]] if make_hits else None)
            # prefer a specific type over the generic word: "the vehicles include cars" -> car
            specific = [VEHICLE_TYPES[w] for _, w in type_hits if VEHICLE_TYPES[w] != "vehicle"]
            vtype = specific[0] if specific else (MODELS[model][1] if model else "vehicle")
            seg = clause[: anchor + 1]
            colors = [w for p, w in _find_words(seg, COLORS)]
            color = colors[-1] if colors else None
            multi = re.search(r"[a-z]+(?:/[a-z]+)+\s*$", clause[:anchor].rstrip()) is not None
            if multi:  # "white/red/blue trucks" -> a mixed group, not a blue one
                color = None
            if color == "gray":
                color = "grey"
            descriptor = next((d for d in VEHICLE_DESCRIPTORS if re.search(rf"\b{d}\b", clause)), None)
            parts = [color, make, model] if model else [color, make, descriptor, vtype]
            label = " ".join(p for p in parts if p)
            attrs = {"color": color, "make": make, "model": model, "vehicle_type": vtype}
            if len(set(specific)) > 1:  # "cars, SUVs, and trucks" in one clause
                attrs["vehicle_types"] = sorted(set(specific))
            if multi:
                attrs["colors"] = sorted(set(colors))
            if descriptor:
                attrs["descriptor"] = descriptor
            # plate/light cues are often in a separate clause ("..., headlights off")
            if re.search(r"\b(no|without)\s+(visible\s+)?(number\s+)?plates?\b", full_text):
                attrs["no_plates"] = True
            if re.search(r"headlights?\s+off|lights\s+off", full_text):
                attrs["lights_off"] = True
            count = self._count_before(clause, anchor)
            if count == 1 and type_hits and type_hits[0][1] in PLURAL_VEHICLE_FORMS:
                count = 2
            out.append(Detection("vehicle", label, zone, self._first_action(clause, anchor), attrs, count=count))

        # --- people ----------------------------------------------------------
        for pos, noun in _find_words(clause, PERSON_NOUNS):
            if _negated(clause, pos) or noun == "someone" and "no one" in clause:
                continue
            count = self._count_before(clause, pos)
            if noun in {"people", "persons", "men", "women", "individuals", "intruders", "children", "kids",
                        "drivers", "workers", "visitors", "teenagers"} and count == 1:
                count = 2
            attrs: dict = {}
            cm = CLOTHING_RE.search(clause, pos)
            if cm:
                attrs["clothing"] = cm.group(1).strip()
            if re.search(r"\bmask(ed)?\b|balaclava", clause):
                attrs["masked"] = True
            role = noun if noun in {"courier", "guard", "delivery person", "delivery driver", "driver",
                                    "postman", "technician", "officer", "worker", "visitor"} else None
            if role:
                attrs["role"] = role
            if re.search(r"\b(a|an|another|one|two|three|four|five|several|\d+)\s+(?:[a-z-]+\s+){0,2}$",
                         clause[max(0, pos - 30):pos]):
                attrs["_new"] = True  # indefinite mention introduces a new individual
            action = self._first_action(clause, pos)
            out.append(Detection("person", "person", zone, action, attrs, count=count))
            break  # one person-group per clause

        # --- animals / packages ---------------------------------------------
        for pos, noun in _find_words(clause, ANIMAL_NOUNS):
            if not _negated(clause, pos):
                out.append(Detection("animal", noun.rstrip("s") if noun != "animal" else noun, zone,
                                     self._first_action(clause, pos)))
                break
        for pos, noun in _find_words(clause, PACKAGE_NOUNS):
            if re.match(r"box\s+(trucks?|vans?)", clause[pos:]):
                continue  # "box truck" is a vehicle type, not a package
            if not _negated(clause, pos):
                out.append(Detection("package", "package", zone, None))
                break
        return out
