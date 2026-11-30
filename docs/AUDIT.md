# Source-code audit (Phase 1)

Date: 26 Nov 2026. Baseline: commit `7b8d09a` plus the uncommitted walker fix and durable approvals
(117 passed, 2 skipped). Method: read every module in `drone_agent/`, then confirm each suspected bug
with a probe script that runs the real code (no models needed). A finding is listed as a bug only if a probe
reproduced it. The fixes and their regression tests are in Phase 2 (each pinned by a regression test).

**Status: all 11 bugs fixed.** Regression tests: `tests/test_audit_fixes.py` (named `test_b3_…` to
`test_b11_…`), B1 in `tests/test_agentic.py` (`test_b1_preflight_…`), and B2 in `tests/test_multi_agent.py`
(`test_single_vlm_frame_saying_loitering_raises_no_alert`). The partial and missing items in §3–4 were
built in Phases 3–6 (parallel gather, telemetry agent, plan check, explanations, incident memory,
reports, dashboard, tracking evaluation).

## 1. What works (verified)

| Area | Evidence |
|---|---|
| Caption parser (negation, counts, scenery filter, plurals) | 30+ parser tests built on real VLM wording |
| Rule engine: deterministic, supersession, cooldown | Simulated day gives the same 9 alerts every run; works with the LLM offline |
| VLM + YOLO fusion ("silence never deletes") | EVAL_VLM: fused person F1 1.00, 0/24 night false alerts |
| Incident graph: supervisor, safety veto, human interrupt | Tests for approve, reject, veto at low battery, link-failure retry |
| Durable approvals (SqliteSaver + incident store) | Resume after restart tested at responder, API and Docker level |
| Indexing: SQLite + FTS5 + Chroma | EVAL_RETRIEVAL; 100k-frame benchmark |
| Fallbacks when a dependency is missing | LLM down → keyword router; no chromadb → FTS; no checkpointer → in-memory |
| Deciding an incident twice | API returns 409; at graph level a second resume makes no new drone calls (probe P8) |

## 2. Bugs (confirmed by probe), in priority order

| # | Sev | Where | Bug (probe result) | Fix |
|---|---|---|---|---|
| B1 | High | `multi_agent.py` supervisor → executor | **Safety is not re-checked after approval.** Approval can come hours later (approvals are durable). Probe P6: battery fell to 26% while waiting → approve → executor tried `fly_to`. Only the drone API's own precondition stopped it. | Pre-flight safety check after approval. A failed check sends a ground response (guard + notify) instead of the flight. |
| B2 | High | `rules.py` `rule_loitering` | **A HIGH alert from one unverified VLM frame.** Probe P5: "a person loitering near the main gate", detector saw nobody → LOITERING (high) at once. Other non-critical person rules wait for a 2nd sighting. | Apply the same `_unconfirmed` guard to the keyword path. Dwell-based loitering already needs ≥2 sightings. |
| B3 | High | `agent.py` tools | **One bad tool argument kills the LLM run.** `get_alerts(min_severity="urgent")` raises → the whole agent run aborts → silent fallback to the keyword router. The LLM never sees the error, so it can't retry. | Tools return `"Tool error: …"` text, so the model can correct itself. |
| B4 | Med | `agent.py` `_fallback` | **Wrong vehicle answered.** Probe P7: "How many times did the blue truck enter?" → "Blue Toyota Camry entered 1 time". The first label sharing any word ("blue") wins, and "truck" is ignored. | Score candidates on colour, make/model and vehicle type, including synonyms. On a tie, answer with all candidates. |
| B5 | Med | `index.py` `parse_time_arg` | **Windows across midnight return nothing.** Probe P4: events at 23:50 and 00:20, query 23:00–01:00 → 0 rows, 0 alerts. | When end < start, move the end to the next day. |
| B6 | Med | `tracker.py:335` | **Appearance vector copied into `Track.attributes`.** Probe P1: track attributes contain `appearance` (a 500+ float vector). It inflates memory and every place that prints attributes. | Remove the vector before the attributes are copied. |
| B7 | Med | `perception/fusion.py` | **Appearance taken from the wrong box.** Probe P2: one VLM vehicle, two detector boxes → the descriptor of the most confident box is attached, which may be a different car. That can split or merge identities. | Attach appearance only when exactly one VLM object and one detector box of that class are present. |
| B8 | Med | `context.py` `all_segments` | **Hour summary frozen.** Probe P3: after any `build()` call mid-hour, frames that arrive later in that hour are missing from the timeline the agent reads. | Always render the open segment fresh, never cache it. |
| B9 | Low | `api.py` `decide` | Status check happens outside the lock: two simultaneous approvals can both pass the check. | Check inside the lock. |
| B10 | Low | `api.py` `/alerts` | An invalid `min_severity` gives a 500 error. | Return 422. |
| B11 | Low | `agent.py` `get_drone_status` | Reports the last telemetry frame, not the live drone. After an approved mission the agent states the old battery and position. | Use the drone API when one is attached. |

## 3. Partially implemented

| Area | Gap |
|---|---|
| Explainability | Nothing can answer *"why was this classified suspicious?"*. Alerts store only a message: no rule inputs (dwell vs threshold, night window, restricted schedule, detector agreement) and no evidence frames. |
| Incident memory | Incident outcomes (approved, rejected, vetoed, executed) live in the responder and API only. The Q&A agent can't answer "did the drone respond to the fence intrusion?". |
| Telemetry reasoning | Safety checks battery, link and geofence *now*. It doesn't reason about distance to the incident, round-trip battery for the *whole plan*, or the altitude ceiling of the planned actions. |
| Summaries | One-sentence summary plus an hourly timeline exist. There's no daily, incident, vehicle or suspicious-activity report. |
| Dashboard | 4 tabs (live feed, incidents, index, chat). No overview, telemetry, object table, agent timeline or reports view. |

## 4. Missing compared with the JD / plan

| Item | Status |
|---|---|
| Tracking evaluation (ID switches, false merges, fragmentation) | Missing. EVAL_REID covers only the appearance threshold. |
| Parallel agent collaboration | Perception, tracking and analyst run one after another, even though the first two are independent. |

## 5. Decisions taken during the audit

* **ByteTrack: not adopted.** ByteTrack associates detector boxes by IoU between consecutive frames at video
  frame rates. Here frames are minutes apart on patrol, or ~5–10 s apart when the VLM is in the loop. The
  camera moves, and YOLO barely sees top-down cars (EVAL_VLM). Box IoU has nothing to link. Identity has to
  come from attributes (colour, make, model, clothing), zone and time, plus appearance where a box exists.
  That is what the tracker does. The new tracking evaluation (Phase 6) measures whether it is good enough,
  rather than assuming it.
* **Order of perception steps stays VLM → parser → YOLO fusion.** Running YOLO first would let a detector
  that misses top-down cars decide what the VLM looks at.
* **No new frameworks.** Every fix stays inside the frozen stack.
