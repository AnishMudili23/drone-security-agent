"""The tracking evaluation runs offline and its headline numbers stay where docs/EVAL_TRACKING.md says."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("eval_tracking", ROOT / "scripts" / "eval_tracking.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_simulated_day_identities_are_perfect(cfg):
    m = _load()
    r = m.metrics(m.day_pairs(cfg))
    assert r["id_switches"] == 0 and r["false_merges"] == 0 and r["idf1"] == 1.0 and r["true_objects"] == 9


def test_stress_set_results_are_the_documented_ones(cfg):
    m = _load()
    wrong = sorted(name for name, _, _, _, ok in m.stress_results(cfg) if not ok)
    assert wrong == ["person reappears after a long gap", "similar vehicles, captions only"]


def test_real_walker_clip(cfg):
    m = _load()
    pairs, rows, _ = m.real_walker_pairs(cfg)
    r = m.metrics(pairs)
    assert r["detections"] == 8 and r["fragmented"] == 1 and r["false_merges"] == 0
