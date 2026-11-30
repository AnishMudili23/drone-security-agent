# Testing & Validation

```bash
python -m pytest -q -p no:anyio            # 184 offline backend tests, ~60 s, deterministic (no models, no network)
cd frontend && npm test                     # 15 frontend tests (Vitest + React Testing Library)
set RUN_LLM_TESTS=1 && python -m pytest -m live -q -p no:anyio   # live agent + VLM tests (Ollama)
python scripts/eval_vlm.py                  # perception metrics  -> docs/EVAL_VLM.md
python scripts/eval_retrieval.py --llm      # retrieval + agent Q&A -> docs/EVAL_RETRIEVAL.md
python scripts/eval_tracking.py             # identity metrics      -> docs/EVAL_TRACKING.md
python -m drone_agent bench --frames 100000 # scalability
```

**Final result (27 Nov 2026).** On a clean copy of the git-tracked files, in a fresh venv built only from `requirements.txt`: backend `213 passed, 3 skipped`. Frontend, from the same clean copy with `npm ci`: `15 passed`, and the build succeeds. On the dev machine, with YOLO: `214 passed, 2 skipped`. The live end-to-end acceptance test: 11/11 (`docs/ACCEPTANCE.md`). If core dependencies (langgraph, langchain, numpy) are missing, `tests/conftest.py` stops at once with the install command instead of failing dozens of imports.

Earlier, **after learned normality (27 Nov):** backend `206 passed, 2 skipped` (22 new in `tests/test_baseline.py`: model, frame policy, pipeline, API, agent, embedding batching), frontend `14 passed`, type-check and build clean. Baseline evaluation: `python scripts/eval_baseline.py` → `docs/EVAL_BASELINE.md`.

Earlier: **Latest result (26 Nov, after the console UI review):** backend `164 passed, 2 skipped` on the dev machine (with the optional YOLO detector); frontend `13 passed`. **In a fresh virtualenv built only from `requirements.txt` on a clean copy of the repo: 163 passed, 3 skipped**. (Before the console: 150 / 149.) (the YOLO test skips; ultralytics is in `requirements-detector.txt`). Uninstalling `chromadb` and `langgraph-checkpoint-sqlite` there gives 146 passed / 6 skipped, 0 errors: optional dependencies skip rather than fail. With `RUN_LLM_TESTS=1`, the 5 live tests (real Qwen2.5-VL on sample stills, the real Qwen2.5 7B agent answering a follow-up, real YOLOv8n) **also pass** (`5 passed` in 48 s).

## Strategy
| Layer | What is verified | File |
|---|---|---|
| Perception | Each caption becomes the right type, colour, make, model, action, zone and count. Also covers negation, destination phrases, split clauses and multiple objects per frame. **Includes 10 regression cases copied from real VLM captions:** repeated mentions merged, colour lists, markdown and field labels, negation scope ("no vehicles or people", "not interacting with any vehicles", "empty of people"), and "box truck" not being a package. | `tests/test_parser.py` (23) |
| Tracking | Vehicle re-identification, visit counting with a visit gap, different vehicles getting different ids, person dwell time | `tests/test_rules_and_tracking.py` |
| Rules | Each of the 10 rules fires on its trigger and stays silent on near-misses. Supersede and cooldown logic. Whitelist. Telemetry edge cases (battery while docked). Night parking allowed in the parking zone. **Temporal confirmation of real-VLM detections, while intrusion is never delayed.** | `tests/test_rules_and_tracking.py` (20) |
| Indexing | Every frame is indexed with a timestamp. "Show all truck events". Time-window, zone and colour filters. FTS. Semantic ranking. Data persists to disk. Standalone vector index. | `tests/test_index.py` (9) |
| End-to-end | The expected sample outputs from the spec. Every storyline alert appears. **No false alerts on routine patrol.** The owner's car never alerts. Docking and coverage gap. | `tests/test_end_to_end.py` |
| Context | Size budget respected. Hierarchy present. Long-range memory survives compression. Oldest segments are dropped first. | `tests/test_end_to_end.py` |
| Agent | 6 follow-up questions answered by the offline router. Tools callable directly. Live LLM follow-up ("when did it leave the first time?") resolved from conversation history. | `tests/test_end_to_end.py`, `tests/test_vlm_and_llm.py` |
| VLM | JSON extraction tolerates extra text around it. The VLM caption feeds the parser. The pipeline is checked end to end with a fake VLM, plus a live VLM test on sample images. | `tests/test_vlm_and_llm.py` |
| Multi-agent | Supervisor routing order. The interrupt pauses before any flight. Approve and reject paths. Safety veto (battery, link). Transient failure retried. Persistent failure aborts and falls back to a human. Repeat entity escalates. Low-confidence VLM detection de-escalates. CRITICAL never de-escalated. Drone API preconditions. Resume after restart. | `tests/test_multi_agent.py` (12) |
| Agentic upgrades | Perception, tracking and telemetry run in one parallel step, before the analyst. Telemetry correlation (direct view, distance, ETA). **Plan check** vetoes a plan that would breach the battery reserve or the altitude ceiling, and the human is never asked. **Pre-flight re-check** after a late approval (battery drop, link loss): no flight command sent. Alert evidence for every rule. Explanations (history at alert time vs afterwards; safety veto; "no action was logged" when there is no incident, pinned from the live model's wrong answer). Alert resolution from natural language. Incident records in the index. Fallback answers "why?" and "did the drone respond?". DB migration of old alert tables. `/alerts/{id}/explain`, `/report`. Security report sections. | `tests/test_agentic.py` (19) |
| Audit regressions | One test per confirmed bug in `docs/AUDIT.md` (B3–B8, B10, B11; B1 and B2 are in the files above): appearance vector leak, ambiguous appearance pairing, frozen hour summary, midnight-crossing windows, wrong-vehicle answer, tool errors returned to the model (with a scripted LLM that retries), live drone status, 422 on bad severity. | `tests/test_audit_fixes.py` (9) |
| Tracking evaluation | The tracking eval runs offline and its headline numbers stay as documented (day IDF1 1.00, the 2 known stress-case failures, the real clip's one split). | `tests/test_eval_tracking.py` (3) |
| Dashboard (Streamlit fallback) | Streamlit AppTest: all 9 sections render, the patrol runs, incidents wait for a human, nothing flies before **Approve**, the drone flies after it. | `tests/test_dashboard.py` (1) |
| Console API | Replay step/run/reset (no double processing), overview KPIs, entities and telemetry, incident detail with timestamped agent messages, **inject low battery → approve → pre-flight veto, no fly_to**, assistant evidence field, real-footage replay (detector-only person on frame 1, one walker one id), path-traversal refusal, **WebSocket stream order** (frame → alert → incident), SPA serving and deep links. | `tests/test_api_console.py` (11) |
| API contract | `frontend/openapi.json` equals the live OpenAPI schema (the TypeScript types are generated from it). | `tests/test_api_contract.py` (1) |
| React console | Vitest + RTL: severity icon + label; agent timeline (parallel note, safety stage names, veto marked, backend timestamps, pending human); approval panel (3 checks, live drone status, approve → `decide(id, true)`, reject → `false`, no buttons once decided); incident table; tracking-id labelling only when unambiguous; Markdown never injects HTML; assistant shows tool calls and retrieved evidence. | `frontend/src/test/console.test.tsx` (14) |
| HTTP API | /health degraded without models. Ingest → logs and alerts. Incident approve round trip (drone spotlight on; 409 on a second decision; 404 for an unknown id). Scenario, query, search, ask, summary. | `tests/test_api.py` (4) |
| Quantitative | Perception P/R/F1 on 56 hand-labelled real frames (7 clips). Retrieval P@5/R@5/MRR on dev and held-out queries. Agent fact accuracy and honest 'no evidence' refusals. Tracking ID switches, false merges, IDF1 on the day, a 10-case stress set and a real clip. | `scripts/eval_vlm.py`, `scripts/eval_retrieval.py`, `scripts/eval_tracking.py` |

## Key test cases (from the spec + emergency scenarios)
| Scenario | Input | Expected | Status |
|---|---|---|---|
| Truck logged correctly | `Blue Ford F150 parked at garage` @12:00 | log `Blue Ford F150 spotted at garage, 12:00.`, indexed as type=truck | ✅ |
| Alert triggered at midnight | `Person loitering near main gate` @00:01 | **only** `LOITERING` (HIGH) `Person loitering at main gate, 00:01.` | ✅ |
| Repeat vehicle | F150 enters 11:58, exits 13:10, enters 18:30 | `REPEAT_VEHICLE`: "entered twice today (11:58, 18:30)" | ✅ |
| Loitering from dwell (no keyword) | person *standing* at gate 14:00, 14:02, 14:04 | no alert at 14:02, `LOITERING` at 14:04 | ✅ |
| Fence intrusion (emergency) | `Person climbing perimeter fence` @02:30 | `INTRUSION` CRITICAL; generic night/restricted alerts suppressed | ✅ |
| Unplated vehicle at night (emergency) | `Black SUV with no visible plates idling..., headlights off` @22:40 | `UNKNOWN_VEHICLE_NIGHT` escalated to CRITICAL | ✅ |
| Alert storm | loitering @01:00, 01:02, 01:20 | alerts at 01:00 and 01:20 only (10-min cooldown) | ✅ |
| Whitelist | owner's Camry at 23:00 | no alert | ✅ |
| Daytime passer-by | person walking on driveway @15:00 | logged, no alert | ✅ |
| Drone safety | battery 18.5% / altitude 126 m / 1.1 km off-site | `BATTERY_LOW` / `ALTITUDE_LIMIT` / `GEOFENCE_BREACH` | ✅ |
| Docked drone | battery 10% while `docked` | no alert | ✅ |
| Dynamic input: real footage | images → (fake) VLM captions "Person climbing the fence at night" | frame zone=perimeter_fence, `INTRUSION` | ✅ |
| Query by time / object | `person` between 00:00–03:00 | main gate loiterer + fence intruder | ✅ |
| Follow-up Q&A | "How many times did the blue Ford F150 enter today?" | "2 time(s) today: 11:58, 18:30" | ✅ (offline + live LLM) |

## Real footage through the VLM (Qwen2.5-VL 3B, RTX 3050 6 GB)
Four public Pexels clips (see `data/samples/SOURCES.md`), each replayed as a property zone and time:

```bash
python -m drone_agent video --path data/samples/videos/person_walking_night.mp4 --every 4 --max-frames 6 --start 2026-11-25T23:40:00 --zone main_gate
```

| Clip | Frames | s/frame | 1st run (JSON-mode VLM, naive parser) | Final |
|---|---|---|---|---|
| truck stop, aerial, day | 3 | 3.8 | VLM said "No activity" for every frame | trucks and vehicles logged, 0 alerts ✅ |
| busy car park, aerial, day | 4 | 3.5 | — | cars logged, 0 alerts ✅ |
| car park, top-down, night | 5 | 3.4 | false `UNKNOWN_VEHICLE_NIGHT` (parked cars) + false `NIGHT_PERSON` ("no vehicles or people" parsed as people) | vehicles logged, **0 alerts** ✅ (a 1-frame hallucinated "people" suppressed by temporal confirmation) |
| person walking, night | 6 | 4.8 | phantom "2 people" and "2 vehicles carrying an item" from negated sentences | 1 person tracked, **1 HIGH night-person alert**, repeats suppressed by the cooldown ✅ |

How I validated: for each clip I compared the VLM caption to the actual frame image (looking at each one by
eye), then the detections to the caption, then the alerts to what a guard should expect. Every failure was
fixed at its layer (prompt, parser or rule) and pinned with a regression test.

## Stage 4: detector second opinion and re-ID (`tests/test_detector_fusion.py`, 16 tests)
These cover the fusion policy (agree → verified; VLM-only → kept but unverified; detector-only person
→ added; low-confidence or vehicle-only detector boxes → not added); verified night person alerts on
the first frame while unverified ones wait; the detector catching a person the VLM missed; re-ID
(same label + different look → 2 vehicles; similar look → 1; people never split); appearance vectors
kept out of the index; and Perception confidence high or low depending on detector agreement. One
live test runs the real YOLOv8n on 2 real frames.

Real clips re-run with the detector on: night car park, where the VLM hallucinated "2 people" again →
detector not seen → **no alert**; night walker confirmed → alert on the first frame; truck stop
confirmed; top-down car parks kept the VLM's vehicles (detector silence doesn't delete).

## Live LLM check (Qwen2.5 7B, RTX 3050 6 GB)
Questions were asked in one conversation after processing the simulated day.

| Question | Tools the agent chose | Answer (abridged) | Time |
|---|---|---|---|
| What objects were in the video? | `get_video_summary` | 5 distinct vehicles (Camry, F150, delivery van, Civic, black SUV), 4 person groups, deer + dog, 2 packages | cold start* |
| How many times did the blue Ford F150 enter today and when? | `get_entity_history("blue ford f150")` | twice: 11:58 and 18:30 via main gate | 10.6 s |
| And when did it leave the first time? | — (from history) | 13:10 via main gate | 4.7 s |
| Anything suspicious at night? What should I do? | — (from context) | 22:40 unplated SUV + 02:30 fence climb, with recommendations | 37.9 s |

\*The first call includes loading the model into the GPU. **Observed issue (fixed):** in the first version
the model said "2 White Toyota Camry" when there is one Camry seen several times. The root cause: the
summary tool returned detection counts (sightings), and the small LLM counted the objects itself. The
tool now returns a **distinct-entity table**, one row per real-world object. Re-run: "5 distinct
vehicles… 1. White Toyota Camry (V001)…", which is correct. It is pinned by
`test_summary_tool_lists_distinct_entities`.

## Stage-1 audit (adversarial probes)
Before changing anything else, I ran 17 edge-case probes against the code. They cover perception,
tracking, rule time boundaries, agent questions and index filters. **14 passed and 3 were real bugs**:

| Bug | Cause | Fix | Test |
|---|---|---|---|
| "A man and a woman walking" → 1 person | Repeated mentions were merged with max(), right for "a person… the person…" but wrong for "a man **and a** woman" | Indefinite mentions ("a/another/two …") add to the count; definite ones ("the person") merge | `test_two_indefinite_people_are_counted_separately`, `test_repeated_definite_mention_is_same_person` |
| (found while fixing the above) Differently dressed people in one frame merged | Every person's label is "person" | People with different clothing never merge | `test_differently_dressed_people_stay_separate` |
| "A delivery driver dropped a parcel" → only a package | "driver" was missing from the person vocabulary | Added driver, worker, visitor, technician, postman, officer… | `test_delivery_driver_is_a_person` |
| LLM counted "2 Camrys" | The summary tool lacked a distinct-entity list | Entity table in `get_video_summary` | `test_summary_tool_lists_distinct_entities` |

All 17 probes now pass, and both evaluations were re-run with unchanged scores. **Known limitation
(by design, not fixed):** two different vehicles with the same colour, make and model on the same day
are treated as one entity, because re-identification uses attributes, not appearance. The fix is
visual re-ID (the top item for future work).

### Real-footage fix: one walker, three alerts
| Failure | Cause | Fix | Pinned by |
|---|---|---|---|
| One night walker raised 3 NIGHT_PERSON alerts | Tracker compared clothing as exact strings; the VLM said "dark coat", "dark jacket", "jacket" | `clothing_compatible()`: only real conflicts (colour or garment class) split people | `test_real_night_walker_is_one_person_and_one_alert`, `test_clothing_*` |
| Walker moved to the perimeter fence → false RESTRICTED_ZONE | "a fence on the right side" (scenery) taken as the location | Scenery/hedged mentions ignored unless a locative word links them to an object | `test_background_fence_does_not_move_the_walker`, `test_hedged_setting_guess_does_not_move_the_walker`, `test_located_mentions_still_set_the_zone` |
| (guard added with the fix) Two people in one frame could share a track | Each detection matched independently | A track already updated by this frame is not offered again | `test_two_people_in_one_frame_never_share_a_track` |

Verified: live clip re-run 3 alerts → 1; eval duplicate paging 5/8 → 2/8, night false alerts 0/24
unchanged; simulated day output identical; retrieval scores unchanged.

## Scalability benchmark (`python -m drone_agent bench`)
Laptop: Python 3.11, single process, SQLite on SSD.

| Run | Ingest | Throughput | `query truck` | person 00–05h | FTS | alerts ≥ high | semantic top-5 |
|---|---|---|---|---|---|---|---|
| 100,000 frames (~35 days at 1 frame/30 s), no vectors | 126 s | **794 frames/s** | 20 ms | 24 ms | 81 ms | 128 ms | — |
| 100,000 frames, re-run 27 Nov (same laptop) | 95 s | **1,047 frames/s** | 19 ms | 25 ms | 52 ms | 134 ms | — |
| 20,000 frames, with Chroma vectors | 63 s | 316 frames/s | 11 ms | 12 ms | 28 ms | 33 ms | 24 ms |

One drone produces about 1 frame per 1–2 s, so one process covers hundreds of docks for the analytics
stage. The real bottleneck is VLM captioning (measured 3.4–6.4 s per frame on a 6 GB GPU). That is why the
architecture samples frames at 0.5–1 fps and proposes a motion or YOLO gate in front of the VLM
(ARCHITECTURE.md §5).

**26 Nov, late evening:** backend `184 passed, 2 skipped`, frontend `14 passed`. New test files:
`tests/test_agent_guardrails.py` (the live model's actual wrong answers, replayed by a scripted LLM: false
approval claim, false action claim, red-F150 premise, telemetry alerts by rule, vetoed incidents),
`tests/test_video_jobs.py` (fake models, generated clip: frames stream, one id, night alert opens an
incident, annotated MP4, VLM failure handled), `tests/test_production.py` (API key, retention,
concurrency), soft re-ID tests in `test_rules_and_tracking.py` and `test_agentic.py`. The offline suite
now forces LangSmith tracing off (it had been uploading runs). The clean-venv re-check was not repeated
after these additions.
