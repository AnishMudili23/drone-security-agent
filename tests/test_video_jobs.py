"""Video processing jobs end to end with fake models (offline): a generated clip goes through detector + VLM +
the full pipeline, frames stream as events, a night person opens an incident, the annotated MP4 is written."""
from datetime import datetime

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import drone_agent.api as api  # noqa: E402
from drone_agent.video_jobs import VideoJobs  # noqa: E402


class FakeVLM:
    def __init__(self):
        self.calls = 0

    def describe(self, image_path, context=""):
        self.calls += 1
        return {"caption_for_parser": "A person in a dark jacket walking near the main gate at night."}


class FakeYOLO:
    def detect(self, image_path):
        return {"detector": "fake", "counts": {"person": 1},
                "objects": [{"cls": "person", "raw": "person", "conf": 0.88, "box": [20, 20, 60, 110]}]}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    monkeypatch.setattr(api.settings, "api_key", "")
    vids = tmp_path / "videos"
    vids.mkdir()
    w = cv2.VideoWriter(str(vids / "night_walk.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (160, 120))
    for i in range(40):  # 4 s of synthetic video
        img = np.full((120, 160, 3), 30, np.uint8)
        cv2.rectangle(img, (20 + i, 20), (60 + i, 110), (200, 200, 200), -1)
        w.write(img)
    w.release()
    monkeypatch.setattr(api, "VIDEO_DIRS", [vids])
    fake = FakeVLM()
    monkeypatch.setattr(api, "VIDEOS", VideoJobs(lambda: api.state(), root=tmp_path / "jobs",
                                                 captioner_factory=lambda: fake, detector_factory=FakeYOLO))
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")
    c = TestClient(api.app)
    c.fake = fake
    return c


def test_sources_list_and_unknown_source(client):
    src = client.get("/videos/sources").json()
    assert [s["name"] for s in src] == ["night_walk.mp4"] and src[0]["duration_s"] == 4.0
    assert client.post("/videos", json={"source": "../config/property.json"}).status_code == 404
    assert client.post("/videos", json={"source": "night_walk.mp4", "zone": "moon"}).status_code == 422


def test_video_job_runs_the_full_pipeline_and_streams_frames(client):
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()  # hello
        job = client.post("/videos", json={"source": "night_walk.mp4", "every_s": 1, "max_frames": 3,
                                            "zone": "main_gate", "start": "2026-11-25T23:40:00"}).json()
        done = api.VIDEOS.wait(job["job_id"], timeout=60)
        kinds = set()
        while True:  # drain what the job emitted
            e = ws.receive_json()
            kinds.add(e["type"])
            if e["type"] == "video" and e["data"]["status"] == "done":
                break
    assert done["status"] == "done" and done["done"] == done["total"] == 3 and client.fake.calls == 3
    assert {"video", "frame", "alert", "incident"} <= kinds  # the clip went through the SAME pipeline
    f1 = done["frames"][0]
    assert f1["boxes"] and f1["detections"][0]["entity_id"] == "P001" and f1["detections"][0]["verified"] is True
    assert {"yolo_s", "vlm_s", "pipeline_s"} <= set(f1["timings"])
    assert {d["entity_id"] for f in done["frames"] for d in f["detections"]} == {"P001"}  # one walker, one id
    assert any(a["rule_id"] == "NIGHT_PERSON" for a in done["alerts"]) and done["incidents"]
    assert client.get("/incidents").json()[0]["status"] == "awaiting_approval"  # real incident, waits for a human
    assert client.get(f1["image_url"]).headers["content-type"] == "image/jpeg"
    assert client.get(f"/videos/{job['job_id']}/frames/99.jpg").status_code == 404
    assert done["annotated"] and client.get(f"/videos/{job['job_id']}/annotated.mp4").status_code == 200
    assert client.get("/videos").json()[0]["job_id"] == job["job_id"]
    assert client.get("/query", params={"term": "person"}).json()  # indexed like every other frame


def test_vlm_failure_marks_frames_unreadable_but_job_finishes(client, monkeypatch, tmp_path):
    class Down:
        def describe(self, *a, **k):
            raise RuntimeError("ollama down")
    monkeypatch.setattr(api, "VIDEOS", VideoJobs(lambda: api.state(), root=tmp_path / "jobs2",
                                                 captioner_factory=Down, detector_factory=FakeYOLO))
    job = client.post("/videos", json={"source": "night_walk.mp4", "every_s": 2, "max_frames": 2}).json()
    done = api.VIDEOS.wait(job["job_id"], timeout=60)
    assert done["status"] == "done" and all("unreadable" in f["caption"] for f in done["frames"])
    assert any("vlm" in w for w in done.get("warnings", []))


def test_processed_video_gets_a_one_sentence_summary(client):
    job = client.post("/videos", json={"source": "night_walk.mp4", "every_s": 1, "max_frames": 3,
                                        "zone": "main_gate", "start": "2026-11-25T23:40:00"}).json()
    done = api.VIDEOS.wait(job["job_id"], timeout=60)
    s = done["summary"]
    assert s.startswith("In 2 s of 'night_walk.mp4' (3 frames sampled every 1 s, treated as main gate at 23:40)")
    assert "1 person (P001)" in s and "NIGHT_PERSON (high)" in s and "waiting for human approval" in s
    assert s.count(".") == 1 or s.endswith(".")  # one sentence


def test_player_gets_the_original_clip_and_an_incident_finds_its_moment(client):
    job = client.post("/videos", json={"source": "night_walk.mp4", "every_s": 1, "max_frames": 3,
                                        "zone": "main_gate", "start": "2026-11-25T23:40:00"}).json()
    done = api.VIDEOS.wait(job["job_id"], timeout=60)
    r = client.get(f"/videos/{job['job_id']}/source.mp4")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    part = client.get(f"/videos/{job['job_id']}/source.mp4", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100  # range requests: the player can seek
    assert client.get("/videos/VID-nope/source.mp4").status_code == 404
    inc = done["incidents"][0]["incident_id"]
    first = next(f for f in done["frames"] if any(i["incident_id"] == inc for i in f["incidents"]))
    loc = client.get(f"/videos/locate/{inc}").json()
    assert loc == {"job_id": job["job_id"], "source": "night_walk.mp4", "index": first["index"],
                   "offset_s": first["offset_s"]}
    assert client.get("/videos/locate/INC-none").status_code == 404


def test_hosted_demo_replays_recorded_outputs_through_the_real_pipeline(client, monkeypatch, tmp_path):
    import json

    from drone_agent.perception.replay import RecordedOutputs, ReplayCaptioner, ReplayDetector
    visual = {"detector": "yolov8n", "counts": {"person": 1},
              "objects": [{"cls": "person", "raw": "person", "conf": 0.9, "box": [20, 20, 60, 110]}]}
    rows = [{"offset_s": t, "caption": "raw", "caption_for_parser": "A person in a dark coat walking at the main gate.",
             "visual": visual} for t in (0.0, 1.0)]  # 2 s recorded; the job below asks for 0, 1, 2 and 3 s
    rec_file = tmp_path / "recorded.json"
    rec_file.write_text(json.dumps({"night_walk.mp4": rows}))
    rec = RecordedOutputs(rec_file)
    monkeypatch.setattr(api, "VIDEOS", VideoJobs(lambda: api.state(), root=tmp_path / "jobs3",
                                                 captioner_factory=lambda: ReplayCaptioner(rec),
                                                 detector_factory=lambda: ReplayDetector(rec)))
    job = client.post("/videos", json={"source": "night_walk.mp4", "every_s": 1, "max_frames": 4,
                                        "zone": "main_gate", "start": "2026-11-25T23:40:00"}).json()
    done = api.VIDEOS.wait(job["job_id"], timeout=60)
    assert done["status"] == "done" and done["total"] == 4
    recorded, missing = done["frames"][:2], done["frames"][2:]
    assert all(f["boxes"] and f["detections"][0]["entity_id"] == "P001" for f in recorded)  # real tracker ran
    assert any(a["rule_id"] == "NIGHT_PERSON" for a in done["alerts"])                    # real rules ran
    assert all(f["caption"] == "Frame unreadable (VLM error)" and not f["boxes"] for f in missing)
    assert any("no recorded VLM output" in w for w in done.get("warnings", []))            # says why, not a fake


def test_hosted_demo_turns_uploads_off_and_says_so_in_health(client, monkeypatch):
    monkeypatch.setattr(api.settings, "demo_replay", True)
    assert client.get("/health").json()["demo_replay"] is True
    r = client.post("/videos/upload", files={"file": ("x.mp4", b"0000", "video/mp4")})
    assert r.status_code == 403 and "hosted demo" in r.json()["detail"]


def test_hosted_demo_starts_with_the_day_already_replayed(client, monkeypatch):
    import time
    monkeypatch.setattr(api.settings, "demo_replay", True)
    monkeypatch.setattr(api, "WARM", {"status": "off"})
    with TestClient(api.app) as c:  # the context manager runs the startup hook
        for _ in range(300):
            if c.get("/health").json()["frames_processed"]:
                break
            time.sleep(0.1)
        assert c.get("/health").json()["frames_processed"] > 0
        for _ in range(100):
            if c.get("/health").json()["warm_start"]["status"] == "done":
                break
            time.sleep(0.1)
        assert c.get("/health").json()["warm_start"]["status"] == "done"
        assert any(i["status"] == "awaiting_approval" for i in c.get("/incidents").json())  # nothing auto-approved
