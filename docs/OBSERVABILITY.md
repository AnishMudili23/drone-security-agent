# Observability: LangSmith evidence

Generated 2026-11-26 23:00 by `python scripts/langsmith_evidence.py --hours 48` from project **drone-security-agent** (root runs started in the last 48 h). Every number below is read back from LangSmith through its API.

**2556 root runs** traced.

| Run name | Runs | Errors | p50 latency | p90 latency | Max |
|---|---|---|---|---|---|
| `incident-intrusion` | 907 | 0 | 0.0 s | 0.1 s | 0.4 s |
| `incident-human-decision` | 405 | 0 | 0.0 s | 0.0 s | 0.1 s |
| `incident-loitering` | 358 | 0 | 0.0 s | 0.1 s | 0.6 s |
| `incident-vehicle_loitering` | 214 | 0 | 0.0 s | 0.1 s | 0.3 s |
| `incident-unknown_vehicle_night` | 179 | 0 | 0.0 s | 0.1 s | 0.3 s |
| `security-analyst-qa` | 133 | 1 | 6.3 s | 25.8 s | 52.0 s |
| `get_alerts` | 65 | 0 | 0.0 s | 0.0 s | 0.1 s |
| `search_detections` | 59 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `get_incidents` | 49 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `get_entity_history` | 41 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `get_video_summary` | 35 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `get_timeline` | 35 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `get_drone_status` | 25 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `explain_alert` | 23 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `get_security_report` | 18 | 0 | 0.0 s | 0.0 s | 0.0 s |
| `incident-night_person` | 7 | 0 | 0.2 s | 0.3 s | 0.3 s |
| `LangGraph` | 3 | 0 | 11.0 s | 23.2 s | 23.2 s |

## Tool calls in 60 sampled Q&A traces

46 tool calls and 106 LLM calls.

| Tool | Calls |
|---|---|
| `explain_alert` | 16 |
| `get_incidents` | 7 |
| `get_entity_history` | 6 |
| `get_alerts` | 6 |
| `search_detections` | 5 |
| `get_timeline` | 2 |
| `get_video_summary` | 2 |
| `semantic_frame_search` | 2 |

## Sample traces

* `incident-intrusion` 2026-11-26 17:26 UTC: https://smith.langchain.com/o/fa175443-0c58-4276-881b-183a87c8e941/projects/p/1fafbbb0-470b-4a20-9954-dimage.png8e2b007d13a/r/01a218e5-28ae-778d-b910-2f9b7ef901a3?poll=true
* `incident-intrusion` 2026-11-26 17:21 UTC: https://smith.langchain.com/o/fa175443-0c58-4276-881b-183a87c8e941/projects/p/1fafbbb0-470b-4a20-9954-d8e2b007d13a/r/01a218e0-88cc-7603-81ec-0d5f593abf2d?poll=true
* `incident-human-decision` 2026-11-26 17:26 UTC: https://smith.langchain.com/o/fa175443-0c58-4276-881b-183a87c8e941/projects/p/1fafbbb0-470b-4a20-9954-d8e2b007d13a/r/01a218e5-2969-70a6-a2ca-768adca199df?poll=true
* `incident-human-decision` 2026-11-26 17:26 UTC: https://smith.langchain.com/o/fa175443-0c58-4276-881b-183a87c8e941/projects/p/1fafbbb0-470b-4a20-9954-d8e2b007d13a/r/01a218e5-28c7-710b-bad7-c2732e0f6a37?poll=true
* `security-analyst-qa` 2026-11-26 17:26 UTC: https://smith.langchain.com/o/fa175443-0c58-4276-881b-183a87c8e941/projects/p/1fafbbb0-470b-4a20-9954-d8e2b007d13a/r/01a218e5-3526-7161-b9a4-951c0f3917cc?poll=true
* `security-analyst-qa` 2026-11-26 17:26 UTC: https://smith.langchain.com/o/fa175443-0c58-4276-881b-183a87c8e941/projects/p/1fafbbb0-470b-4a20-9954-d8e2b007d13a/r/01a218e5-1668-7235-a4d4-fcfe6c533a0d?poll=true

## Errors

* `security-analyst-qa` 04:05: ValueError("'urgent' is not a valid Severity")Traceback (most recent call last):


  File "C:\Users\dmade\AppData\Local\Programs\Python\Python311\Lib\site-packages\langgraph\pregel\main.py", line 3084

Trace links open in LangSmith for the account owner (the project is private).

**Note on these counts.** Until 26 Nov 22:56 the offline test suite inherited `LANGSMITH_TRACING=true` from `.env` and uploaded its runs too, so most `incident-*` runs above (sub-second, many per minute) are test runs, not operator activity. `tests/conftest.py` now disables tracing for the offline suite.
