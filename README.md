# Drone Security Analyst Agent

| **Live demo** |
|---|
| [drone-security-agent-3ylx.onrender.com](https://drone-security-agent-3ylx.onrender.com) (free tier: the first visit after idle takes about a minute to wake up) |

![Operations console: site zones with live alerts, the day's numbers, and incidents waiting for a human](docs/images/console_operations.png)

**In one line:** it perceives drone video and telemetry with a local VLM plus YOLO, deterministic rules decide
the alerts, every frame is indexed for search, and a LangGraph agent team responds to incidents. That team
checks the drone three times and **waits for a human** before anything flies. Everything runs offline on a
6 GB laptop GPU.

This is a personal prototype of an AI security system built by integrating several parts: a vision model,
an object detector, deterministic rules, a search index, an LLM agent and a multi-agent team with safety
checks, behind one HTTP API and a web console. A docked drone patrols a fixed property, and
this agent processes its **telemetry and video frames** in real time. It **detects and logs** objects and
events with context, raises **rule-based security and safety alerts**, **indexes every frame** so it can
be searched by time, object or meaning, and answers **follow-up questions** about the day through a
LangChain agent running on a local LLM. Serious alerts are handed to a **LangGraph multi-agent
incident team** (Perception, Tracking, Telemetry, Security Analyst, Safety, Response, all coordinated by a
supervisor). It plans drone actions through a simulated drone-control API, has Safety check the drone three
times (capability, whole plan, and again right before flight), and **waits for human approval** before
anything flies. Every alert can **explain itself**: ask *"why was this classified as suspicious?"* and the
answer comes from the rule's inputs, the evidence frame, the entity's history and the incident outcome.

```
LOG    Blue Ford F150 entering via main gate, 11:58.
LOG    Blue Ford F150 spotted at garage, 12:00.
ALERT  [HIGH]     Person loitering at main gate, 00:01.
ALERT  [CRITICAL] Possible intrusion: person climbing perimeter fence, 02:30.
ALERT  [LOW]      Blue Ford F150 entered twice today (11:58, 18:30).
QUERY  "show all truck events" -> 5 rows   ·   "What objects were in the video?" -> agent answer
INCIDENT 02:30  [perception | tracking | telemetry] -> security_analyst(CRITICAL) -> safety(capability ok)
                -> response(fly_to, hover, spotlight, record) -> safety(plan check ok)
                -> [human: APPROVED] -> safety(pre-flight ok) -> executor (all ok)
WHY ALR-0002    rule INTRUSION: trigger = climbing; zone restricted now; night; frame 19 at 02:30 ...
```

**Measured, not claimed** (all reproducible by scripts in this repo):

| What | Result |
|---|---|
| Tests (27 Nov 2026, clean copy of the repo, fresh venv from `requirements.txt` only) | Backend **213 passed, 3 skipped** (the optional YOLO test + 2 opt-in live tests) · Frontend **15 passed** (`npm ci`, Vitest) · Build **successful** · dev machine with YOLO installed: 214 passed, 2 skipped |
| Perception on 56 hand-labelled real frames (7 clips: day/night, aerial/ground, dim garage, empty scene) | VLM alone person F1 0.96 · YOLO alone vehicle F1 0.77 · **VLM + YOLO fused: person 1.00, vehicle 0.99** |
| Real hallucination blocked | VLM said "2 people" in an empty overhead night shot → YOLO disagreed → no alert |
| Night false person alerts on real clips | 0 / 32 frames with no person |
| Tracking identity (hand-assigned ground truth) | Simulated day IDF1 1.00 (0 switches, 0 false merges) · real walker clip IDF1 0.88 · stress set 9/11, 2 known limits reported (one mitigated by a soft re-ID link) |
| Agent answers (26 dev + 10 held-out, incl. false premises, injection, action requests) | live Qwen 7B 25/26 dev, 7–8/10 held-out; the drone never moved during any answer |
| Learned normality (14 simulated history days; held-out tests) | scripted day 5/5 anomalous visits, 0/9 routine · 6/6 injected anomalies, **5 that no rule catches** · flags the never-seen F150 **6 h 32 min before the first rule alert** · 0.29 false positives per routine day (`docs/EVAL_BASELINE.md`) |
| End-to-end acceptance (real video → agents → approval → drone → Q&A, live models) | 11/11 stages (`docs/ACCEPTANCE.md`) |
| Retrieval, held-out queries (MiniLM + alert-enriched index) | Recall@5 1.00, MRR 1.00 (keyword-only 0.87 / 0.72) |
| Agent Q&A (live Qwen2.5 7B) | 4/4 facts correct, 3/3 "no evidence" questions refused instead of made up |
| Observability | Every agent and incident run traced in LangSmith (named, tagged); tracing exposed and fixed an over-filtered tool call |
| Analytics throughput | 794–1,047 frames/s at 100k frames across runs (26 and 27 Nov; 1,354 at 20k); queries 19–134 ms at 100k |

| Doc | What's inside |
|---|---|
| [docs/FEATURE_SPEC.md](docs/FEATURE_SPEC.md) | Value to property owners, users, key requirements and acceptance criteria |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System, sequence and agent diagrams, design decisions, scaling plan |
| [docs/TESTING.md](docs/TESTING.md) | Test strategy, test-case matrix, results, benchmark |
| [docs/AI_TOOLS.md](docs/AI_TOOLS.md) | How AI tools were used, what was generated and what I changed |
| [docs/EVAL_VLM.md](docs/EVAL_VLM.md) · [docs/EVAL_RETRIEVAL.md](docs/EVAL_RETRIEVAL.md) · [docs/EVAL_TRACKING.md](docs/EVAL_TRACKING.md) | Quantitative perception, retrieval and tracking evaluations (generated) |
| [docs/AUDIT.md](docs/AUDIT.md) | Source-code audit: 11 bugs confirmed by probe scripts, each fixed with a regression test |
| [TECH_STACK.md](TECH_STACK.md) · [CLAUDE.md](CLAUDE.md) | Stack choices, and the context file for the coding agent |

---

## 1. Setup

**Requirements:** Python 3.10+ (developed on 3.11), Windows, macOS or Linux. Optional: an NVIDIA GPU
(about 4 GB VRAM is enough for the 3B VLM) and [Ollama](https://ollama.com).

```bash
git clone <this repo> && cd drone-security-agent
python -m venv .venv && .venv\Scripts\activate        # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
copy .env.example .env                                # optional: edit model names / toggles
python -m pytest -q -p no:anyio                       # offline suite: no models, no network
```

**If the tests stop at once with "Core dependencies missing: langgraph, ..."**, the packages in
`requirements.txt` aren't installed in the Python that runs pytest. Activate the venv and run
`pip install -r requirements.txt` again. An earlier version of the suite showed dozens of import failures in this
situation instead of one message. LangGraph, LangChain and NumPy are required. chromadb, fastapi and
ultralytics are optional, and their tests skip when they are missing.

Local models (optional; everything also runs offline with deterministic fallbacks):

```bash
ollama pull qwen2.5:7b-instruct    # agent / summaries / alert review   (~4.7 GB)
ollama pull qwen2.5vl:3b           # vision-language model for real footage (~3.2 GB)
pip install -r requirements-detector.txt   # optional: YOLOv8n second opinion (weights auto-download, 6 MB)
```

## Hosted demo

**Live demo:** https://drone-security-agent-3ylx.onrender.com. It's on the free tier, so the first visit after a while idle takes about a minute to wake up.

The hosted server has no GPU, so it runs in **replay mode** (`DEMO_REPLAY=1`, `Dockerfile.demo`, `render.yaml`):
* **What is replayed:** the Qwen2.5-VL captions and YOLOv8n boxes for the 7 sample clips. They were recorded once
  per second on the RTX 3050 laptop by `scripts/record_demo_outputs.py`, 99 frames in all.
* **What runs live, on the server:** everything after the two model calls. That is the parser, fusion, tracking,
  the deterministic rules, indexing, the LangGraph incident team with its safety checks, and the human-approval gate.
* **What the server does differently:** the assistant uses its offline router (no LLM), search is keyword (SQLite
  FTS5) instead of MiniLM, and uploads are off. The simulated day is replayed at startup, so the console opens
  with data. Incidents still wait for a person to approve them.

A banner on every page says this. For live models, run it locally (below).

## 2. Run it

```bash
# 1) process the simulated 24 h patrol: live logs + alerts, builds runtime/frames.db
python -m drone_agent run                       # add --speed 0.05 for a "live" feel, -v for every frame
python -m drone_agent run --llm-review          # + LLM analyst note on every HIGH/CRITICAL alert

# 2) query the frame index
python -m drone_agent query truck               # "show all truck events"
python -m drone_agent query --object person --from 00:00 --to 05:00
python -m drone_agent query --zone garage --color white
python -m drone_agent search "someone acting suspicious near the boundary at night"   # semantic
python -m drone_agent alerts --min high

# 3) talk to the agent (LLM if Ollama is up, otherwise offline router)
python -m drone_agent ask "What objects were in the video?"
python -m drone_agent ask "How many times did the blue Ford F150 enter today?"
python -m drone_agent ask                       # interactive chat with follow-ups
python -m drone_agent summary                   # one-sentence video summary
python -m drone_agent explain 02:30 intrusion   # why an alert fired (rule inputs, evidence, history)
python -m drone_agent report --out report.md    # daily security report: summary, incidents, vehicles, people, suspicious

# 4) real footage through the VLM
python -m drone_agent video --path my_drone_clip.mp4 --every 2 --max-frames 40
python -m drone_agent video --images data/samples/

# 5) multi-agent incident response (LangGraph) + simulated drone control
python -m drone_agent incidents                 # pauses for y/n human approval on each incident
python -m drone_agent incidents --approve auto --battery 24   # safety agent vetoes flight (capability check)
python -m drone_agent incidents --approve auto --fail-next 2  # link failure -> retry -> human fallback

# 6) operations console (React + TypeScript), served by the API at http://localhost:8000/app/
cd frontend && npm install && npm run build && cd ..     # once (Node 20); output: frontend/dist
uvicorn drone_agent.api:app --port 8000                  # then open http://localhost:8000/app/
#    dev mode with hot reload: (cd frontend && npm run dev) -> http://localhost:5173/app/ (proxies the API)
#    Live monitoring -> "Process a video": any clip (or upload) through YOLO + VLM + the full pipeline, live
#    overlays per frame, alerts open real incidents, annotated MP4 download
#    screens: operations, live monitoring (real frames + YOLO boxes + tracking ids), drone, incidents +
#    investigation (agent graph, timeline, "why?", 3 safety checks, approve/reject), approvals,
#    agent intelligence, history search, assistant (answer + retrieved evidence), reports
streamlit run app.py                                     # the earlier Streamlit dashboard, kept as a fallback

# 7) HTTP API (FastAPI) and Docker
uvicorn drone_agent.api:app --port 8000         # http://localhost:8000/docs
docker compose up --build                       # same API in a container (Ollama stays on the host GPU)

# 8) tests, evaluations, benchmark
python -m pytest -q -p no:anyio                 # offline, deterministic
set RUN_LLM_TESTS=1 && python -m pytest -m live -q -p no:anyio   # live LLM/VLM tests (needs Ollama)
python scripts/eval_vlm.py                      # perception P/R/F1 on hand-labelled frames
python scripts/eval_retrieval.py --llm          # retrieval P@5/R@5/MRR + agent answer grading
python scripts/eval_tracking.py                 # identity: ID switches, false merges, IDF1
python scripts/eval_agent.py --llm              # 36 agent questions incl. false premises / injection / actions
python scripts/acceptance_e2e.py                # one live run: video -> agents -> approval -> drone -> Q&A
python scripts/langsmith_evidence.py            # what LangSmith recorded -> docs/OBSERVABILITY.md
python -m drone_agent bench --frames 100000
```

`python -m drone_agent generate` rewrites `data/scenarios/day_01.json`, so you can read or edit the exact
frames and telemetry that the run uses.

## 3. How it works (short version)

```
Frame + telemetry ─▶ perceive ─▶ track ─▶ index ─▶ rules ─▶ alerts ─▶ (LLM review) ─▶ CLI / UI
   (simulated text     caption    entity    SQLite   10 rules,           context manager ─▶ agent
    or VLM caption)    parser     memory    +FTS5    supersede,                               ▲
                                            +Chroma  cooldown                     tools ──────┘
```

1. **Input.** In *simulated mode* the input is a scripted day: 153 frames of patrol with security events,
   plus telemetry with GPS, altitude, battery drain and recharge. In *real mode*, OpenCV samples a video
   and **Qwen2.5-VL 3B** writes a short security-focused description of each sample. Free text turned out
   to be about 20x faster and much more accurate than JSON mode for the 3B model (see the report, §5.3).
   It was tested on 7 public Pexels clips (`data/samples/SOURCES.md`).
2. **Perception.** **YOLOv8n** checks every real frame as a second opinion: agreement verifies a
   detection, a person the VLM missed is added, and detector silence only lowers confidence (YOLO is
   blind to top-down cars). Appearance descriptors let the tracker split look-alike labels.
   `CaptionParser` turns a caption into structured detections: type, colour, make, model,
   action, zone and count. It handles negation ("no vehicles"), destination phrases ("toward the
   warehouse") and clauses split by commas.
3. **Entity memory.** `EntityTracker` re-identifies vehicles by signature and people by zone, clothing and
   time. This gives **visit counts** ("entered twice today") and **dwell time**, which drives the
   loitering rule.
4. **Alerts.** Ten deterministic rules cover intrusion, loitering, night person, restricted zone, unknown
   vehicle at night, vehicle loitering, repeat vehicle, battery, altitude and geofence. They come with a
   supersede table (a specific alert hides the generic one), per-entity cooldowns and a response playbook.
   An LLM optionally adds an analyst note to HIGH and CRITICAL alerts.
5. **Index.** Every frame, detection and alert goes into SQLite, which has B-tree indexes on
   time/object/zone and an FTS5 table. Captions are also embedded into **Chroma** for semantic search.
6. **Context and agent.** `ContextManager` keeps three layers: recent frames, hourly summaries, and
   entity memory plus top alerts. These are rendered under a size budget. The **LangChain tool-calling
   agent** (Qwen2.5 7B via Ollama) gets that context in its system prompt and uses 10 tools over the
   index for exact recall, including `explain_alert` (why an alert fired), `get_incidents` (what was done)
   and `get_security_report`. A tool error goes back to the model so it can retry. Conversation history supports follow-up questions. If the record holds no
   evidence for a question, it says so instead of guessing.
7. **Multi-agent incident response.** Every HIGH or CRITICAL alert opens an incident in a LangGraph
   `StateGraph`. A supervisor routes it through the specialist agents:
   - **Perception**, **Tracking / memory** and **Telemetry** run in parallel: evidence quality (a single
     VLM frame counts as low confidence), the entity's history and prior alerts, and where the drone was
     when it saw this vs where it is now (direct view, distance, ETA).
   - **Security Analyst** escalates repeat offenders and de-escalates low-confidence detections.
   - **Safety** checks three times and **can veto** each time: capability (battery, link, geofence), the
     whole plan (battery for every step plus the return, altitude ceiling), and a pre-flight re-check
     after approval, because the drone's state may have changed while the incident waited.
   - **Response** plans drone actions, or a guard dispatch after a veto.

   Flight plans pause at a **human-approval `interrupt()`** (durable: it survives restarts). The executor
   calls the drone API with retry and a human fallback, and every call is audited. Each incident's
   outcome is stored with the frames, so the Q&A agent can say what was done.
8. **Explainability and reports.** Every alert stores the rule's inputs and evidence; `explain.py`
   answers "why?" from them (CLI `explain`, `GET /alerts/{id}/explain`, the dashboard, the agent tool).
   `security_report()` builds the daily, incident, vehicle, people and suspicious-activity summaries from
   the same stored facts (CLI `report`, `GET /report`).
9. **Service and console.** A FastAPI app exposes ingest, query, ask, explain, report and incident
   approve/reject, plus a `/ws` event stream. The React console is served at `/app/` and shows only
   backend data: every alert, agent step and drone command it renders came from the API or the event
   stream. Its TypeScript types are generated from the API's OpenAPI schema, and a test fails if the
   two drift. It has `/health`
   (ok or degraded per dependency), JSON-lines logs with request ids, and a Dockerfile plus compose file.

Details and trade-offs are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Design decisions (summary)

Full table with alternatives in [docs/ARCHITECTURE.md §4](docs/ARCHITECTURE.md).

| Decision | Why |
|---|---|
| **Rules decide alerts; LLMs only annotate and answer** | Alerts must be reproducible, auditable and keep working with the model offline. |
| **Two-step perception: the VLM writes free text, a parser builds structure** | Measured on the 3B model: free text took 4.8 s per frame and was accurate; JSON mode took 115 s and missed a lot full of trucks. One code path for simulated and real frames. |
| **YOLOv8n as a second opinion, fused, never alone** | The two models fail in opposite ways (VLM hallucinates, YOLO is blind to top-down cars). Agreement confirms; detector silence only lowers confidence. |
| **An entity tracker as long-term memory** | "Entered twice today" and loitering dwell time need identity across frames. A returning person is soft-linked, never merged. |
| **SQLite + FTS5 + Chroma** | Exact queries by time, object and zone in milliseconds, keywords, and meaning-based search, all with zero infrastructure. |
| **Hierarchical context under a size budget, plus tools for exact recall** | A day is thousands of frames: more than a 7B model's context. |
| **A LangGraph incident team with a supervisor** | Incidents are a fixed process with mandatory gates. Safety checks three times, and a durable human-approval interrupt sits before any flight. |
| **Explanations from stored rule inputs, not from the LLM** | "Why was this flagged?" is answered from what the system actually used. |
| **Local models only (Ollama)** | Private, free, runs on a 6 GB laptop GPU like an edge dock would. |

## AI tools used, and their impact

Detail per stage in [docs/AI_TOOLS.md](docs/AI_TOOLS.md) and report §9.

- **Claude Code** (pair programming): it generated the caption parser, the 10 alert rules, the SQLite/FTS5
  schema, the Chroma wrapper, the LangChain tools and agent, the LangGraph incident team, the FastAPI
  service, the React console and most tests. It also ran every scenario, evaluation and browser check.
  I decided the architecture constraints (rules decide, LLM annotates, human before flight), the thresholds,
  and what "correct" means. I reviewed each module.
- **What it changed about the workflow:** tight run → inspect → fix loops (the full day is re-run after each
  change), test generation straight from the spec's sample outputs, and learning new tools (FTS5, Chroma,
  LangChain 1.x, LangGraph) from working examples.
- **Where it needed correcting:** duplicate alerts for one event, attributes lost across clauses, an
  over-filtered tool call (found through LangSmith), and an agent that claimed actions it could not take
  (found by the agent evaluation). Each fix is pinned by a test.
- **At runtime:** Qwen2.5-VL 3B (frame descriptions), Qwen2.5 7B (Q&A, narratives), YOLOv8n (second opinion),
  MiniLM (embeddings), all local. LangSmith traces the agents.

## 4. Configuration
`config/property.json` holds zones (aliases, restriction policy and adjacency), night hours, known
vehicles (whitelist), loiter and cooldown thresholds, geofence, altitude ceiling and the battery threshold.
Environment settings are in `.env` (see `.env.example`): model names, Ollama URL, `USE_LLM`,
`USE_VECTOR_INDEX`, `INCIDENT_DB` / `DURABLE_INCIDENTS` (where incidents awaiting approval are kept so
they survive a restart; default `runtime/incidents.db`), and LangSmith tracing.

## 5. Project layout
```
drone_agent/        package (see docs/ARCHITECTURE.md §6)
config/             property profile
data/scenarios/     simulated day (JSON)
data/samples/       sample stills + SOURCES.md (Pexels clips, re-downloadable)
data/eval/          56 hand-labelled frames, labels.json, cached VLM predictions
scripts/            eval_vlm.py, eval_retrieval.py, eval_tracking.py, eval_reid.py
tests/              pytest suite (parser, rules, tracking, index, end-to-end, agent, VLM, multi-agent, API)
docs/               spec, architecture, testing, evals, AI tools, audit
frontend/           React + TypeScript operations console (Vite, Tailwind, TanStack Query, Zustand, Recharts,
                    Framer Motion); DESIGN_SYSTEM.md; openapi.json -> src/api/schema.d.ts (generated types)
app.py              Streamlit dashboard (fallback)
Dockerfile, docker-compose.yml
```
