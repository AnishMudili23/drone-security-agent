"""Frame-by-frame index (time, object and meaning search).

Two complementary stores:

1. **SQLite (structured + full-text)** - `frames`, `detections`, `alerts`
   tables with B-tree indexes on time / object / zone, plus an FTS5 virtual
   table over captions and labels. Answers exact questions fast:
   "show all truck events", "what happened between 00:00 and 03:00",
   "every alert at the main gate". Zero infrastructure, single file, ACID.

2. **Chroma (vector, optional)** - caption embeddings for *semantic* search:
   "someone acting suspiciously near the fence" matches
   "person climbing perimeter fence" even with no shared keywords.

The agent's tools query both; see `agent.py`.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
from datetime import datetime, time
from pathlib import Path
from typing import Any, Iterable

from .models import Alert, Detection, Frame

SCHEMA = """
CREATE TABLE IF NOT EXISTS frames (
    frame_id INTEGER PRIMARY KEY, ts TEXT NOT NULL, ts_epoch REAL NOT NULL,
    description TEXT, zone TEXT, lat REAL, lon REAL, altitude_m REAL,
    battery_pct REAL, drone_status TEXT, source TEXT, image_path TEXT
);
CREATE TABLE IF NOT EXISTS detections (
    id INTEGER PRIMARY KEY AUTOINCREMENT, frame_id INTEGER NOT NULL REFERENCES frames(frame_id),
    ts TEXT NOT NULL, ts_epoch REAL NOT NULL, object_type TEXT, label TEXT, vehicle_type TEXT,
    color TEXT, make TEXT, model TEXT, action TEXT, zone TEXT, count INTEGER,
    entity_id TEXT, confidence REAL, log_line TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY, rule_id TEXT, severity TEXT, severity_rank INTEGER,
    message TEXT, ts TEXT, ts_epoch REAL, frame_id INTEGER, zone TEXT, entity_id TEXT,
    recommendation TEXT, analyst_note TEXT, evidence TEXT
);
CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY, alert_id TEXT, ts TEXT, zone TEXT, rule_id TEXT,
    threat TEXT, status TEXT, record TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_frames_ts ON frames(ts_epoch);
CREATE INDEX IF NOT EXISTS ix_det_ts ON detections(ts_epoch);
CREATE INDEX IF NOT EXISTS ix_det_obj ON detections(object_type, vehicle_type);
CREATE INDEX IF NOT EXISTS ix_det_label ON detections(label);
CREATE INDEX IF NOT EXISTS ix_det_zone ON detections(zone);
CREATE INDEX IF NOT EXISTS ix_det_entity ON detections(entity_id);
CREATE INDEX IF NOT EXISTS ix_alert_ts ON alerts(ts_epoch);
CREATE VIRTUAL TABLE IF NOT EXISTS frames_fts USING fts5(description, labels, frame_id UNINDEXED);
"""

# query word -> what it should match (object_type / vehicle_type / label words)
SYNONYMS = {
    "truck": {"vehicle_type": ["truck"]}, "trucks": {"vehicle_type": ["truck"]},
    "pickup": {"vehicle_type": ["truck"]},
    "car": {"vehicle_type": ["car"]}, "cars": {"vehicle_type": ["car"]},
    "suv": {"vehicle_type": ["suv"]}, "van": {"vehicle_type": ["van"]},
    "vehicle": {"object_type": ["vehicle"]}, "vehicles": {"object_type": ["vehicle"]},
    "person": {"object_type": ["person"]}, "people": {"object_type": ["person"]},
    "human": {"object_type": ["person"]}, "intruder": {"object_type": ["person"]},
    "animal": {"object_type": ["animal"]}, "animals": {"object_type": ["animal"]},
    "package": {"object_type": ["package"]}, "parcel": {"object_type": ["package"]},
}


def parse_time_arg(value: str | None, day: datetime | None = None) -> float | None:
    """Accept ISO timestamps or 'HH:MM' (resolved against `day`)."""
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", value):
        h, m = map(int, value.split(":"))
        base = day or datetime.now()
        return datetime.combine(base.date(), time(h, m)).timestamp()
    return datetime.fromisoformat(value).timestamp()


def time_window(start: str | None, end: str | None, day: datetime | None = None) -> tuple[float | None, float | None]:
    """Resolve a (start, end) pair. 'HH:MM' windows that cross midnight (23:00-01:00) end on the next day."""
    s, e = parse_time_arg(start, day), parse_time_arg(end, day)
    if s is not None and e is not None and e < s and re.fullmatch(r"\d{1,2}:\d{2}", (end or "").strip()):
        e += 24 * 3600
    return s, e


class HashEmbedder:
    """Tiny dependency-free embedding (hashed bag of words + bigrams). Used in
    tests/offline so the vector path is always exercisable without downloads."""

    def __init__(self, dim: int = 256):
        self.dim = dim

    def __call__(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            toks = re.findall(r"[a-z0-9]+", t.lower())
            for tok in toks + [a + "_" + b for a, b in zip(toks, toks[1:])]:
                v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % self.dim] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


VECTOR_BATCH = 32  # frames per embedding call (pending frames are flushed before any search)
_DEFAULT_EMBEDDER = None
_EMBEDDER_LOCK = threading.Lock()


def default_embedder():
    """One all-MiniLM-L6-v2 (ONNX) model per process, reused for every call.

    Chroma's own `DefaultEmbeddingFunction` constructs a fresh `ONNXMiniLM_L6_V2()` on *every* call, so each
    indexed frame reloaded the ONNX session and tokenizer from disk (~0.2 s): measured 30 of 31 s of a 153-frame
    replay, and it froze the API server while the day replayed. Holding a single instance makes that ~0.02 s."""
    global _DEFAULT_EMBEDDER
    with _EMBEDDER_LOCK:
        if _DEFAULT_EMBEDDER is None:
            from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2
            _DEFAULT_EMBEDDER = ONNXMiniLM_L6_V2()
        return _DEFAULT_EMBEDDER


class VectorIndex:
    """Chroma-backed semantic index over frame captions."""

    def __init__(self, path: Path | None, embedder=None, collection: str = "frames"):
        import chromadb  # local import: optional dependency

        self.client = chromadb.PersistentClient(path=str(path)) if path else chromadb.EphemeralClient()
        self.embed = embedder if embedder is not None else default_embedder()
        self.col = self.client.get_or_create_collection(collection, metadata={"hnsw:space": "cosine"})

    def add(self, frames: list[Frame], labels: list[str]) -> None:
        if not frames:
            return
        docs = [f"{f.description}. objects: {l}" for f, l in zip(frames, labels)]
        self.col.upsert(
            ids=[str(f.frame_id) for f in frames], documents=docs,
            embeddings=[list(map(float, e)) for e in self.embed(docs)],
            metadatas=[{"frame_id": f.frame_id, "ts": f.timestamp.isoformat(),
                        "ts_epoch": f.timestamp.timestamp(), "zone": f.telemetry.zone} for f in frames],
        )

    def search(self, query: str, k: int = 5) -> list[dict[str, Any]]:
        if self.col.count() == 0:
            return []
        res = self.col.query(query_embeddings=[list(map(float, self.embed([query])[0]))],
                             n_results=min(k, self.col.count()))
        return [{"frame_id": m["frame_id"], "ts": m["ts"], "zone": m["zone"], "text": d,
                 "score": round(1 - dist, 3)}
                for m, d, dist in zip(res["metadatas"][0], res["documents"][0], res["distances"][0])]

    def reset(self) -> None:
        name = self.col.name
        self.client.delete_collection(name)
        self.col = self.client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})


class FrameIndex:
    def __init__(self, db_path: str | Path = ":memory:", vector: VectorIndex | None = None):
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(alerts)")}
        if "evidence" not in cols:  # database created before alerts carried evidence
            self.conn.execute("ALTER TABLE alerts ADD COLUMN evidence TEXT")
            self.conn.commit()
        self.vector = vector
        self._pending_vec: list[tuple[Frame, str]] = []

    # ---- writes -----------------------------------------------------------
    def reset(self) -> None:
        self.conn.executescript("DELETE FROM frames; DELETE FROM detections; DELETE FROM alerts; "
                                "DELETE FROM frames_fts; DELETE FROM incidents;")
        self.conn.commit()
        if self.vector:
            self.vector.reset()

    def add_frame(self, frame: Frame, dets: list[Detection], logs: list[str] | None = None,
                  commit: bool = True, alerts: list[Alert] | None = None, tags: str = "") -> None:
        tel, ts = frame.telemetry, frame.timestamp
        self.conn.execute(
            "INSERT OR REPLACE INTO frames VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (frame.frame_id, ts.isoformat(), ts.timestamp(), frame.description, tel.zone, tel.lat,
             tel.lon, tel.altitude_m, tel.battery_pct, tel.status, frame.source, frame.image_path))
        logs = logs or [None] * len(dets)
        self.conn.executemany(
            "INSERT INTO detections (frame_id, ts, ts_epoch, object_type, label, vehicle_type, color, make, model,"
            " action, zone, count, entity_id, confidence, log_line) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(frame.frame_id, ts.isoformat(), ts.timestamp(), d.object_type, d.label,
              d.attributes.get("vehicle_type"), d.attributes.get("color"), d.attributes.get("make"),
              d.attributes.get("model"), d.action, d.zone, d.count, d.entity_id, d.confidence, log)
             for d, log in zip(dets, logs)])
        labels = " ".join(f"{d.object_type} {d.label} {d.attributes.get('vehicle_type') or ''} {d.action or ''}"
                          for d in dets)
        # enrichment: alert text + time-of-day tag make frames findable by *meaning* of the event
        # ("break in", "suspicious car at night") even when the raw caption never says so
        if alerts:
            labels += " | alerts: " + " ".join(a.message for a in alerts)
        if tags:
            labels += f" | {tags}"
        self.conn.execute("INSERT INTO frames_fts (description, labels, frame_id) VALUES (?,?,?)",
                          (frame.description, labels, frame.frame_id))
        if commit:
            self.conn.commit()
        if self.vector:
            # Embeddings are batched even for per-frame commits (live ingest): one embedding call per frame cost
            # 20-300 ms of fixed overhead depending on the machine's power state, which dominated a day replay.
            # Nothing is lost: semantic_search() and commit() flush pending frames before they are needed.
            self._pending_vec.append((frame, labels))
            if len(self._pending_vec) >= VECTOR_BATCH:
                self.flush_vectors()

    def prune(self, older_than_days: float, now: datetime | None = None) -> dict[str, int]:
        """Retention policy: delete frames, detections, alerts, full-text rows, vectors and incident records older
        than `older_than_days` (relative to `now`, default the current time). Returns rows deleted per table."""
        self.flush_vectors()
        cutoff = (now or datetime.now()).timestamp() - older_than_days * 86400
        cutoff_iso = datetime.fromtimestamp(cutoff).isoformat()
        c = self.conn
        old_frames = [r[0] for r in c.execute("SELECT frame_id FROM frames WHERE ts_epoch < ?", (cutoff,))]
        counts = {
            "detections": c.execute("DELETE FROM detections WHERE ts_epoch < ?", (cutoff,)).rowcount,
            "alerts": c.execute("DELETE FROM alerts WHERE ts_epoch < ?", (cutoff,)).rowcount,
            "incidents": c.execute("DELETE FROM incidents WHERE ts < ?", (cutoff_iso,)).rowcount,
        }
        for i in range(0, len(old_frames), 500):
            chunk = old_frames[i:i + 500]
            marks = ",".join("?" * len(chunk))
            c.execute(f"DELETE FROM frames_fts WHERE frame_id IN ({marks})", chunk)
        counts["frames"] = c.execute("DELETE FROM frames WHERE ts_epoch < ?", (cutoff,)).rowcount
        c.commit()
        if self.vector and old_frames:
            try:
                self.vector.col.delete(ids=[str(f) for f in old_frames])
            except Exception:  # vector store pruning is best effort; SQLite is the source of truth
                pass
        return counts

    def flush_vectors(self) -> None:
        if self.vector and self._pending_vec:
            frames, labels = zip(*self._pending_vec)
            self.vector.add(list(frames), list(labels))
            self._pending_vec.clear()

    def add_alert(self, a: Alert, commit: bool = True) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO alerts (alert_id, rule_id, severity, severity_rank, message, ts, ts_epoch, "
            "frame_id, zone, entity_id, recommendation, analyst_note, evidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (a.alert_id, a.rule_id, a.severity.value, a.severity.rank, a.message, a.timestamp.isoformat(),
             a.timestamp.timestamp(), a.frame_id, a.zone, a.entity_id, a.recommendation, a.analyst_note,
             json.dumps(a.evidence, default=str)))
        if commit:
            self.conn.commit()

    def upsert_incident(self, rec: dict[str, Any]) -> None:
        """Incident outcomes live next to the frames and alerts, so the Q&A agent can answer
        "did the drone respond to the fence intrusion?" from the same store."""
        self.conn.execute(
            "INSERT OR REPLACE INTO incidents VALUES (?,?,?,?,?,?,?,?)",
            (rec["incident_id"], rec.get("alert_id"), rec.get("ts"), rec.get("zone"), rec.get("rule_id"),
             rec.get("threat"), rec.get("status"), json.dumps(rec, default=str)))
        self.conn.commit()

    def incidents(self, alert_id: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT record FROM incidents", []
        if alert_id:
            sql, args = sql + " WHERE alert_id = ?", [alert_id]
        return [json.loads(r[0]) for r in self.conn.execute(sql + " ORDER BY ts", args)]

    def alert(self, alert_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id.upper(),)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["evidence"] = json.loads(d["evidence"]) if d.get("evidence") else {}
        return d

    def commit(self) -> None:
        self.conn.commit()
        self.flush_vectors()

    # ---- reads ------------------------------------------------------------
    def _day(self) -> datetime | None:
        row = self.conn.execute("SELECT MIN(ts) FROM frames").fetchone()
        return datetime.fromisoformat(row[0]) if row and row[0] else None

    def query_detections(self, term: str | None = None, object_type: str | None = None,
                         zone: str | None = None, color: str | None = None, action: str | None = None,
                         start: str | None = None, end: str | None = None, entity_id: str | None = None,
                         limit: int = 200) -> list[dict[str, Any]]:
        """Structured search. `term` understands synonyms ("truck" also matches F150 pickups)."""
        where, args = [], []
        if term:
            ors = []
            for word in re.findall(r"[a-z0-9]+", term.lower()):
                syn = SYNONYMS.get(word)
                if syn:
                    for col, vals in syn.items():
                        ors.append(f"{col} IN ({','.join('?' * len(vals))})")
                        args.extend(vals)
                else:
                    ors.append("(label LIKE ? OR action = ? OR zone LIKE ?)")
                    args.extend([f"%{word}%", word, f"%{word}%"])
            if ors:
                where.append("(" + " AND ".join(ors) + ")")
        for col, val in (("object_type", object_type), ("color", color), ("action", action),
                         ("entity_id", entity_id)):
            if val:
                where.append(f"{col} = ?")
                args.append(val.lower() if col != "entity_id" else val)
        if zone:
            where.append("zone LIKE ?")
            args.append(f"%{zone.lower().replace(' ', '_')}%")
        day = self._day()
        t_start, t_end = time_window(start, end, day)
        if t_start is not None:
            where.append("ts_epoch >= ?")
            args.append(t_start)
        if t_end is not None:
            where.append("ts_epoch <= ?")
            args.append(t_end)
        sql = "SELECT * FROM detections" + (" WHERE " + " AND ".join(where) if where else "") + \
              " ORDER BY ts_epoch LIMIT ?"
        return [dict(r) for r in self.conn.execute(sql, [*args, limit])]

    def frames_between(self, start: str | None = None, end: str | None = None, limit: int = 500):
        day = self._day()
        where, args = [], []
        t_start, t_end = time_window(start, end, day)
        if t_start is not None:
            where.append("ts_epoch >= ?")
            args.append(t_start)
        if t_end is not None:
            where.append("ts_epoch <= ?")
            args.append(t_end)
        sql = "SELECT * FROM frames" + (" WHERE " + " AND ".join(where) if where else "") + \
              " ORDER BY ts_epoch LIMIT ?"
        return [dict(r) for r in self.conn.execute(sql, [*args, limit])]

    def text_search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        tokens = re.findall(r"[a-z0-9]+", query.lower())
        if not tokens:
            return []
        fts_q = " OR ".join(f'"{t}"' for t in tokens)
        rows = self.conn.execute(
            "SELECT f.frame_id, f.ts, f.zone, f.description, bm25(frames_fts) AS score "
            "FROM frames_fts JOIN frames f ON f.frame_id = frames_fts.frame_id "
            "WHERE frames_fts MATCH ? ORDER BY score LIMIT ?", (fts_q, limit))
        return [dict(r) for r in rows]

    def semantic_search(self, query: str, k: int = 5) -> list[dict[str, Any]]:
        if self.vector:
            self.flush_vectors()
            return self.vector.search(query, k)
        return self.text_search(query, k)  # graceful fallback

    def hybrid_search(self, query: str, k: int = 5, pool: int = 25, rrf_k: int = 60) -> list[dict[str, Any]]:
        """Reciprocal-rank fusion of keyword (FTS5/BM25) and dense (vector) rankings.
        Keyword wins on exact terms ('F150'), dense wins on paraphrase ('boundary wall' ~ 'fence');
        RRF needs no score calibration between the two. Each hit keeps `vec_score` (cosine) so callers
        can still apply a 'no evidence' threshold."""
        if not self.vector:
            return self.text_search(query, k)
        self.flush_vectors()
        fts = self.text_search(query, pool)
        vec = self.vector.search(query, pool)
        fused: dict[int, dict[str, Any]] = {}
        for rank, h in enumerate(fts):
            e = fused.setdefault(h["frame_id"], {"frame_id": h["frame_id"], "ts": h["ts"], "zone": h["zone"],
                                                 "text": h["description"], "rrf": 0.0, "vec_score": 0.0})
            e["rrf"] += 1 / (rrf_k + rank + 1)
        for rank, h in enumerate(vec):
            e = fused.setdefault(h["frame_id"], {"frame_id": h["frame_id"], "ts": h["ts"], "zone": h["zone"],
                                                 "text": h["text"], "rrf": 0.0, "vec_score": 0.0})
            e["rrf"] += 1 / (rrf_k + rank + 1)
            e["vec_score"] = h["score"]
        out = sorted(fused.values(), key=lambda e: -e["rrf"])[:k]
        for e in out:
            e["score"] = e["vec_score"]
        return out

    def alerts(self, min_severity: str | None = None, start: str | None = None,
               end: str | None = None, rule_id: str | None = None) -> list[dict[str, Any]]:
        from .models import Severity
        where, args = [], []
        if min_severity:
            where.append("severity_rank >= ?")
            args.append(Severity(min_severity.lower()).rank)
        if rule_id:
            where.append("rule_id = ?")
            args.append(rule_id.upper())
        day = self._day()
        t_start, t_end = time_window(start, end, day)
        if t_start is not None:
            where.append("ts_epoch >= ?")
            args.append(t_start)
        if t_end is not None:
            where.append("ts_epoch <= ?")
            args.append(t_end)
        sql = "SELECT * FROM alerts" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY ts_epoch"
        rows = [dict(r) for r in self.conn.execute(sql, args)]
        for r in rows:
            r["evidence"] = json.loads(r["evidence"]) if r.get("evidence") else {}
        return rows

    def update_alert_note(self, alert_id: str, note: str) -> None:
        self.conn.execute("UPDATE alerts SET analyst_note = ? WHERE alert_id = ?", (note, alert_id))
        self.conn.commit()

    def stats(self) -> dict[str, Any]:
        c = self.conn
        return {
            "frames": c.execute("SELECT COUNT(*) FROM frames").fetchone()[0],
            "detections": c.execute("SELECT COUNT(*) FROM detections").fetchone()[0],
            "alerts": c.execute("SELECT COUNT(*) FROM alerts").fetchone()[0],
            "by_object": {r[0]: r[1] for r in c.execute(
                "SELECT object_type, COUNT(*) FROM detections GROUP BY object_type")},
            "by_severity": {r[0]: r[1] for r in c.execute(
                "SELECT severity, COUNT(*) FROM alerts GROUP BY severity")},
            "time_range": c.execute("SELECT MIN(ts), MAX(ts) FROM frames").fetchone()[:],
            "distinct_entities": [dict(r) for r in c.execute(
                "SELECT object_type, label, entity_id, COUNT(*) AS n, MIN(ts) AS first, MAX(ts) AS last "
                "FROM detections WHERE entity_id IS NOT NULL GROUP BY entity_id ORDER BY first")],
        }
