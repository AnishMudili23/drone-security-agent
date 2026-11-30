"""Tracking evaluation: does each real-world object keep one identity, and do different objects stay apart?

    python scripts/eval_tracking.py            # -> docs/EVAL_TRACKING.md (model-free, uses cached VLM/YOLO output)

Three test sets, all with hand-assigned ground-truth identities:

A. The simulated 24 h day: every detection mapped to the real object it describes (storyline table below).
B. A stress set of short sequences, one per known tracking risk (similar vehicles, reappearance,
   two people in one zone, reworded clothing, colour conflict, ...). Each case states what the
   tracker *should* do; a case the tracker gets wrong is reported, not removed.
C. Real footage: the person_walking_night clip (8 frames, one walker) replayed from the cached Qwen2.5-VL
   captions and YOLOv8n boxes, exactly as eval_vlm.py does.

Metrics (detection-level, per test set):
* ID switches - consecutive detections of the same true object that received different track ids.
* Fragmented objects - true objects split across >1 track id.
* False merges - extra true objects absorbed into a track that already belongs to another object.
* Identity consistency - share of detections whose track id is the majority id of their true object.
* IDF1 - F1 of the best one-to-one assignment between true objects and track ids (greedy by overlap).
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from drone_agent.config import PropertyConfig  # noqa: E402
from drone_agent.index import FrameIndex  # noqa: E402
from drone_agent.models import Frame, Telemetry  # noqa: E402
from drone_agent.pipeline import SecurityPipeline  # noqa: E402
from drone_agent.simulator import build_day_scenario  # noqa: E402

OUT = ROOT / "docs" / "EVAL_TRACKING.md"
DAY = datetime(2026, 11, 25)

# A. simulated day: (HH:MM, object_type) -> true object
DAY_TRUTH = {
    **{(t, "person"): "hoodie loiterer" for t in ("00:01", "00:03", "00:05", "00:07")},
    **{(t, "person"): "fence climber" for t in ("02:30", "02:31", "02:33")},
    **{(t, "vehicle"): "white camry (resident)" for t in ("06:45", "19:05", "19:07")},
    **{(t, "vehicle"): "white delivery van" for t in ("08:15", "08:19")},
    **{(t, "person"): "courier" for t in ("08:15", "08:17")},
    ("08:17", "package"): "package", ("10:10", "animal"): "dog",
    **{(t, "vehicle"): "blue ford f150" for t in ("11:58", "12:00", "13:10", "18:30", "18:32")},
    ("14:20", "vehicle"): "red honda civic",
    **{(t, "person"): "two visitors" for t in ("14:20", "14:25")},
    **{(t, "vehicle"): "black suv" for t in ("22:40", "22:44", "22:47")},
    ("23:50", "animal"): "deer",
}


def _tel(cfg, ts, zone):
    lat, lon = cfg.zone_coords(zone)
    return Telemetry(ts, lat, lon, 45, 85, 0, zone)


def run_sequence(cfg, steps):
    """steps: (HH:MM, zone, caption, [truth per detection in parser order], visual|None, source)."""
    p = SecurityPipeline(cfg, index=FrameIndex())
    pairs = []
    for i, (hhmm, zone, caption, truth, visual, source) in enumerate(steps, 1):
        h, m = map(int, hhmm.split(":"))
        ts = DAY.replace(hour=h, minute=m)
        r = p.process(Frame(i, ts, caption, _tel(cfg, ts, zone), source=source, visual=visual))
        dets = [d for d in r.detections if d.object_type in ("person", "vehicle")]
        if len(dets) != len(truth):
            raise SystemExit(f"stress case setup error at {hhmm}: parser gave {len(dets)} detections, "
                             f"truth lists {len(truth)}: {[d.label for d in dets]}")
        pairs += [(t, d.entity_id) for t, d in zip(truth, dets)]
    run_sequence.links = [f"{t.entity_id}->{t.possible_match['entity_id']}" for t in p.tracker.tracks.values()
                          if t.possible_match]  # soft re-ID links of the last run (never merged)
    return pairs


def metrics(pairs):
    """pairs: (true object, predicted track id) in time order."""
    by_true = defaultdict(list)
    for t, pid in pairs:
        by_true[t].append(pid)
    switches = sum(sum(1 for a, b in zip(ids, ids[1:]) if a != b) for ids in by_true.values())
    fragmented = sum(1 for ids in by_true.values() if len(set(ids)) > 1)
    owners = defaultdict(set)
    for t, pid in pairs:
        owners[pid].add(t)
    false_merges = sum(len(ts) - 1 for ts in owners.values())
    consistent = sum(Counter(ids).most_common(1)[0][1] for ids in by_true.values())
    # IDF1: greedy one-to-one matching on overlap counts
    overlap = Counter(pairs)
    used_t, used_p, idtp = set(), set(), 0
    for (t, pid), n in overlap.most_common():
        if t not in used_t and pid not in used_p:
            used_t.add(t), used_p.add(pid)
            idtp += n
    n = len(pairs)
    idf1 = 2 * idtp / (2 * n) if n else 0.0  # every detection has exactly one truth and one prediction
    return {"detections": n, "true_objects": len(by_true), "tracks": len(owners), "id_switches": switches,
            "fragmented": fragmented, "false_merges": false_merges,
            "consistency": consistent / n if n else 0.0, "idf1": idf1}


# B. stress cases: (name, risk, expectation, steps)
APP_A, APP_B = [1.0] + [0.0] * 15, [0.0] * 15 + [1.0]  # clearly different looks (cosine 0)


def _vis(app):
    return {"objects": [{"cls": "vehicle", "conf": 0.9, "box": [0, 0, 10, 10], "both": app}], "counts": {"vehicle": 1}}


STRESS = [
    ("similar vehicles, appearance available", "two white vans with the same caption but different looks",
     "2 tracks",
     [("09:00", "main_gate", "White van stopped at main gate", ["van A"], _vis(APP_A), "vlm"),
      ("09:02", "main_gate", "White van stopped at main gate", ["van B"], _vis(APP_B), "vlm"),
      ("09:04", "main_gate", "White van stopped at main gate", ["van A"], _vis(APP_A), "vlm")]),
    ("similar vehicles, captions only", "same as above with no detector box (simulated / top-down frame)",
     "2 tracks (known limit: text alone cannot tell them apart)",
     [("09:00", "main_gate", "White van stopped at main gate", ["van A"], None, "simulated"),
      ("09:02", "main_gate", "White van stopped at main gate", ["van B"], None, "simulated")]),
    ("same model, different colour", "red vs blue Honda Civic", "2 tracks",
     [("10:00", "main_gate", "Red Honda Civic entering through main gate", ["red civic"], None, "simulated"),
      ("10:05", "main_gate", "Blue Honda Civic entering through main gate", ["blue civic"], None, "simulated"),
      ("10:10", "garage", "Red Honda Civic parked at garage", ["red civic"], None, "simulated")]),
    ("vehicle returns hours later", "specific label re-enters after 5 h", "1 track, 2 entries",
     [("08:00", "main_gate", "Blue Ford F150 pickup truck entering through main gate", ["f150"], None, "simulated"),
      ("13:00", "main_gate", "Blue Ford F150 pickup truck entering through main gate", ["f150"], None, "simulated")]),
    ("person reappears after a short gap", "walker out of view for 6 min, same clothes", "1 track",
     [("00:01", "main_gate", "Person in dark hoodie standing at main gate", ["walker"], None, "simulated"),
      ("00:07", "main_gate", "Person in dark hoodie standing at main gate", ["walker"], None, "simulated")]),
    ("person reappears after a long gap", "same person back after 40 min", "1 track (known limit: no face "
     "re-ID, people are matched within 10 min)",
     [("00:01", "main_gate", "Person in dark hoodie standing at main gate", ["walker"], None, "simulated"),
      ("00:41", "main_gate", "Person in dark hoodie standing at main gate", ["walker"], None, "simulated")]),
    ("no soft link on vague clothing", "a different person in 'dark clothing' 40 min later (a link would be a guess)",
     "2 tracks, no soft link",
     [("00:01", "main_gate", "Person in dark clothing standing at main gate", ["first"], None, "simulated"),
      ("00:41", "main_gate", "Person in dark clothing standing at main gate", ["second"], None, "simulated")]),
    ("two people, one zone, different clothes", "consecutive frames, red jacket then blue jacket", "2 tracks",
     [("01:00", "backyard", "Person in red jacket standing in backyard", ["red"], None, "simulated"),
      ("01:02", "backyard", "Person in blue jacket standing in backyard", ["blue"], None, "simulated")]),
    ("two people in the same frame", "man in grey hoodie and woman in white coat", "2 tracks",
     [("01:00", "main_gate", "Man in grey hoodie and a woman in white coat standing at main gate",
       ["man", "woman"], None, "simulated"),
      ("01:02", "main_gate", "Man in grey hoodie and a woman in white coat standing at main gate",
       ["man", "woman"], None, "simulated")]),
    ("reworded clothing", "VLM wording drifts: dark coat / dark jacket / jacket", "1 track",
     [("23:40", "main_gate", "A person wearing a dark coat walking near the gate", ["walker"], None, "vlm"),
      ("23:41", "main_gate", "A person wearing a dark jacket walking near the gate", ["walker"], None, "vlm"),
      ("23:42", "main_gate", "A person wearing a jacket walking near the gate", ["walker"], None, "vlm")]),
    ("person crosses adjacent zones", "fence -> backyard within 3 min", "1 track",
     [("02:30", "perimeter_fence", "Person climbing perimeter fence", ["climber"], None, "simulated"),
      ("02:31", "backyard", "Person crouching near backyard shed", ["climber"], None, "simulated"),
      ("02:33", "backyard", "Person running from backyard shed", ["climber"], None, "simulated")]),
]


def stress_results(cfg):
    out = []
    for name, risk, expect, steps in STRESS:
        pairs = run_sequence(cfg, steps)
        m = metrics(pairs)
        m["links"] = list(run_sequence.links)
        passed = m["id_switches"] == 0 and m["false_merges"] == 0
        out.append((name, risk, expect, m, passed))
    return out


def day_pairs(cfg):
    p = SecurityPipeline(cfg, index=FrameIndex())
    pairs = []
    for f in build_day_scenario(cfg):
        r = p.process(f)
        for d in r.detections:
            key = (f"{f.timestamp:%H:%M}", d.object_type)
            if d.object_type in ("person", "vehicle"):
                if key not in DAY_TRUTH:
                    raise SystemExit(f"day ground truth missing for {key}: {d.label}")
                pairs.append((DAY_TRUTH[key], d.entity_id))
    return pairs


def real_walker_pairs(cfg):
    labels = json.loads((ROOT / "data/eval/labels.json").read_text(encoding="utf-8"))["labels"]
    preds = json.loads((ROOT / "data/eval/vlm_predictions.json").read_text(encoding="utf-8"))
    det_path = ROOT / "data/eval/detector_predictions.json"
    dets = json.loads(det_path.read_text(encoding="utf-8")) if det_path.exists() else {}
    p = SecurityPipeline(cfg, index=FrameIndex())
    t = DAY.replace(hour=23, minute=30)
    pairs, rows = [], []
    for i, lab in enumerate(x for x in labels if x["clip"] == "person_walking_night"):
        ts = t + timedelta(seconds=4 * i)
        r = p.process(Frame(i + 1, ts, preds[lab["frame"]]["caption"], _tel(cfg, ts, lab["zone"]), lab["frame"],
                            "vlm", visual=dets.get(lab["frame"])))
        people = [d for d in r.detections if d.object_type == "person"]
        rows.append((Path(lab["frame"]).name, ", ".join(f"{d.entity_id} ({d.attributes.get('clothing') or '-'})"
                                                         for d in people) or "missed"))
        pairs += [("walker", d.entity_id) for d in people]
    return pairs, rows, len(p.rules._last_fired)


def main():
    cfg = PropertyConfig.load()
    day = metrics(day_pairs(cfg))
    stress = stress_results(cfg)
    walker_pairs, walker_rows, _ = real_walker_pairs(cfg)
    walker = metrics(walker_pairs)

    def row(name, m):
        return (f"| {name} | {m['detections']} | {m['true_objects']} | {m['tracks']} | {m['id_switches']} | "
                f"{m['fragmented']} | {m['false_merges']} | {m['consistency']:.2f} | {m['idf1']:.2f} |")

    passed = sum(1 for *_, ok in stress if ok)
    lines = [
        "# Tracking evaluation", "",
        "Generated by `python scripts/eval_tracking.py` (model-free: real-footage rows replay cached Qwen2.5-VL "
        "captions and YOLOv8n boxes). Ground-truth identities are hand-assigned in the script.", "",
        "## Summary", "",
        "| Test set | Detections | True objects | Tracks | ID switches | Fragmented | False merges | "
        "Consistency | IDF1 |",
        "|---|---|---|---|---|---|---|---|---|",
        row("A. Simulated 24 h day", day),
        row("C. Real clip: person_walking_night (VLM + YOLO)", walker), "",
        f"**B. Stress set: {passed}/{len(stress)} cases correct** (no ID switch and no false merge).", "",
        "## B. Stress cases", "",
        "| Case | Risk | Expected | Tracks | ID switches | False merges | Soft link | Result |", "|---|---|---|---|---|---|---|---|",
    ]
    for name, risk, expect, m, ok in stress:
        lines.append(f"| {name} | {risk} | {expect} | {m['tracks']} | {m['id_switches']} | {m['false_merges']} | "
                     f"{', '.join(m['links']) or '-'} | {'correct' if ok else '**wrong**'} |")
    lines += ["", "## C. Real clip, frame by frame", "", "| Frame | Person track (clothing as parsed) |", "|---|---|"]
    lines += [f"| {f} | {t} |" for f, t in walker_rows]
    failed = [(n, e) for n, _, e, _, ok in stress if not ok]
    linked_fail = [n for n, _, _, m, ok in stress if not ok and m["links"]]
    lines += ["", "## Reading the results", ""]
    if failed:
        lines.append("Cases the tracker gets wrong, kept visible on purpose:")
        lines += [f"* **{n}** - expected {e}." for n, e in failed]
        lines.append("")
    if linked_fail:
        lines += ["Mitigation for " + ", ".join(f"*{n}*" for n in linked_fail) + ": the returning person still gets a new "
                  "id (so the hard metrics above are unchanged), but the tracker now adds a **soft link** (\"possibly the "
                  "same person as P001\") when both sightings have the same *specific* clothing (a colour and a garment) in "
                  "the same or an adjacent zone within 3 hours. The tracking agent, explanations and Q&A report the link; "
                  "rules and alerts ignore it. A hard merge was rejected: two different people in \"dark clothing\" would "
                  "become one.", ""]
    lines += [
        "* Identity comes from attributes (colour, make, model, clothing), zone adjacency and time, plus a YOLO "
        "appearance descriptor when exactly one box pairs with one VLM object. There is no face or plate "
        "recognition, by design (privacy, and a 3B VLM is told not to guess plates).",
        "* ByteTrack was considered and not adopted (docs/AUDIT.md §5): it links boxes by IoU between consecutive "
        "video frames, while patrol frames are minutes apart, the camera moves and YOLO barely sees top-down cars.",
        f"* Real clip: {walker['fragmented']} fragmented object. In the last frame the VLM contradicts itself on "
        "clothing colour (\"dark coat\" in frames 2-6, \"light-colored jacket\" in frame 8). The tracker treats a "
        "real colour conflict as two people, which is the safe side for a security system (an extra alert rather "
        "than a merged intruder). Frame 1 is a VLM miss recovered by the YOLO detector-only person.",
    ]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
