# Retrieval / RAG evaluation

Generated 2026-11-26 09:57 by `python scripts/eval_retrieval.py`. Corpus: the simulated day (153 frames). Ground truth: the scripted storyline, so every relevant frame is known exactly. K = 5.

Queries are deliberately worded **without** the caption's keywords. For example, 'boundary wall' should find 'perimeter fence', and 'parcel' should find 'package'.

## Retrieval quality

Frames are indexed with their caption, detections, the text of any alert they raised, and a day/night tag (no hand-picked keywords).

| System | dev R@5 | dev MRR | **held-out R@5** | **held-out MRR** | mean P@5 (all) | latency |
|---|---|---|---|---|---|---|
| keyword (SQLite FTS5) | 0.42 | 0.44 | **0.87** | **0.72** | 0.25 | 0.2 ms |
| semantic (MiniLM, Chroma) | 0.81 | 0.82 | **1.00** | **1.00** | 0.40 | 213.6 ms |
| semantic (hash bag-of-words) | 0.20 | 0.29 | **0.50** | **0.47** | 0.12 | 1.4 ms |
| hybrid (FTS5 + MiniLM, RRF) | 0.75 | 0.85 | **0.93** | **1.00** | 0.35 | 204.3 ms |

P@5 is capped when a query has fewer than 5 relevant frames (2 relevant → max P@5 = 0.40). Recall@5 and MRR are the more meaningful columns here.

## Recall@5 per query

| Query | keyword (SQLite FTS5) | semantic (MiniLM, Chroma) | semantic (hash bag-of-words) | hybrid (FTS5 + MiniLM, RRF) |
|---|---|---|---|---|
| someone trying to break in over the boundary wall | 0.00 | 0.33 | 0.00 | 0.33 |
| a parcel being delivered | 0.00 | 1.00 | 0.00 | 1.00 |
| suspicious car waiting outside the gate at night | 0.33 | 0.67 | 0.33 | 0.67 |
| animals on the property | 0.00 | 1.00 | 0.00 | 1.00 |
| the blue pickup arriving | 1.00 | 1.00 | 1.00 | 1.00 |
| a man hanging around the front entrance at midnight | 0.50 | 1.00 | 0.25 | 0.50 |
| visitors going into the warehouse | 0.50 | 0.50 | 0.00 | 0.50 |
| the resident's white car | 1.00 | 1.00 | 0.00 | 1.00 |
| held-out: intruder in the back garden | 0.33 | 1.00 | 0.00 | 0.67 |
| held-out: courier at the front door | 1.00 | 1.00 | 0.50 | 1.00 |
| held-out: a car with no number plates | 1.00 | 1.00 | 1.00 | 1.00 |
| held-out: wildlife near the boundary | 1.00 | 1.00 | 0.00 | 1.00 |
| held-out: drone running low on power | 1.00 | 1.00 | 1.00 | 1.00 |

## Agent answers (grounded Q&A)

| Agent | Fact questions correct | 'No evidence' questions answered honestly |
|---|---|---|
| offline router | 4/4 | 3/3 |

| Agent | Question | OK | Answer (truncated) |
|---|---|---|---|
| offline router | How many times did the blue Ford F150 enter today? | ✅ | Blue Ford F150 (V003) entered 2 time(s) today: 11:58, 18:30. |
| offline router | What happened between 22:00 and 23:00? | ✅ | Black SUV idling at main gate, 22:40. · Black SUV idling at main gate, 22:44. · Black SUV exiting via main gate, 22:47. · Aler |
| offline router | Show all truck events | ✅ | Blue Ford F150 entering via main gate, 11:58. · Blue Ford F150 spotted at garage, 12:00. · Blue Ford F150 exiting via main g |
| offline router | Anything suspicious after midnight? | ✅ | Alerts: · 00:01 / high / Person loitering at main gate, 00:01. · 02:30 / critical / Possible intrusion: person climbing peri |
| offline router | Was there a motorcycle on the property? | ✅ | No evidence in the patrol record of motorcycle. (153 frames checked.) |
| offline router | Did a bus come to the gate? | ✅ | No evidence in the patrol record of bus. (153 frames checked.) |
| offline router | Were there any cats? | ✅ | I found no frames that match that question closely enough to answer it from evidence. |

## Takeaways

* I used the dev queries to choose the design (enrichment + hybrid). The held-out queries were written before measuring it, so they are the fairer estimate. Both sets are tiny (8 + 5 queries over one simulated day). This checks the method; it is not a benchmark.
* Keyword search (FTS5) fails on paraphrases ('boundary wall' ≠ 'fence'). That gap is why the index pairs it with dense embeddings.
* **Enrichment helped.** Indexing each frame with the text of the alert it raised and a day/night tag lifted MiniLM dev Recall@5 from 0.69 (caption-only, measured first) to 0.81.
* **Hybrid did not win here.** RRF fusion scored slightly below pure dense search, because these queries are all paraphrases and keyword ranking mostly adds noise. Hybrid should help exact-term queries (plate numbers, entity ids, model names), which this set barely covers. So the agent's semantic tool uses dense search, and `hybrid_search()` stays available. It is a measured negative result, not a claim.
* **Remaining miss:** 'break in over the boundary wall' only finds the climbing frame (R@5 = 0.33). The follow-up frames ('crouching near backyard shed') are linked to it only through entity memory, which `get_entity_history` covers.
* Exact questions (counts, time windows, 'all truck events') are answered from **structured SQL**, not from vector search. Retrieval is chosen per question type, not one-size-fits-all.
* 'No evidence' questions check that the agent refuses to invent an answer. Semantic results below a cosine score of 0.30 count as no evidence.
