# How AI tools were used

This project was built *with* AI tools; this page documents how they helped. This project was
built in pair-programming sessions with **Claude Code** (Anthropic's coding agent, running in the Claude
desktop app). The system also uses AI at runtime: a local VLM and a local LLM through Ollama.

## Development-time tools

| Stage | Tool | What the AI did | What I decided or changed |
|---|---|---|---|
| Understanding the problem | Claude Code | Turned the problem statement into requirements and mapped each to a deliverable. | Chose the *hybrid* approach (simulated frames for deterministic tests plus a real VLM) to cover both correctness and real footage |
| Environment check | Claude Code | Checked the GPU (RTX 3050 6 GB), installed Ollama models and Python packages. Proposed models that fit. | Kept everything local (privacy, free, edge-realistic) instead of a cloud API |
| Architecture | Claude Code | Proposed the perceive → track → index → rules → agent pipeline and the hierarchical context design. Drew the Mermaid diagrams. | Insisted that rules decide alerts and the LLM only annotates (auditability) |
| Code generation | Claude Code | Generated **the caption parser vocabulary and logic, the 10 alert rules, the SQLite/FTS5 schema, the Chroma wrapper, the LangChain tools and agent, the simulator storyline, the CLI and the Streamlit app** | Reviewed every module. Tuned thresholds (loiter 3 min, visit gap 45 min, cooldown 10 min) and the supersede table |
| Debugging | Claude Code | Ran the scenario and spotted issues: a duplicate NIGHT_PERSON after LOITERING, "headlights off" being missed when it sat in another clause, "Suv" casing, and a fallback-router intent bug. Fixed each one. | Defined what "correct" output means (the expected samples in the spec) |
| Testing | Claude Code | Wrote 87 pytest cases from the spec's examples plus edge cases (negation, cooldown, docked battery, whitelist, multi-agent safety paths, API) | Added the "no false alerts on routine patrol" invariant |
| Real-footage evaluation | Claude Code | Searched for and downloaded 4 public Pexels clips. Ran them through the VLM. Compared each caption against the frame image. Found the JSON-mode failure (115 s, "No activity" on a lot full of trucks) and a 1-frame hallucination. Turned 12 real captions into regression tests. | Chose free-text captions over JSON, and temporal confirmation over a lower threshold. Excluded real-crime CCTV footage as test material. |
| Review-driven hardening | Claude Code + a mock design review | The review flagged: single agent only, simulated drone with no safety loop, no quantitative evaluation, no service layer, and test errors in an environment without chromadb. Claude Code built the LangGraph incident team, the drone-API simulator, the two evaluation scripts, FastAPI and Docker, and the optional-dependency skips. It verified a clean venv install. | Chose which gaps to close first (P0 → P2). Insisted that negative results (hybrid retrieval) and caveats (small eval set) be reported. |
| Docs | Claude Code | Drafted the README, spec, architecture, testing doc and report | Edited for accuracy and added my own reasoning and assumptions |

**Impact on workflow.** A full working prototype with tests and documentation was built in a single
working session, a fraction of the time doing it by hand would take. The biggest speed-ups came from:
1. **Boilerplate-free exploration:** SQLite FTS5 and Chroma were new to me. The agent wrote working
   examples I could read and modify, which is how I learned them.
2. **Tight run → inspect → fix loops:** the AI ran the 24-hour scenario after each change and read the
   alert stream like a reviewer would.
3. **Test generation:** turning the spec's sample outputs directly into assertions.

**Where AI needed correcting or human judgement.** The AI's first rule set produced duplicate alerts for one
event (generic + specific), so a supersede/cooldown policy was added. The first parser lost attributes that
were split across commas. The live LLM still occasionally miscounts ("2 Camrys"). These were caught because
the tests and the scenario defined the expected behaviour first.

**Audit phase (26 Nov).** Before adding features, Claude Code read every module and had to reproduce each
suspected bug with a probe script before listing it (`docs/AUDIT.md`: 11 confirmed). The live 7B model was
also checked on the new explanation tool. It once said "the drone was dispatched" when no incident had run,
so the fix went into the explanation text and a test pins it. Shell-heredoc edits once turned `\b` into
backspace characters in a regex; a test failure exposed it, and every source file was then scanned for
control characters.

## Runtime AI components
| Component | Model | Role |
|---|---|---|
| Vision-Language Model | `qwen2.5vl:3b` (Ollama, local GPU) | real image → free-text security caption (parsed by `CaptionParser`; JSON mode kept only for comparison) |
| Agent LLM | `qwen2.5:7b-instruct` (Ollama) via `langchain-ollama` | tool-calling Q&A, follow-ups, alert review, segment and day summaries |
| Agent framework | LangChain 1.x `create_agent` (LangGraph runtime) | ReAct loop over 10 tools (index, explanations, incidents, report, drone status) |
| Incident team | LangGraph `StateGraph` (supervisor + 8 agents, interrupt) | deterministic decisions; the LLM only writes the analyst's narrative |
| Embeddings | Chroma default (all-MiniLM-L6-v2, ONNX) | semantic frame search |
