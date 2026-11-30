"""Caption -> detection parsing."""
import pytest

from drone_agent.perception import CaptionParser


@pytest.fixture(scope="module")
def parser(cfg):
    return CaptionParser(cfg)


def one(parser, text, zone="driveway"):
    dets = parser.parse(text, zone)
    assert len(dets) == 1, dets
    return dets[0]


def test_vehicle_make_model_colour_and_type(parser):
    d = one(parser, "Frame 1: Blue Ford F150 pickup truck entering through main gate")
    assert d.object_type == "vehicle"
    assert d.label == "blue ford f150"
    assert d.attributes["vehicle_type"] == "truck"
    assert d.action == "entering"
    assert d.zone == "main_gate"
    assert d.display_label == "Blue Ford F150"


def test_model_alone_infers_make(parser):
    d = one(parser, "Silver Camry parked at garage")
    assert d.label == "silver toyota camry" and d.zone == "garage" and d.action == "parked"


def test_f_150_spelling_variants(parser):
    assert one(parser, "blue ford F-150 at gate").label == "blue ford f150"


def test_person_with_clothing_and_loitering(parser):
    d = one(parser, "Person in dark hoodie loitering near main gate")
    assert d.object_type == "person"
    assert d.attributes["clothing"] == "dark hoodie"
    assert d.action == "loitering"
    assert d.zone == "main_gate"


def test_counts_people(parser):
    d = one(parser, "Two people standing at warehouse door")
    assert d.count == 2 and d.zone == "warehouse" and d.action == "standing"


def test_negation_produces_no_detections(parser):
    assert parser.parse("Garage door closed, no vehicles outside", "garage") == []
    assert parser.parse("Main gate closed, no activity", "main_gate") == []
    assert parser.parse("Perimeter fence intact, nobody around", "perimeter_fence") == []


def test_multiple_objects_in_one_frame(parser):
    dets = parser.parse("Red Honda Civic parked in parking lot, two people walking toward warehouse", "parking_lot")
    types = sorted(d.object_type for d in dets)
    assert types == ["person", "vehicle"]
    people = next(d for d in dets if d.object_type == "person")
    # "toward warehouse" is a destination, not the current location
    assert people.zone == "parking_lot"


def test_vehicle_flags_across_clauses(parser):
    d = one(parser, "Black SUV with no visible plates idling at main gate, headlights off")
    assert d.attributes.get("no_plates") and d.attributes.get("lights_off")
    assert d.action == "idling"


def test_courier_and_package(parser):
    dets = parser.parse("White delivery van stopped at main gate; courier carrying package", "main_gate")
    kinds = {d.object_type for d in dets}
    assert kinds == {"vehicle", "person", "package"}
    van = next(d for d in dets if d.object_type == "vehicle")
    assert van.label == "white delivery van"
    courier = next(d for d in dets if d.object_type == "person")
    assert courier.display_label == "Courier"


def test_orphan_clause_action_attaches_to_previous_object(parser):
    d = one(parser, "Person in red jacket, loitering near the garage", "driveway")
    assert d.action == "loitering" and d.zone == "garage"


def test_zone_falls_back_to_telemetry(parser):
    assert one(parser, "Dog sniffing around", "backyard").zone == "backyard"


def test_animal(parser):
    d = one(parser, "Deer grazing near perimeter fence")
    assert d.object_type == "animal" and d.label == "deer" and d.zone == "perimeter_fence"


# ---- regression cases from real Qwen2.5-VL captions of public Pexels clips ----------
from drone_agent.perception.vlm import clean_caption  # noqa: E402


def _real(parser, raw, zone="parking_lot"):
    return parser.parse(clean_caption(raw), zone)


def test_real_caption_repeated_mentions_merge_into_one_group(parser):
    dets = _real(parser, "The image shows an aerial view of a large parking lot filled with various types of trucks "
                         "and vehicles. There are numerous white, red, and blue trucks parked in rows, some with "
                         "trailers attached. The trucks are of different sizes, including long-haul trucks, box "
                         "trucks, and flatbed trucks. The vehicles are stationary, and there are no visible people.")
    assert len(dets) == 1  # no duplicate truck groups, no "box" package, no people
    d = dets[0]
    assert d.attributes["vehicle_type"] == "truck" and d.count >= 8 and d.action == "parked"
    assert d.attributes["colors"] == ["blue", "red", "white"] and d.attributes["color"] is None


def test_real_caption_markdown_and_negated_vehicles(parser):
    dets = _real(parser, "**Security Log:** - **Vehicles:** No vehicles are visible in the image. - **People:** One "
                         "person is walking on the road. - **Clothing:** The person is wearing a dark coat and hat.",
                 "main_gate")
    assert [d.object_type for d in dets] == ["person"]
    assert dets[0].count == 1 and dets[0].action == "walking"


def test_real_caption_negated_action_and_any_vehicles(parser):
    dets = _real(parser, "There is one person walking on a snowy path at night. The person is wearing a jacket. The "
                         "person is not carrying anything and is not interacting with any vehicles.", "driveway")
    assert [d.object_type for d in dets] == ["person"] and dets[0].action == "walking"


def test_negation_scope_does_not_swallow_following_action(parser):
    d = one(parser, "Black SUV with no visible plates idling at main gate")
    assert d.action == "idling" and d.attributes.get("no_plates")


def test_plural_acronym_display(parser):
    d = _real(parser, "Several SUVs parked in the parking lot")[0]
    assert d.display_label == "3 SUVs" and d.count == 3


def test_parked_cars_in_parking_lot_at_night_are_not_alerted(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "23:10", "Several cars parked in the parking lot", zone="parking_lot"))
    assert r.alerts == []
    r2 = pipeline.process(frame_factory(2, "23:12", "A car entering the parking lot", zone="parking_lot"))
    assert [a.rule_id for a in r2.alerts] == ["UNKNOWN_VEHICLE_NIGHT"]


def test_negation_spans_coordinated_nouns(parser):
    assert _real(parser, "A snowy, nighttime scene with a streetlight illuminating a path. There are no vehicles or "
                         "people visible in the image.", "main_gate") == []
    assert parser.parse("No cars, trucks or people at the gate", "main_gate") == []


def test_field_labels_and_empty_of(parser):
    caps = ["Vehicles: Numerous cars and trucks are parked in the lot. People: No people are visible in the image. "
            "Direction: No vehicles are entering or leaving the lot.",
            "There are multiple trucks and trailers parked in a parking lot. The parking lot is empty of people."]
    for c in caps:
        assert not [d for d in _real(parser, c) if d.object_type == "person"], c


def test_verbless_vehicle_mention_in_parking_lot_at_night_not_alerted(pipeline, frame_factory):
    r = pipeline.process(frame_factory(1, "23:10", "The vehicles include cars and trucks.", zone="parking_lot"))
    assert r.alerts == []


def test_empty_adjective_is_not_negation(parser):
    assert one(parser, "An empty truck parked at the garage").attributes["vehicle_type"] == "truck"


def test_specific_vehicle_type_beats_generic_word(parser):
    dets = _real(parser, "An aerial view of a parking lot with several vehicles parked in rows. "
                         "The vehicles include cars and trucks.")
    types = {d.attributes["vehicle_type"] for d in dets}
    assert types == {"car", "truck"}
    d = _real(parser, "There are several vehicles parked. The vehicles are mostly cars.")[0]
    assert d.attributes["vehicle_type"] == "car"


# ---- Stage-1 audit regressions -------------------------------------------------------
def test_two_indefinite_people_are_counted_separately(parser):
    d = one(parser, "A man and a woman walking near the gate")
    assert d.object_type == "person" and d.count == 2


def test_repeated_definite_mention_is_same_person(parser):
    d = one(parser, "There is one person walking on the path. The person is wearing a dark jacket.")
    assert d.count == 1 and d.attributes["clothing"] == "dark jacket"


def test_differently_dressed_people_stay_separate(parser):
    dets = parser.parse("Person in red jacket standing at the gate, person in blue jacket walking", "main_gate")
    assert sorted(d.attributes["clothing"] for d in dets) == ["blue jacket", "red jacket"]


def test_delivery_driver_is_a_person(parser):
    dets = parser.parse("A delivery driver dropped a parcel at the front door", "front_door")
    person = next(d for d in dets if d.object_type == "person")
    assert person.display_label == "Delivery driver" and any(d.object_type == "package" for d in dets)


# ---- scenery mentions are not locations (real Qwen2.5-VL captions, person_walking_night) ----------
def test_background_fence_does_not_move_the_walker(parser):
    # verbatim eval caption: this used to put the walker at the perimeter fence -> RESTRICTED_ZONE alert
    cap = ("In the image, there is one person walking on a snowy road at night. The person is wearing a dark "
           "coat and appears to be moving forward. The road is illuminated by streetlights, and there are no "
           "other vehicles visible. The setting appears to be a residential area with snow-covered ground and "
           "a fence on the right side. The person is walking away from the camera.")
    assert [d.zone for d in parser.parse(cap, "main_gate")] == ["main_gate"]


def test_hedged_setting_guess_does_not_move_the_walker(parser):
    cap = ("In the image, there is a person walking alone on a snowy, foggy road at night. The person is wearing a "
           "light-colored jacket and dark pants. The surroundings suggest a residential area, possibly a street "
           "or a driveway. There are no vehicles visible in the image.")
    assert [d.zone for d in parser.parse(cap, "main_gate")] == ["main_gate"]


def test_located_mentions_still_set_the_zone(parser):
    assert parser.parse("A person climbing the fence on the left side", "main_gate")[0].zone == "perimeter_fence"
    assert parser.parse("Person possibly loitering near the garage", "main_gate")[0].zone == "garage"
    assert parser.parse("The place is a parking lot. Two cars parked", "main_gate")[0].zone == "parking_lot"


def test_count_before_field_label_word_is_kept():
    """Real qwen2.5vl:3b wording (people_parking_day): "there are two vehicles: a white car ...". The label stripper
    turned it into "there are two a white car", losing the noun that carries the count."""
    from drone_agent.perception.vlm import clean_caption
    out = clean_caption("In the image, there are two vehicles: a white car on the left and a blue car on the right.")
    assert "two vehicles a white car" in out
    assert clean_caption("Vehicles: two trucks. People: No people are visible.") == "Two trucks. No people are visible."
    assert clean_caption("There are 3 people: two adults and a child.").startswith("There are 3 people two adults")
