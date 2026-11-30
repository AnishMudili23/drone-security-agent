"""Full simulated day: expected sample outputs from the spec + context + agent fallback."""
import pytest

from drone_agent.agent import SecurityAnalystAgent
from drone_agent.context import ContextManager
from drone_agent.summarizer import one_sentence_summary


def all_logs(results):
    return [l for r in results for l in r.logs]


def all_alerts(results):
    return [a for r in results for a in r.alerts]


def test_expected_sample_log(day_run):
    _, results = day_run
    assert "Blue Ford F150 spotted at garage, 12:00." in all_logs(results)


def test_expected_sample_alert(day_run):
    _, results = day_run
    assert "Person loitering at main gate, 00:01." in [a.message for a in all_alerts(results)]


def test_storyline_alerts_present(day_run):
    _, results = day_run
    rules = [a.rule_id for a in all_alerts(results)]
    for expected in ["LOITERING", "INTRUSION", "REPEAT_VEHICLE", "UNKNOWN_VEHICLE_NIGHT",
                     "VEHICLE_LOITERING", "BATTERY_LOW", "ALTITUDE_LIMIT", "RESTRICTED_ZONE"]:
        assert expected in rules, expected


def test_no_false_alerts_on_routine_patrol(day_run):
    _, results = day_run
    for r in results:
        if r.frame.telemetry.status == "patrol" and r.alerts:
            assert all(a.rule_id in {"BATTERY_LOW", "ALTITUDE_LIMIT"} for a in r.alerts), r.frame.description


def test_owner_vehicle_never_alerts(day_run):
    _, results = day_run
    assert not [a for a in all_alerts(results) if "Camry" in a.message]


def test_drone_docks_on_low_battery_and_resumes(day_run):
    _, results = day_run
    statuses = [r.frame.telemetry.status for r in results]
    assert "returning" in statuses
    i = statuses.index("returning")
    gap = (results[i + 1].frame.timestamp - results[i].frame.timestamp).total_seconds() / 60
    assert gap >= 40  # coverage gap while recharging
    assert results[i + 1].frame.telemetry.battery_pct > 95


def test_context_budget_and_hierarchy(day_run):
    p, _ = day_run
    ctx = p.context.build(2500)
    assert len(ctx) <= 2500
    assert "TOP ALERTS" in ctx and "ENTITY MEMORY" in ctx and "RECENT FRAMES" in ctx
    assert "blue ford f150" in ctx and "entered 2x" in ctx  # long-range memory survives compression
    assert len(p.context.all_segments()) == 24  # one per hour


def test_context_drops_oldest_segments_first(day_run):
    p, _ = day_run
    small = p.context.build(1800)
    assert "older segments omitted" in small
    assert "23:" in small  # newest hour kept


def test_one_sentence_summary(day_run):
    p, _ = day_run
    s = one_sentence_summary(p.index, p.tracker)
    assert s.count(".") >= 1 and "Blue Ford F150 entered 2 times" in s and "intrusion" in s.lower()


@pytest.mark.parametrize("q, must", [
    ("What objects were in the video?", ["vehicle", "Blue Ford F150", "deer"]),
    ("Show all truck events", ["Blue Ford F150 entering via main gate, 11:58."]),
    ("How many times did the blue Ford F150 enter today?", ["2 time", "11:58", "18:30"]),
    ("Anything suspicious after midnight?", ["INTRUSION".lower(), "loitering"]),
    ("Summarize the day", ["frames"]),
    ("What happened between 22:00 and 23:00?", ["Black SUV"]),
])
def test_agent_follow_up_questions_offline(day_run, q, must):
    p, _ = day_run
    ans = SecurityAnalystAgent(p, llm=None).ask(q)
    assert ans.mode == "fallback"
    for m in must:
        assert m.lower() in ans.text.lower(), (q, ans.text)


def test_agent_tools_work_without_llm(day_run):
    p, _ = day_run
    tools = {t.name: t for t in SecurityAnalystAgent(p).tools}
    assert "11:58" in tools["get_entity_history"].invoke({"query": "blue ford f150"})
    assert "critical" in tools["get_alerts"].invoke({"min_severity": "critical"})
    assert "F150" in tools["search_detections"].invoke({"term": "truck"})
    assert tools["get_timeline"].invoke({"start": "02:00", "end": "03:00"}).count("Alerts") >= 1


def test_summary_tool_lists_distinct_entities(day_run):
    """Root-cause fix for the live LLM saying '2 White Toyota Camry': give it the distinct-entity table."""
    p, _ = day_run
    out = {t.name: t for t in SecurityAnalystAgent(p).tools}["get_video_summary"].invoke({})
    assert "DISTINCT entities by type" in out
    assert out.lower().count("| white toyota camry |") == 1  # one Camry, seen several times
