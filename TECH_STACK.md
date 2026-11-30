# TECH STACK: Drone Security Analyst Agent

**Constraint context:** solo builder, RTX 3050 6 GB VRAM, 16 GB RAM, Windows 11, everything local and
free. Each choice below runs on this machine. The column on the right says what it replaces at
production scale.

## Runtime

| Purpose | Choice | Why | Production swap |
|---|---|---|---|
| Language | Python 3.11 | AI/ML ecosystem; one language end to end | — |
| VLM (image → caption) | **Qwen2.5-VL 3B** via Ollama, free-text mode | Instruction-following, fits 6 GB, ~5 s/frame. Measured: free text beat JSON mode (4.8 s vs 115 s, accurate vs "No activity") | 7B / cloud VLM for escalation; YOLO + ByteTrack gate in front |
| LLM (agent, summaries) | **Qwen2.5 7B Instruct** via Ollama | Native tool calling, fits 6 GB at Q4, offline | Larger or hosted model behind the same LangChain interface |
| Agent framework | **LangChain 1.x `create_agent`** (LangGraph runtime) | ReAct tool loop over the index; conversation memory | — |
| Multi-agent orchestration | **LangGraph `StateGraph`**, supervisor pattern, `interrupt()` + `SqliteSaver` (durable; `InMemorySaver` fallback) | Explicit routing, typed shared state, human-approval pause and resume | Postgres checkpointer for multiple API replicas |
| Second-opinion detector | **YOLOv8n** (ultralytics, CPU, 0.04 s/frame) | Independent check on the VLM; boxes give crops for re-ID. Measured: fused F1 1.00 / 1.00 | A domain-tuned aerial detector (VisDrone-trained) |
| Appearance re-ID | YOLO embedding + HSV histogram, cosine split at 0.78 | Splits look-alike labels; threshold measured and kept conservative | A trained re-ID network (OSNet) + ByteTrack |
| Caption → structure | Custom deterministic `CaptionParser` | Fast (~1k frames/s), testable, handles negation, plurals and repeated mentions | Same, plus a detector's boxes |
| Entity memory | Custom `EntityTracker` (attribute re-ID, visits, dwell) | Long-range context ("entered twice") | Appearance-embedding re-ID |
| Rules | Custom `RuleEngine` (10 rules, supersede, cooldown, temporal confirmation) | Deterministic, auditable alerting | Same, rules as config |
| Structured index | **SQLite + FTS5** | Zero-infra, ACID, ms queries at 100k frames | Postgres / TimescaleDB, tsvector or OpenSearch |
| Vector index | **Chroma** + all-MiniLM-L6-v2 (ONNX) | Semantic frame search; measured R@5 0.81 dev / 1.00 held-out | pgvector / Milvus / Pinecone |
| Drone control | `DroneControlAPI` simulator | Enforces battery, link, geofence and altitude preconditions; audit log | Dock vendor API |
| Video I/O | OpenCV | Frame sampling and resize | Same / GStreamer for RTSP |
| HTTP service | **FastAPI** + Uvicorn | Typed endpoints, `/health`, `/docs` | Same behind a load balancer |
| Logging | JSON-lines (`logging_utils.py`) | Machine-searchable alerts, incidents, requests | CloudWatch / Loki / Datadog; LangSmith tracing via env |
| Operations console | React 19 + TypeScript 5.9, Vite 7, Tailwind 4, TanStack Query, Zustand, React Router, Recharts, Framer Motion, Lucide | Component-based UI for monitoring, investigation and approval; server state cached by TanStack Query, live updates over WebSocket; shadcn/ui-pattern components written in-repo (cva + tailwind-merge) | — |
| API contract | Pydantic response models → OpenAPI → `openapi-typescript` | Frontend types generated from the backend; `tests/test_api_contract.py` fails on drift | — |
| Frontend tests | Vitest + React Testing Library (jsdom) | Component behaviour (timeline, approval, evidence) | Playwright E2E |
| Fallback dashboard | Streamlit | The earlier Python UI, kept as a fallback | — |
| Packaging | Dockerfile + docker-compose | Reproducible service; Ollama stays on the GPU host | ECS / Kubernetes |

## Dev and test

| Purpose | Choice |
|---|---|
| Tests | pytest (offline by default, `RUN_LLM_TESTS=1` for live-model tests) |
| Evaluation | `scripts/eval_vlm.py` (hand-labelled frames), `scripts/eval_retrieval.py` (storyline ground truth, dev + held-out queries) |
| Benchmark | `python -m drone_agent bench --frames 100000` |
| AI coding tool | Claude Code (see docs/AI_TOOLS.md) |

## Considered and rejected

| Option | Why not |
|---|---|
| CLIP as the describer | Contrastive model: scores known labels only, cannot describe new scenes |
| BLIP / BLIP-2 | Short generic captions; can't follow instructions |
| VLM JSON mode | Measured ~20x slower and less accurate on the 3B model |
| LLM decides alerts | Slow, non-reproducible, fails when the model is down |
| Hybrid (BM25 + dense) as the default retriever | Measured slightly worse than dense search on paraphrase queries; kept as `hybrid_search()` for exact-term queries |
| Cloud LLM / VLM | Cost, latency, privacy of property video; not edge-realistic |
