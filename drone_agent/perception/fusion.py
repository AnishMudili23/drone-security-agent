"""Fuse VLM-derived detections with the object detector's second opinion.

Policy (chosen from the measurements in docs/EVAL_VLM.md):

| VLM says | Detector says | Result |
|---|---|---|
| person/vehicle | same class present | `verified=True`, confidence 0.95 -> alerts need no temporal wait |
| person/vehicle | nothing | `verified=False`, confidence 0.5 -> kept (YOLO is blind to top-down cars), but non-critical alerts wait for a 2nd sighting and the incident team treats it as low confidence |
| nothing | person (conf >= 0.5) | add a detector-only person (`source=detector`) -> fixes VLM misses like a half-visible silhouette |
| nothing | vehicles only | not added (COCO vehicle boxes on aerial clutter are noisy; vehicles rarely need urgent action) |

Appearance: for a single-object detection, attach the descriptor of the best-matching detector box so
the tracker can split look-alike labels (see tracker.py, docs/EVAL_REID.md).
"""
from __future__ import annotations

from ..models import Detection

DETECTOR_PERSON_MIN_CONF = 0.5


def fuse(dets: list[Detection], visual: dict | None, zone: str) -> list[Detection]:
    if not visual:
        return dets
    objs = visual.get("objects", [])
    by_cls: dict[str, list[dict]] = {}
    for o in objs:
        by_cls.setdefault(o["cls"], []).append(o)
    for d in dets:
        if d.object_type not in ("person", "vehicle"):
            continue
        seen = sorted(by_cls.get(d.object_type, []), key=lambda o: -o["conf"])
        d.attributes["verified"] = bool(seen)
        d.attributes["detector_count"] = len(seen)
        d.confidence = 0.95 if seen else 0.5
        # Appearance only when the pairing is unambiguous: one VLM object and one detector box of this class.
        # With two boxes, the most confident one may be a different car, which would split or merge identities.
        same_cls = [e for e in dets if e.object_type == d.object_type]
        if len(seen) == 1 and len(same_cls) == 1 and d.count == 1 and "both" in seen[0]:
            d.attributes["appearance"] = seen[0]["both"]
    if not any(d.object_type == "person" for d in dets):
        people = [o for o in by_cls.get("person", []) if o["conf"] >= DETECTOR_PERSON_MIN_CONF]
        if people:
            best = max(people, key=lambda o: o["conf"])
            attrs = {"verified": True, "source": "detector", "detector_count": len(people)}
            if len(people) == 1 and "both" in best:
                attrs["appearance"] = best["both"]
            dets.append(Detection("person", "person", zone, None, attrs, count=len(people),
                                  confidence=round(best["conf"], 2)))
    return dets
