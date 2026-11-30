"""Frame-by-frame indexing: structured, full-text and semantic queries."""
from drone_agent.index import FrameIndex, HashEmbedder, VectorIndex
from tests.conftest import needs_chroma


def test_every_frame_is_indexed_with_timestamp(day_run):
    p, results = day_run
    st = p.index.stats()
    assert st["frames"] == len(results)
    row = p.index.frames_between("12:00", "12:00")[0]
    assert row["ts"].endswith("12:00:00") and "F150" in row["description"]


def test_show_all_truck_events(day_run):
    p, _ = day_run
    rows = p.index.query_detections("truck")
    assert rows, "expected truck events"
    assert {r["label"] for r in rows} == {"blue ford f150"}
    times = [r["ts"][11:16] for r in rows]
    assert times == ["11:58", "12:00", "13:10", "18:30", "18:32"]


def test_query_by_time_window_and_object(day_run):
    p, _ = day_run
    rows = p.index.query_detections(object_type="person", start="00:00", end="03:00")
    assert rows and all(r["ts"][11:16] <= "03:00" for r in rows)
    assert {r["zone"] for r in rows} >= {"main_gate", "perimeter_fence"}


def test_query_by_zone_and_colour(day_run):
    p, _ = day_run
    rows = p.index.query_detections(zone="garage", color="white")
    assert rows and all("camry" in r["label"] for r in rows)


def test_full_text_search(day_run):
    p, _ = day_run
    hits = p.index.text_search("climbing fence")
    assert hits and "climbing" in hits[0]["description"].lower()


def test_semantic_search_ranks_relevant_frame_first(day_run):
    p, _ = day_run
    hits = p.index.semantic_search("person climbing the perimeter fence", 3)
    assert any("climbing" in (h.get("text") or h.get("description")).lower() for h in hits)


def test_alert_queries(day_run):
    p, _ = day_run
    crit = p.index.alerts("critical")
    assert crit and all(a["severity"] == "critical" for a in crit)
    night = p.index.alerts(start="00:00", end="05:00")
    assert {a["rule_id"] for a in night} >= {"LOITERING", "INTRUSION"}


def test_index_persists_to_disk(tmp_path, cfg):
    from drone_agent.pipeline import SecurityPipeline
    from drone_agent.simulator import build_day_scenario

    db = tmp_path / "frames.db"
    p = SecurityPipeline(cfg, index=FrameIndex(db))
    p.run(build_day_scenario(cfg)[:30])
    reopened = FrameIndex(db)
    assert reopened.stats()["frames"] == 30


@needs_chroma
def test_vector_index_standalone():
    v = VectorIndex(None, embedder=HashEmbedder(), collection="standalone")
    from tests.conftest import make_frame
    from drone_agent.config import PropertyConfig
    cfg = PropertyConfig.load()
    frames = [make_frame(cfg, 1, "10:00", "Dog crossing backyard lawn", zone="backyard"),
              make_frame(cfg, 2, "11:00", "Blue truck parked at garage", zone="garage")]
    v.add(frames, ["animal dog", "vehicle truck"])
    assert v.search("truck in the garage", 1)[0]["frame_id"] == 2


@needs_chroma
def test_default_embedder_is_built_once_and_reused(monkeypatch):
    """Regression: Chroma's DefaultEmbeddingFunction builds a new ONNX model on every call, which reloaded the
    model ~0.2 s per indexed frame and froze the API during a day replay (115 s). One instance must be reused."""
    import chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 as onnx_mod
    from drone_agent import index as index_mod

    built = []

    class FakeONNX:
        def __init__(self):
            built.append(1)

        def __call__(self, texts):
            return [[1.0, 0.0, 0.0] for _ in texts]

    monkeypatch.setattr(onnx_mod, "ONNXMiniLM_L6_V2", FakeONNX)
    monkeypatch.setattr(index_mod, "_DEFAULT_EMBEDDER", None)
    v1 = VectorIndex(None, collection="emb_reuse_1")
    v2 = VectorIndex(None, collection="emb_reuse_2")
    for i in range(20):
        v1.embed([f"frame {i}"])
    v2.embed(["another frame"])
    assert len(built) == 1 and v1.embed is v2.embed
