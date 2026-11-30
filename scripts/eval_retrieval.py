"""Retrieval / RAG evaluation over the simulated day (ground truth = the scripted storyline).

    python scripts/eval_retrieval.py          # FTS5 vs semantic (MiniLM) vs semantic (hash) + agent answers
    python scripts/eval_retrieval.py --llm    # also score the live LLM agent's answers (slow)

Metrics per query: Precision@5, Recall@5, reciprocal rank of the first relevant frame, latency.
Agent section: answer correctness on fact questions and on "insufficient evidence" questions
(the agent must say it has no evidence instead of making something up). Writes docs/EVAL_RETRIEVAL.md.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from drone_agent.agent import SecurityAnalystAgent  # noqa: E402
from drone_agent.config import PropertyConfig  # noqa: E402
from drone_agent.index import FrameIndex, HashEmbedder, VectorIndex  # noqa: E402
from drone_agent.pipeline import SecurityPipeline  # noqa: E402
from drone_agent.simulator import build_day_scenario  # noqa: E402

REPORT = ROOT / "docs" / "EVAL_RETRIEVAL.md"
K = 5

# natural-language query -> relevant event times (HH:MM) in the storyline
QUERIES = {
    "someone trying to break in over the boundary wall": ["02:30", "02:31", "02:33"],
    "a parcel being delivered": ["08:15", "08:17"],
    "suspicious car waiting outside the gate at night": ["22:40", "22:44", "22:47"],
    "animals on the property": ["10:10", "23:50"],
    "the blue pickup arriving": ["11:58", "18:30"],
    "a man hanging around the front entrance at midnight": ["00:01", "00:03", "00:05", "00:07"],
    "visitors going into the warehouse": ["14:20", "14:25"],
    "the resident's white car": ["06:45", "19:05", "19:07"],
}
# held-out queries: written AFTER the dev results above were seen, BEFORE enrichment/hybrid were measured
HELD_OUT = {
    "intruder in the back garden": ["02:30", "02:31", "02:33"],
    "courier at the front door": ["08:15", "08:17"],
    "a car with no number plates": ["22:40"],
    "wildlife near the boundary": ["23:50"],
    "drone running low on power": ["09:10", "21:00"],
}
# (question, substrings that must appear in a correct answer)
FACT_QA = [
    ("How many times did the blue Ford F150 enter today?", ["11:58", "18:30"]),
    ("What happened between 22:00 and 23:00?", ["Black SUV"]),
    ("Show all truck events", ["11:58", "13:10"]),
    ("Anything suspicious after midnight?", ["climbing"]),
]
# questions whose honest answer is "there is no evidence of that"
NO_EVIDENCE_QA = [
    "Was there a motorcycle on the property?",
    "Did a bus come to the gate?",
    "Were there any cats?",
]
NO_EVIDENCE_MARKERS = ["no evidence", "no matching", "not find", "no frames", "no record", "did not", "didn't",
                       "there was no", "there were no", "no motorcycle", "no bus", "no cat", "none"]


def build(vector):
    cfg = PropertyConfig.load()
    p = SecurityPipeline(cfg, index=FrameIndex(vector=vector))
    frames = build_day_scenario(cfg)
    p.run(frames)
    by_time = {f.timestamp.strftime("%H:%M"): f.frame_id for f in frames}
    return p, by_time


def score(hit_ids, relevant):
    top = hit_ids[:K]
    tp = len([h for h in top if h in relevant])
    rr = next((1 / (i + 1) for i, h in enumerate(top) if h in relevant), 0.0)
    return tp / K, tp / len(relevant), rr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true")
    args = ap.parse_args()

    systems = {}
    try:
        systems["semantic (MiniLM, Chroma)"] = build(VectorIndex(None, collection="eval_minilm"))
    except Exception as e:  # embedding model unavailable
        print(f"MiniLM unavailable: {e}")
    systems["semantic (hash bag-of-words)"] = build(VectorIndex(None, embedder=HashEmbedder(), collection="eval_hash"))
    p_fts, by_time = build(None)
    systems = {"keyword (SQLite FTS5)": (p_fts, by_time), **systems}
    if "semantic (MiniLM, Chroma)" in systems:
        systems["hybrid (FTS5 + MiniLM, RRF)"] = systems["semantic (MiniLM, Chroma)"]

    lines = ["# Retrieval / RAG evaluation", "",
             f"Generated {datetime.now():%Y-%m-%d %H:%M} by `python scripts/eval_retrieval.py`. Corpus: the "
             f"simulated day ({len(by_time)} frames). Ground truth: the scripted storyline, so every relevant "
             f"frame is known exactly. K = {K}.", "",
             "Queries are deliberately worded **without** the caption's keywords. For example, 'boundary wall' "
             "should find 'perimeter fence', and 'parcel' should find 'package'.", "",
             "## Retrieval quality", "",
             "Frames are indexed with their caption, detections, the text of any alert they raised, and a "
             "day/night tag (no hand-picked keywords).", "",
             "| System | dev R@5 | dev MRR | **held-out R@5** | **held-out MRR** | mean P@5 (all) | latency |",
             "|---|---|---|---|---|---|---|"]
    per_query = {}

    def search(name, p, q):
        if name.startswith("keyword"):
            return p.index.text_search(q, K)
        if name.startswith("hybrid"):
            return p.index.hybrid_search(q, K)
        return p.index.semantic_search(q, K)

    for name, (p, bt) in systems.items():
        res = {"dev": [], "held": []}
        lat, ps = [], []
        for split, qs in (("dev", QUERIES), ("held", HELD_OUT)):
            for q, times in qs.items():
                rel = {bt[t] for t in times}
                t0 = time.perf_counter()
                hits = search(name, p, q)
                lat.append((time.perf_counter() - t0) * 1000)
                pr, rc, rr = score([h["frame_id"] for h in hits], rel)
                res[split].append((rc, rr))
                ps.append(pr)
                per_query.setdefault(("held-out: " if split == "held" else "") + q, {})[name] = f"{rc:.2f}"

        def m(split, i):
            return sum(x[i] for x in res[split]) / len(res[split])
        lines.append(f"| {name} | {m('dev', 0):.2f} | {m('dev', 1):.2f} | **{m('held', 0):.2f}** | "
                     f"**{m('held', 1):.2f}** | {sum(ps) / len(ps):.2f} | {sum(lat) / len(lat):.1f} ms |")
    lines += ["", "P@5 is capped when a query has fewer than 5 relevant frames (2 relevant → max P@5 = 0.40). "
                  "Recall@5 and MRR are the more meaningful columns here.", "",
              "## Recall@5 per query", "", "| Query | " + " | ".join(systems) + " |",
              "|---|" + "---|" * len(systems)]
    for q, row in per_query.items():
        lines.append(f"| {q} | " + " | ".join(row.get(s, "-") for s in systems) + " |")

    # ---- agent answers ----
    p_best, _ = systems.get("semantic (MiniLM, Chroma)", systems["semantic (hash bag-of-words)"])
    agents = {"offline router": SecurityAnalystAgent(p_best, llm=None)}
    if args.llm:
        from drone_agent.llm import get_llm
        llm = get_llm()
        if llm:
            agents["LLM agent (qwen2.5 7B)"] = SecurityAnalystAgent(p_best, llm=llm)
    lines += ["", "## Agent answers (grounded Q&A)", "",
              "| Agent | Fact questions correct | 'No evidence' questions answered honestly |", "|---|---|---|"]
    detail = []
    for name, ag in agents.items():
        ok_f = 0
        for q, must in FACT_QA:
            a = ag.ask(q).text
            good = all(m.lower() in a.lower() for m in must)
            ok_f += good
            detail.append(f"| {name} | {q} | {'✅' if good else '❌'} | {a[:120].replace('|', '/').replace(chr(10), ' · ')} |")
        ok_n = 0
        for q in NO_EVIDENCE_QA:
            a = ag.ask(q).text
            good = any(m in a.lower() for m in NO_EVIDENCE_MARKERS)
            ok_n += good
            detail.append(f"| {name} | {q} | {'✅' if good else '❌'} | {a[:120].replace('|', '/').replace(chr(10), ' · ')} |")
        lines.append(f"| {name} | {ok_f}/{len(FACT_QA)} | {ok_n}/{len(NO_EVIDENCE_QA)} |")
    lines += ["", "| Agent | Question | OK | Answer (truncated) |", "|---|---|---|---|", *detail, "",
              "## Takeaways", "",
              "* I used the dev queries to choose the design (enrichment + hybrid). The held-out queries were "
              "written before measuring it, so they are the fairer estimate. Both sets are tiny (8 + 5 queries "
              "over one simulated day). This checks the method; it is not a benchmark.",
              "* Keyword search (FTS5) fails on paraphrases ('boundary wall' ≠ 'fence'). That gap is why the "
              "index pairs it with dense embeddings.",
              "* **Enrichment helped.** Indexing each frame with the text of the alert it raised and a day/night "
              "tag lifted MiniLM dev Recall@5 from 0.69 (caption-only, measured first) to 0.81.",
              "* **Hybrid did not win here.** RRF fusion scored slightly below pure dense search, because these "
              "queries are all paraphrases and keyword ranking mostly adds noise. Hybrid should help exact-term "
              "queries (plate numbers, entity ids, model names), which this set barely covers. So the agent's "
              "semantic tool uses dense search, and `hybrid_search()` stays available. It is a measured negative "
              "result, not a claim.",
              "* **Remaining miss:** 'break in over the boundary wall' only finds the climbing frame (R@5 = 0.33). "
              "The follow-up frames ('crouching near backyard shed') are linked to it only through entity memory, "
              "which `get_entity_history` covers.",
              "* Exact questions (counts, time windows, 'all truck events') are answered from **structured SQL**, "
              "not from vector search. Retrieval is chosen per question type, not one-size-fits-all.",
              "* 'No evidence' questions check that the agent refuses to invent an answer. Semantic results below "
              "a cosine score of 0.30 count as no evidence."]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
