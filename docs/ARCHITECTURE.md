# Architecture

## 1. System overview

```mermaid
flowchart LR
    subgraph Drone["Docked drone"]
        CAM[Camera feed] --> SAMP[Frame sampler<br/>OpenCV]
        TEL[Telemetry<br/>GPS / alt / battery]
    end
    SIM[Simulator<br/>24 h text frames + telemetry] -.->|prototype input| ING
    SAMP --> VLM[VLM captioner<br/>Qwen2.5-VL 3B, free text]
    SAMP --> YOLO[YOLOv8n<br/>second opinion + appearance]
    VLM --> ING[Frame = caption + telemetry]
    TEL --> ING

    ING --> PER[CaptionParser<br/>caption -> detections]
    YOLO --> FUS[Fusion<br/>verify / keep / add person]
    PER --> FUS
    FUS --> TRK[Entity tracker<br/>re-ID, visits, dwell]
    TRK --> RUL[Rule engine<br/>10 rules, evidence,<br/>supersede, cooldown]
    TRK --> IDX[(Frame index<br/>SQLite + FTS5 + Chroma<br/>alerts + evidence + incidents)]
    RUL --> IDX
    RUL -->|HIGH / CRITICAL| TEAM

    subgraph TEAM["LangGraph incident team (multi_agent.py)"]
        SUP{Supervisor} --> G[Perception · Tracking · Telemetry<br/>in parallel]
        G --> SA[Security analyst]
        SA --> SF[Safety x3<br/>capability · plan · pre-flight]
        SF --> RSP[Response]
        RSP --> HUM[[Human approval<br/>durable interrupt]]
        HUM --> EXE[Executor]
    end
    EXE --> DAPI[Drone control API<br/>preconditions + audit]
    EXE -->|incident record| IDX

    IDX <-->|10 tools| QA[Q&A agent<br/>LangChain, Qwen2.5 7B<br/>+ offline router]
    IDX --> EXP[explain.py<br/>why did it fire]
    EXP --> QA

    IDX --> API[FastAPI<br/>REST + /ws events]
    DAPI --> API
    QA --> API
    API <--> UI[React console<br/>/app/]
```

The rules decide every alert. The LLMs only annotate and answer questions. Every flight command goes
through the Safety agent's three checks and a human approval.

## 2. Per-frame sequence

```mermaid
sequenceDiagram
    participant F as Frame + telemetry
    participant P as CaptionParser
    participant T as EntityTracker
    participant I as FrameIndex
    participant R as RuleEngine
    participant C as ContextManager
    participant L as LLM (optional)
    F->>P: "Blue Ford F150 entering through main gate"
    P->>T: Detection(vehicle, blue ford f150, entering, main_gate)
    T-->>P: entity V003, entries=[11:58, 18:30]
    P->>I: frame row + detection rows + FTS + embedding
    P->>R: detections + entity memory + telemetry
    R-->>C: Alert REPEAT_VEHICLE "entered twice today"
    R->>L: (HIGH/CRITICAL only) review with context
    L-->>R: analyst note
    R->>I: alert row
```

## 3. Agent design

```mermaid
flowchart TB
    Q[Owner question] --> A{LLM available?}
    A -- yes --> G[LangChain create_agent<br/>ReAct tool loop]
    G -->|system prompt| CTX[Compressed context<br/>top alerts + entity memory +<br/>hourly timeline + recent frames]
    G --> T1[search_detections]
    G --> T2[semantic_frame_search]
    G --> T3[get_alerts]
    G --> T4[get_entity_history]
    G --> T5[get_timeline]
    G --> T6[get_video_summary]
    G --> T7[get_drone_status<br/>live drone API]
    G --> T8[explain_alert<br/>why it fired]
    G --> T9[get_incidents<br/>what was done]
    G --> T10[get_security_report]
    T1 & T2 & T3 & T4 & T5 & T6 & T7 & T8 & T9 & T10 --> IDX[(Index + tracker<br/>+ incident records)]
    G --> ANS[Answer + tool trace]
    A -- no --> FB[Deterministic intent router<br/>same index queries] --> ANS
    ANS --> H[Conversation history<br/>for follow-ups]
```

Tool errors (e.g. an invalid argument) come back to the model as text, so it can retry with corrected
arguments instead of the whole run aborting (audit B3).

## 3a. Explainability: "why was this classified as suspicious?"

Every alert carries `evidence`, written by the rule engine at the moment it fires: the rule's own inputs
(dwell vs threshold, night window, restricted schedule, plate/light flags, battery vs threshold), the
caption and frame source, the detection and whether the object detector agreed, sightings so far, and
which generic alerts it superseded. `explain.py` turns that into a readable answer and adds the entity's
history (split into *at alert time* and *afterwards*) and the incident outcome, including any safety veto
and the human decision. No model is involved, so the explanation is exactly what the system used. The
agent's `explain_alert` tool, `GET /alerts/{id}/explain`, `python -m drone_agent explain`, and the
dashboard all use the same function.

## 3b. Multi-agent incident response (LangGraph supervisor)

Every HIGH or CRITICAL alert becomes an incident and is worked by a team of specialised agents. The
supervisor is a router: it looks at which parts of the shared state are filled in, and sends the
incident to the next agent. Every worker reports back to the supervisor. Perception, tracking and
telemetry read independent sources, so the supervisor fans them out in one parallel LangGraph step.

```mermaid
flowchart TB
    A[Alert HIGH/CRITICAL] --> S{Supervisor}
    S -->|1, in parallel| P[Perception<br/>what is seen + confidence]
    S -->|1, in parallel| T[Tracking / memory<br/>history, prior alerts, time in zones]
    S -->|1, in parallel| TE[Telemetry<br/>direct view? distance, ETA]
    S -->|2| SA[Security Analyst<br/>threat level: escalate / de-escalate]
    S -->|threat < high| L[Log only]
    S -->|3| SF1[Safety: capability<br/>link, battery, geofence]
    S -->|4| R[Response<br/>playbook within constraints]
    S -->|5| SF2[Safety: plan check<br/>battery for every step + return,<br/>altitude ceiling, geofence]
    S -->|6, flight in plan| H[[Human approval<br/>LangGraph interrupt, durable]]
    H -->|rejected| X[No action]
    S -->|7| SF3[Safety: pre-flight re-check<br/>state may have changed while waiting]
    SF1 & SF2 & SF3 -.->|VETO| R2[Response re-plans:<br/>guard + notify, no flight]
    S -->|8| E[Executor<br/>DroneControlAPI<br/>retry → human fallback]
    P & T & TE & SA & SF1 & SF2 & SF3 & R & H & E --> S
    E --> AUD[(Audit log)]
    E --> MEM[(Incident record<br/>in the frame index)]
```

| Agent | Reads | Writes | Why it is separate |
|---|---|---|---|
| Perception | detections, frame source, sightings | `perception.confidence` | Evidence quality is its own question. A single VLM frame might be a hallucination. |
| Tracking / memory | tracker, alert index | `history` (sightings, entries, prior alerts, minutes per zone) | Context over time, not this frame |
| Telemetry | frame telemetry, live drone status | `telemetry` (captured from, direct view, distance, ETA) | Correlates *where the drone was* with *where the event is*. A frame captured from another zone is flagged as an inferred location. |
| Security Analyst | alert, perception, history | `assessment.threat_level`, reasons | The judgement call. Optional LLM narrative, but the level itself is computed deterministically. |
| Safety | DroneControlAPI status, plan | `safety`, `plan_check`, `preflight` | Owns **the drone**, not the threat. It checks three times (capability, whole plan, right before flight) and can overrule the analyst at each one. |
| Response | assessment, safety | `plan.actions`, requires_approval | Turns intent into concrete commands that fit the constraints |
| Human approval | plan | `approval` | Accountability: no flight without a person |
| Executor | plan, approval | `execution`, outcome | Failure handling: retry once, abort the remaining flight steps, notify a human |

**Communication** happens through the typed `IncidentState`: structured fields that later agents read,
plus an append-only `messages` reducer (from → to: content). That log is the trace shown in the CLI,
the API and the logs. **Safety is checked in depth:** the Safety agent checks capability before planning
and the whole plan before a human is asked; the human approves; Safety re-checks right before execution
(approvals are durable, so they can arrive hours later, after the battery dropped or the link was lost:
audit B1); and `DroneControlAPI` still enforces its own preconditions per command. Each incident's outcome
is written to the frame index, so the Q&A agent can answer "did the drone respond?".

## 4. Design decisions

| Decision | Why | Alternative considered |
|---|---|---|
| **Split perception into pixels→words (VLM) and words→structure (parser)** | One downstream path for simulated and real frames. The parser is deterministic, fast and testable. The VLM can be swapped, e.g. for a larger model or a cloud API. | Have the VLM emit final detections. Rejected because small VLM JSON is noisy and harder to test. |
| **Qwen2.5-VL 3B (local) as VLM, free-text mode** | Follows instructions and produces security-focused descriptions. Measured on real clips: free text took 4.8 s per frame and was accurate. JSON mode took 115 s and answered "No activity" on a lot full of trucks. Fits a 6 GB GPU. Free, private, and runs on the edge like a drone dock. | CLIP only matches against labels we already know and cannot describe new scenes. BLIP captions are generic and don't follow prompts. GPT-4o is strong but needs the cloud, costs money and adds latency. |
| **Deterministic rules decide alerts; the LLM only annotates** | Alerts must be reproducible, auditable and work when the model is down. The LLM adds judgement (assessment and next step) where it helps. | An LLM decides every alert. Rejected because it is slow (seconds per frame), not repeatable, and hard to certify. |
| **Entity tracker as long-term memory** | "Entered twice today" and loitering dwell time need identity across frames. Reasoning frame by frame cannot provide them. | Ask the LLM to remember. Rejected because it doesn't scale past the context window. |
| **SQLite + FTS5 + Chroma** | SQLite gives exact queries by time, object and zone in milliseconds, with zero infrastructure, in a single file. FTS5 handles keywords. Chroma handles meaning. | Postgres/pgvector or Elasticsearch fit production (see §5), but are too heavy for a prototype. |
| **Hierarchical context (L0 recent, L1 hourly, L2 entities) under a size budget** | A day is thousands of frames, too many for a 7B model's context. The summaries hold the overview, and tools give exact recall. | Put all frames in the prompt. Rejected because it overflows and the model gets lost. |
| **Supersede + cooldown in the rule engine** | One event should produce one alert. A loitering alert hides the generic night-person alert for the same person. | Raw rule output. Rejected because it floods the owner with alerts. |
| **Offline fallback for the agent** | A security product must degrade gracefully, and tests stay deterministic. | — |
| **Supervisor graph for incidents, ReAct agent for Q&A** | An incident is a known process with mandatory gates (safety, human), so it gets explicit routing and pause/resume. Q&A is open-ended, so the model chooses tools. | One ReAct agent for everything. Rejected because it can't guarantee the safety and approval steps run. |
| **YOLO as a second opinion, fused, never alone** | Measured (56 frames): VLM person F1 0.96, YOLO 1.00, fused 1.00; vehicles VLM 0.99, YOLO 0.77 (blind from straight overhead), fused 1.00. The models fail in opposite ways. Agreement confirms; detector silence only lowers confidence. | Replace the VLM with YOLO. Rejected because YOLO loses most vehicles from above and can't describe actions. |
| **Appearance re-ID splits, never merges; conservative 0.78** | The 'best' threshold (0.98) came from easy consecutive-frame pairs and would fragment people under changing light | Text-only identity. Rejected because two blue F150s would merge. |
| **Temporal confirmation for VLM alerts** | A small VLM hallucinates occasionally. Non-critical alerts need 2 sightings, while CRITICAL alerts fire immediately but go to a human. | Raise the detection threshold. There is no calibrated score to threshold on. |
| **Index alert text with each frame** | Makes the event's *meaning* findable ("break in" → intrusion). Measured: dense R@5 0.69 → 0.81. | Hand-written keyword tags. Rejected as overfitting to the test queries. |
| **Dense retrieval, not hybrid, for the agent** | Measured: hybrid RRF scored slightly below dense on paraphrase queries | Hybrid by default. Kept as `hybrid_search()` for exact-term queries. |
| **Learned normality as context, not as a rule** | "Unusual for this property" needs history, not policy. A table of day counts per zone/hour/kind, with a part-of-day check, is explainable ("0 of 14 days") and costs ~16 ms per day. Measured: 5/5 scripted anomalies, 0/9 routine visits, 6/6 injected (5 rule-blind), 0.29 false positives per routine day (`docs/EVAL_BASELINE.md`). | Let it raise alerts. Rejected: it would change audited alert counts and page people on statistics alone. Isolation forest or an autoencoder: less explainable, and they need far more data than 14 days. |

## 5. Scaling to production
* **Ingestion:** each dock publishes frames and telemetry to a queue (Kafka or MQTT). Stateless perception
  workers scale horizontally. VLM inference is batched on GPU, and a cheap motion or YOLO gate means only
  frames that changed reach the VLM. That cuts VLM calls by about 90% on quiet patrols.
* **State:** entity memory is partitioned by `property_id` so one consumer owns one site, which keeps order.
  Rules run in that same consumer.
* **Index:** SQLite becomes Postgres with time partitioning (or TimescaleDB) plus pgvector or Milvus. FTS
  becomes Postgres tsvector or OpenSearch. The schema stays the same.
* **Agent:** a stateless API. Per-site context comes from cached segment summaries. Tracing goes through
  LangSmith (env flags are in `.env.example`).
* **Alert delivery:** webhooks, push and SMS, VMS integrations (Genetec, Milestone), with a human
  acknowledgement loop.

## 6. Code map
```
drone_agent/
  config.py         property profile + env settings
  models.py         Telemetry, Frame, Detection, Alert
  simulator.py      24 h scripted scenario + random feed for benchmarks
  perception/       text_parser.py (caption->detections), vlm.py (image->caption)
  video_source.py   video/images -> sampled frames -> VLM -> Frame
  tracker.py        entity memory (re-ID, visits, dwell)
  rules.py          alert rules, supersede, cooldown, playbook
  index.py          SQLite+FTS5 FrameIndex, Chroma VectorIndex
  context.py        hierarchical context manager
  summarizer.py     one-sentence summary + daily security report (deterministic; LLM narrative optional)
  baseline.py       learned normality: per-zone/hour activity profile from past days (context, never alerts)
  explain.py        why an alert fired: rule inputs, evidence frame, history, incident outcome
  agent.py          LangChain tool-calling agent + offline router + alert review
  pipeline.py       per-frame orchestration
  drone_api.py      simulated drone control API (preconditions, retries, audit)
  multi_agent.py    LangGraph incident team (supervisor + 8 agents, parallel gather, 3 safety checks, human interrupt)
  perception/detector.py  YOLOv8n second opinion + appearance descriptors
  perception/fusion.py    VLM x detector fusion policy (verify / keep / add)
  perception/clothing.py  do two clothing descriptions conflict? (person re-ID across VLM wording)
  api.py            FastAPI service (/health, /frames, /ask, incidents approve/reject)
  incident_store.py durable incident records (with the SQLite checkpointer: approvals survive restarts)
  logging_utils.py  JSON-lines structured logging
  cli.py            command line
frontend/           React + TypeScript console (served by FastAPI at /app/; see §7)
app.py              Streamlit dashboard (fallback)
```

## 7. Operations console (React + TypeScript)

```mermaid
flowchart LR
    subgraph Browser
        R[React 19 + TS<br/>React Router screens] --> Q[TanStack Query<br/>server-state cache]
        R --> Z[Zustand<br/>live feed, toasts, connection]
        WSC[WebSocket client<br/>reconnect + resume by seq] --> Z
        WSC -->|invalidate affected queries| Q
    end
    Q <-->|REST, typed from OpenAPI| API[FastAPI]
    WSC <-->|/ws events: frame, alert,<br/>incident, drone, reset| API
    API --> PIPE[Pipeline + LangGraph team<br/>+ drone API]
```

* **One port.** FastAPI serves the built console at `/app/` and the API at its existing paths. `/app/*` returns
  `index.html`, so client-side routes deep-link. In development, Vite proxies every non-`/app` path, including
  `/ws`, to the API.
* **No client-side simulation.** Every number, agent step, timestamp and drone command on screen comes from
  the backend. The agent timeline renders `IncidentState.messages` (each step now carries the backend's
  wall-clock `ts`), and the agent graph highlights the nodes and the order they actually ran in.
* **Live updates.** The API appends events to an in-process ring buffer with sequence numbers, and `/ws`
  streams anything newer than the client's last `seq`. A client that reconnects sends `{"since": seq}`. The
  client batches query invalidations (150 ms), so a 153-frame replay doesn't trigger a refetch storm.
* **Contract.** The endpoints declare Pydantic response models. `scripts/export_openapi.py` writes
  `frontend/openapi.json`, and `npm run gen:api` turns it into `src/api/schema.d.ts`.
  `tests/test_api_contract.py` fails if the committed schema no longer matches the code.
* **Design system.** The tokens and components are in `frontend/DESIGN_SYSTEM.md`. The visual language is
  a flat dark palette with square corners and open-licence fonts.

