"""Alert rules, cooldown/dedup and entity tracking."""
from drone_agent.models import Severity


def rules_of(result):
    return [a.rule_id for a in result.alerts]


# ---- tracking ------------------------------------------------------------------
def test_truck_logged_correctly(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "12:00", "Blue Ford F150 parked at garage", zone="garage"))
    assert r.logs == ["Blue Ford F150 spotted at garage, 12:00."]
    row = pipeline.index.query_detections("truck")[0]
    assert row["label"] == "blue ford f150" and row["zone"] == "garage"


def test_same_vehicle_reidentified_and_entries_counted(pipeline, frame_factory):
    r1 = pipeline.process(frame_factory(1, "11:58", "Blue Ford F150 entering through main gate"))
    pipeline.process(frame_factory(2, "12:00", "Blue Ford F150 parked at garage", zone="garage"))
    pipeline.process(frame_factory(3, "13:10", "Blue Ford F150 exiting through main gate"))
    r4 = pipeline.process(frame_factory(4, "18:30", "Blue Ford F150 entering through main gate"))
    assert r1.detections[0].entity_id == r4.detections[0].entity_id
    track = pipeline.tracker.get(r4.detections[0].entity_id)
    assert [e.strftime("%H:%M") for e in track.entries] == ["11:58", "18:30"]
    assert "REPEAT_VEHICLE" in rules_of(r4)
    assert "entered twice today (11:58, 18:30)" in r4.alerts[0].message
    assert r4.logs[0].endswith("(entry #2 today).")


def test_entries_within_visit_gap_not_double_counted(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "10:00", "Red Honda Civic entering through main gate"))
    r = pipeline.process(frame_factory(2, "10:05", "Red Honda Civic entering driveway", zone="driveway"))
    assert len(pipeline.tracker.get(r.detections[0].entity_id).entries) == 1
    assert "REPEAT_VEHICLE" not in rules_of(r)


def test_different_vehicles_get_different_ids(pipeline, frame_factory):
    a = pipeline.process(frame_factory(1, "10:00", "Blue Ford F150 at gate")).detections[0]
    b = pipeline.process(frame_factory(2, "10:01", "Red Ford F150 at gate")).detections[0]
    assert a.entity_id != b.entity_id


# ---- people rules ----------------------------------------------------------------
def test_alert_triggered_at_midnight_for_loitering(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "00:01", "Person loitering near main gate"))
    assert rules_of(r) == ["LOITERING"]  # NIGHT_PERSON superseded by the more specific alert
    assert r.alerts[0].message == "Person loitering at main gate, 00:01."
    assert r.alerts[0].severity == Severity.HIGH


def test_loitering_inferred_from_dwell_time(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "14:00", "Person standing at main gate"))
    r2 = pipeline.process(frame_factory(2, "14:02", "Person standing at main gate"))
    assert "LOITERING" not in rules_of(r2)  # 2 min < 3 min threshold, daytime
    r3 = pipeline.process(frame_factory(3, "14:04", "Person standing at main gate"))
    assert "LOITERING" in rules_of(r3)
    assert "since" not in r3.alerts[0].message and "14:00" in r3.alerts[0].message


def test_person_walking_by_in_daytime_is_not_an_alert(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "15:00", "Person walking on driveway", zone="driveway"))
    assert r.alerts == [] and len(r.logs) == 1


def test_night_person_alert(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "23:15", "Person walking near front door", zone="front_door"))
    assert rules_of(r) == ["NIGHT_PERSON"]


def test_fence_climb_is_critical_intrusion(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "02:30", "Person climbing perimeter fence", zone="perimeter_fence"))
    assert r.alerts[0].rule_id == "INTRUSION" and r.alerts[0].severity == Severity.CRITICAL
    assert "NIGHT_PERSON" not in rules_of(r) and "RESTRICTED_ZONE" not in rules_of(r)


def test_restricted_zone_daytime_medium(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "14:25", "Two people standing at warehouse door", zone="warehouse"))
    a = next(a for a in r.alerts if a.rule_id == "RESTRICTED_ZONE")
    assert a.severity == Severity.MEDIUM


def test_cooldown_prevents_alert_storm(pipeline, frame_factory):
    first = pipeline.process(frame_factory(1, "01:00", "Person loitering near main gate"))
    again = pipeline.process(frame_factory(2, "01:02", "Person loitering near main gate"))
    later = pipeline.process(frame_factory(3, "01:20", "Person loitering near main gate"))
    assert rules_of(first) == ["LOITERING"]
    assert again.alerts == []
    assert rules_of(later) == ["LOITERING"]


# ---- vehicle rules ---------------------------------------------------------------
def test_known_vehicle_at_night_is_not_alerted(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "23:00", "White Toyota Camry entering through main gate"))
    assert r.alerts == []


def test_unknown_unplated_vehicle_at_night_critical(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "22:40", "Black SUV with no visible plates idling at main gate, headlights off"))
    a = r.alerts[0]
    assert a.rule_id == "UNKNOWN_VEHICLE_NIGHT" and a.severity == Severity.CRITICAL


def test_vehicle_loitering(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "16:00", "Grey van idling at main gate"))
    r = pipeline.process(frame_factory(2, "16:04", "Grey van still idling at main gate"))
    assert "VEHICLE_LOITERING" in rules_of(r)


# ---- telemetry rules ---------------------------------------------------------------
def test_battery_low(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "09:10", "Driveway empty", zone="driveway", battery=18.5))
    assert rules_of(r) == ["BATTERY_LOW"]


def test_battery_low_ignored_when_docked(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "09:10", "Charging", zone="dock", battery=10, status="docked"))
    assert r.alerts == []


def test_altitude_limit(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "17:10", "Backyard clear", zone="backyard", altitude=126))
    assert rules_of(r) == ["ALTITUDE_LIMIT"]


def test_geofence_breach(pipeline, frame_factory, cfg):
    r = pipeline.process(frame_factory(1, "17:12", "Open field", zone="backyard",
                                       lat=cfg.center_lat + 0.01, lon=cfg.center_lon))
    assert "GEOFENCE_BREACH" in rules_of(r)


def test_vlm_single_frame_person_needs_confirmation(pipeline, frame_factory):
    """Real-VLM frames: one-off hallucinated person must not page anyone; a persistent one does."""
    f1 = frame_factory(1, "23:10", "Some people are visible walking around", zone="parking_lot")
    f1.source = "vlm"
    assert pipeline.process(f1).alerts == []
    f2 = frame_factory(2, "23:10", "Two people walking near the parked cars", zone="parking_lot")
    f2.source = "vlm"
    assert [a.rule_id for a in pipeline.process(f2).alerts] == ["NIGHT_PERSON"]


def test_vlm_intrusion_is_not_delayed(pipeline, frame_factory):
    f = frame_factory(1, "02:30", "A person climbing the perimeter fence", zone="perimeter_fence")
    f.source = "vlm"
    assert pipeline.process(f).alerts[0].rule_id == "INTRUSION"


# ---- person re-ID across VLM wording changes (real night clip) --------------------
from drone_agent.perception.clothing import clothing_compatible  # noqa: E402

# Verbatim Qwen2.5-VL 3B captions from runtime/video_runs/person_walking_night_det.log (frames 2-6).
# One walker, three clothing wordings ("dark coat" / "dark jacket" / "jacket") -> used to raise 3 alerts.
WALKER_CAPTIONS = [
    ("main_gate", "No vehicles are visible in the image. One person is visible, walking on a snowy path. The "
                  "person is wearing a dark coat and hat. The person is walking away from the camera."),
    ("main_gate", "In the image, there is a single person walking on a snowy road at night. The person is "
                  "wearing a dark coat and appears to be moving forward."),
    ("main_gate", "No vehicles are visible in the image. One person is walking on a snowy path at night. The "
                  "person is wearing a dark coat and a hat. The person is walking away from the camera."),
    ("driveway", "In the image, there is one person walking on a snowy path at night. The person is wearing a "
                 "dark jacket and appears to be moving forward. The path is illuminated by streetlights."),
    ("main_gate", "In the image, there is a single person walking on a snowy path at night. The person is "
                  "wearing a jacket and appears to be moving forward. The person is the only visible individual."),
]


def test_clothing_wording_variants_are_compatible():
    assert clothing_compatible("dark coat", "dark jacket")
    assert clothing_compatible("dark coat", "jacket")
    assert clothing_compatible("black hoodie", "dark jacket")
    assert clothing_compatible("dark coat", "hat")          # accessory vs garment: not comparable
    assert clothing_compatible(None, "red jacket")


def test_clothing_real_conflicts_stay_distinct():
    assert not clothing_compatible("red jacket", "blue jacket")
    assert not clothing_compatible("red hoodie", "blue jacket")
    assert not clothing_compatible("uniform", "hoodie")
    assert not clothing_compatible("white shirt", "black shirt")


def test_real_night_walker_is_one_person_and_one_alert(pipeline, frame_factory):
    alerts = []
    for i, (zone, cap) in enumerate(WALKER_CAPTIONS, start=2):
        f = frame_factory(i, f"23:{38 + i}", cap, zone=zone)
        f.source = "vlm"
        alerts += pipeline.process(f).alerts
    people = [t for t in pipeline.tracker.tracks.values() if t.object_type == "person"]
    assert len(people) == 1
    assert [a.rule_id for a in alerts] == ["NIGHT_PERSON"]


def test_differently_dressed_people_minutes_apart_are_two_people(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "23:10", "Person in red jacket walking near main gate"))
    pipeline.process(frame_factory(2, "23:12", "Person in blue jacket walking near main gate"))
    assert len([t for t in pipeline.tracker.tracks.values() if t.object_type == "person"]) == 2


def test_two_people_in_one_frame_never_share_a_track(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "23:10", "Person in red jacket standing at the gate, "
                                               "person in jacket walking", zone="main_gate"))
    assert len([t for t in pipeline.tracker.tracks.values() if t.object_type == "person"]) == 2


# ---- soft re-ID link for a returning person (never merged) ------------------------------------------
def test_returning_person_gets_soft_link_not_merge(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "00:01", "Person in dark hoodie standing at main gate"))
    pipeline.process(frame_factory(2, "00:41", "Person in dark hoodie standing at main gate"))
    people = sorted((t for t in pipeline.tracker.tracks.values() if t.object_type == "person"), key=lambda t: t.first_seen)
    assert [t.entity_id for t in people] == ["P001", "P002"]  # identity NOT merged
    assert people[1].possible_match["entity_id"] == "P001" and people[1].possible_match["gap_min"] == 40
    assert "possibly the same person as P001" in people[1].summary()


def test_no_soft_link_for_vague_or_conflicting_clothing_or_far_zone_or_long_gap(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "00:01", "Person in dark clothing standing at main gate"))
    pipeline.process(frame_factory(2, "00:41", "Person in dark clothing standing at main gate"))   # vague
    pipeline.process(frame_factory(3, "01:00", "Person in red jacket standing at main gate"))
    pipeline.process(frame_factory(4, "01:40", "Person in blue jacket standing at main gate"))      # conflicting
    pipeline.process(frame_factory(5, "02:00", "Person in grey hoodie standing at warehouse door", zone="warehouse"))
    pipeline.process(frame_factory(6, "02:40", "Person in grey hoodie standing at main gate"))       # far zone
    pipeline.process(frame_factory(7, "03:00", "Person in green coat standing at main gate"))
    pipeline.process(frame_factory(8, "07:00", "Person in green coat standing at main gate"))       # > 3 h
    assert not [t for t in pipeline.tracker.tracks.values() if t.possible_match]
