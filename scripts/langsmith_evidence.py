"""Observability evidence: what LangSmith actually recorded for this project.

    python scripts/langsmith_evidence.py [--hours 48]     -> docs/OBSERVABILITY.md

Reads LANGSMITH_API_KEY / LANGSMITH_PROJECT from .env (git-ignored). Uses the official LangSmith client to
list the project's root runs and their child runs, then reports per run name: count, error count, latency
percentiles, the tools the Q&A agent called, and links to a few sample traces. Nothing is uploaded; this only
reads what the app already traced while it ran (the API, the CLI and the evaluation scripts).
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import drone_agent.config  # noqa: E402,F401  (loads .env)

OUT = ROOT / "docs" / "OBSERVABILITY.md"


def pct(xs, q):
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=48)
    args = ap.parse_args()
    if not os.getenv("LANGSMITH_API_KEY"):
        raise SystemExit("LANGSMITH_API_KEY not set (.env)")
    from langsmith import Client

    project = os.getenv("LANGSMITH_PROJECT", "default")
    client = Client()
    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    roots = list(client.list_runs(project_name=project, is_root=True, start_time=since))
    by_name: dict[str, list] = defaultdict(list)
    for r in roots:
        by_name[r.name].append(r)
    tools: Counter = Counter()
    llm_calls = 0
    for r in [r for r in roots if r.name == "security-analyst-qa"][:60]:  # tool usage from a sample of Q&A traces
        for c in client.list_runs(project_name=project, trace_id=r.trace_id):
            if c.run_type == "tool":
                tools[c.name] += 1
            elif c.run_type == "llm":
                llm_calls += 1

    lines = ["# Observability: LangSmith evidence", "",
             f"Generated {datetime.now():%Y-%m-%d %H:%M} by `python scripts/langsmith_evidence.py --hours {args.hours:g}` "
             f"from project **{project}** (root runs started in the last {args.hours:g} h). Every number below is read "
             "back from LangSmith through its API.", "",
             f"**{len(roots)} root runs** traced.", "",
             "| Run name | Runs | Errors | p50 latency | p90 latency | Max |", "|---|---|---|---|---|---|"]
    for name, rs in sorted(by_name.items(), key=lambda kv: -len(kv[1])):
        lat = [(r.end_time - r.start_time).total_seconds() for r in rs if r.end_time and r.start_time]
        errs = sum(1 for r in rs if r.error)
        lines.append(f"| `{name}` | {len(rs)} | {errs} | {pct(lat, .5):.1f} s | {pct(lat, .9):.1f} s | "
                     f"{max(lat) if lat else 0:.1f} s |")
    if tools:
        n_qa = min(60, len(by_name.get("security-analyst-qa", [])))
        lines += ["", f"## Tool calls in {n_qa} sampled Q&A traces", "",
                  f"{sum(tools.values())} tool calls and {llm_calls} LLM calls.", "",
                  "| Tool | Calls |", "|---|---|"]
        lines += [f"| `{t}` | {n} |" for t, n in tools.most_common()]
    lines += ["", "## Sample traces", ""]
    for name in ("incident-intrusion", "incident-human-decision", "security-analyst-qa"):
        for r in by_name.get(name, [])[:2]:
            try:
                url = client.get_run_url(run=r, project_name=project)
            except Exception:
                url = f"(run id {r.id})"
            lines.append(f"* `{name}` {r.start_time:%Y-%m-%d %H:%M} UTC: {url}")
    errored = [r for r in roots if r.error][:5]
    lines += ["", "## Errors", ""]
    lines += [f"* `{r.name}` {r.start_time:%H:%M}: {str(r.error)[:200]}" for r in errored] or ["None in this window."]
    lines += ["", "Trace links open in LangSmith for the account owner (the project is private).", "",
              "**Note on these counts.** Until 26 Nov 22:56 the offline test suite inherited `LANGSMITH_TRACING=true` from "
              "`.env` and uploaded its runs too, so most `incident-*` runs above (sub-second, many per minute) are test "
              "runs, not operator activity. `tests/conftest.py` now disables tracing for the offline suite."]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
