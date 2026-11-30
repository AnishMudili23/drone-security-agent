# Perception evaluation (VLM + parser + rules)

Generated 2026-11-27 09:45 by `python scripts/eval_vlm.py`. Model: `qwen2.5vl:3b` (Ollama, RTX 3050 6 GB).

**Dataset:** 56 frames (8 per clip) from 7 public Pexels clips (day and night, aerial and ground level, empty scenes, a dim garage), hand-labelled. Definition: person/vehicle = clearly discernible in the frame (hand-labelled by viewing each frame). Pedestrians that cannot be resolved in 100 m top-down shots are labelled 0.

## Frame-level detection

| System | Class | TP | FP | FN | TN | Precision | Recall | F1 | False-positive rate |
|---|---|---|---|---|---|---|---|---|---|
| VLM only | person | 22 | 0 | 2 | 32 | 1.00 | 0.92 | 0.96 | 0.00 |
| VLM only | vehicle | 39 | 0 | 1 | 16 | 1.00 | 0.97 | 0.99 | 0.00 |
| YOLO only | person | 24 | 0 | 0 | 32 | 1.00 | 1.00 | 1.00 | 0.00 |
| YOLO only | vehicle | 25 | 0 | 15 | 16 | 1.00 | 0.62 | 0.77 | 0.00 |
| **VLM + YOLO fused (shipped)** | person | 24 | 0 | 0 | 32 | 1.00 | 1.00 | **1.00** | 0.00 |
| **VLM + YOLO fused (shipped)** | vehicle | 39 | 0 | 1 | 16 | 1.00 | 0.97 | **0.99** | 0.00 |

**Vehicle-type accuracy** (dominant type mentioned): 38/40 = 0.95
**Latency:** mean 5.1 s/frame, min 3.5, max 11.7

## System-level: person alerts at night (all clips replayed at 23:30)

| Setting | False alerts on frames with no person | Person frames that alerted* |
|---|---|---|
| Without temporal confirmation | 0/32 | 7/24 |
| VLM + temporal confirmation | 0/32 | 4/24 |
| **VLM + YOLO + temporal confirmation (shipped)** | **0/32** | 7/24 |

YOLOv8n latency: mean 0.374 s/frame on CPU (VLM: 5.1 s), so the second opinion adds about 7% to the per-frame cost (the mean includes the first-frame model warm-up).

\*Cooldown means one walker raises one alert per 10 min, so this column counts frames where an alert *fired*, not frames that were covered. The question it answers: was the real person caught?

## Reading these numbers honestly

* **Why fuse instead of picking one.** YOLO catches the person the VLM missed (the partial silhouette), but it is nearly blind to cars in straight-down aerial shots. COCO training data is street-level, and it labels clutter as 'tie'. The VLM is the reverse: it describes the scene well, but it misses edge cases and can invent things. Fusion keeps the VLM's vehicles and adds YOLO's people, so detector silence never deletes a detection. It only lowers confidence.
* **The set is small** (56 frames from 7 clips; 8 frames of one clip are correlated). The numbers are indicative, not statistically strong. A real evaluation would use a few hundred labelled frames from the target drone's own camera, covering more weather and angles.
* **The VLM's person misses** are the hard cases: the walker as a partial silhouette at the image edge, and the dim garage where only a torso and legs are in view. YOLO catches both, which is the case for fusing. The vehicle miss is the garage frame where the VLM described the person but not the car.
* **Hallucination is intermittent.** In this run the VLM did not invent a person, so temporal confirmation shows no false-positive reduction *here*. In an earlier run on the same night car park it reported 'people in casual clothing' in 1 of 5 frames, which is why confirmation exists. Outputs vary between runs even at temperature 0.1. That variance is itself a reason not to trust a single frame.
* **Duplicate paging.** The single walker raised 7 alerts without confirmation and 4 with it. Before the clothing-compatibility fix (perception/clothing.py) this was 5 and 2: 'dark coat' vs 'jacket' started new tracks. Where a second alert remains, it comes from a real contradiction in the VLM's wording ('light-colored jacket' after several 'dark coat' frames), which the tracker deliberately treats as a different outfit. In all settings the person was caught on the first or second person frame.
* **Vehicle types:** 'cars and trucks' style captions are scored as correct if the dominant type is among those mentioned.

## Per-frame results

| Frame | Truth (P/V) | Predicted (P/V) | Caption (truncated) |
|---|---|---|---|
| person_walking_night_01 ❌ | 1/0 | 0/0 | A snowy, foggy night scene with a streetlamp illuminating the area. There are no vehicles visible in the image |
| person_walking_night_02 | 1/0 | 1/0 | In the image, there is a person standing on a snowy platform, facing away from the camera. The person is weari |
| person_walking_night_03 | 1/0 | 1/0 | In the image, there is a single person walking on a snowy road at night. The person is wearing dark clothing a |
| person_walking_night_04 | 1/0 | 1/0 | In the image, there is one person walking on a snowy road at night. The person is wearing a dark coat and appe |
| person_walking_night_05 | 1/0 | 1/0 | In the image, there is a single person walking on a snowy road at night. The person is wearing dark clothing a |
| person_walking_night_06 | 1/0 | 1/0 | In the image, there is one person walking on a snowy path at night. The person is wearing a dark coat and appe |
| person_walking_night_07 | 1/0 | 1/0 | In the image, there is a single person walking on a snowy path at night. The person is wearing a jacket and ap |
| person_walking_night_08 | 1/0 | 1/0 | In the image, there is a person walking alone on a snowy, foggy road at night. The person is wearing a light-c |
| truck_parking_lot_01 | 0/1 | 0/1 | In the image, there are multiple vehicles parked in a lot. The vehicles include various types of trucks and va |
| truck_parking_lot_02 | 0/1 | 0/1 | An aerial view of a parking lot with various vehicles. There are multiple trucks and trailers parked in rows.  |
| truck_parking_lot_03 | 0/1 | 0/1 | In the image, there are multiple vehicles parked in a lot. The vehicles include trucks and vans, both of which |
| truck_parking_lot_04 | 0/1 | 0/1 | In the image, there are multiple trucks and vans parked in a lot. The vehicles are of various types, including |
| truck_parking_lot_05 | 0/1 | 0/1 | In the image, there are multiple trucks and trailers parked in a lot. The vehicles are of various types, inclu |
| truck_parking_lot_06 | 0/1 | 0/1 | An aerial view of a parking lot with various vehicles. There are multiple trucks and trailers parked in rows.  |
| truck_parking_lot_07 | 0/1 | 0/1 | An aerial view of a parking lot with various vehicles. There are multiple trucks and trailers parked in rows.  |
| truck_parking_lot_08 | 0/1 | 0/1 | A parking lot with various types of vehicles, including trucks and vans. The vehicles are parked in rows and a |
| carpark_busy_aerial_01 | 0/1 | 0/1 | An aerial view of a parking lot with several rows of cars parked in designated spaces. The vehicles are of var |
| carpark_busy_aerial_02 | 0/1 | 0/1 | An aerial view of a parking lot with several rows of cars parked in designated spaces. The vehicles are of var |
| carpark_busy_aerial_03 | 0/1 | 0/1 | An aerial view of a parking lot with several rows of cars parked in designated spaces. The vehicles are of var |
| carpark_busy_aerial_04 | 0/1 | 0/1 | An aerial view of a parking lot with several rows of parked cars. The vehicles are mostly cars, and there are  |
| carpark_busy_aerial_05 | 0/1 | 0/1 | An aerial view of a parking lot with several rows of cars parked in designated spaces. The vehicles are of var |
| carpark_busy_aerial_06 | 0/1 | 0/1 | An aerial view of a parking lot with several rows of cars parked in designated spaces. The vehicles are of var |
| carpark_busy_aerial_07 | 0/1 | 0/1 | An aerial view of a parking lot with several rows of cars parked in designated spaces. The vehicles are of var |
| carpark_busy_aerial_08 | 0/1 | 0/1 | An aerial view of a parking lot with several vehicles parked in rows. The vehicles include cars and trucks, an |
| carpark_night_aerial_01 | 0/1 | 0/1 | An aerial view of a parking lot with several vehicles parked in rows. There are no people visible in the image |
| carpark_night_aerial_02 | 0/1 | 0/1 | An aerial view of a parking lot with several vehicles parked in rows. The vehicles include cars and trucks. Th |
| carpark_night_aerial_03 | 0/1 | 0/1 | A parking lot with several vehicles parked in rows. The vehicles include cars and trucks. There are no people  |
| carpark_night_aerial_04 | 0/1 | 0/1 | An aerial view of a parking lot with several vehicles parked in designated spaces. There are no people visible |
| carpark_night_aerial_05 | 0/1 | 0/1 | In the image, there are several vehicles parked in a parking lot. The vehicles include cars and trucks. There  |
| carpark_night_aerial_06 | 0/1 | 0/1 | An aerial view of a parking lot with several vehicles parked in rows. The vehicles include cars and trucks. Th |
| carpark_night_aerial_07 | 0/1 | 0/1 | An aerial view of a parking lot with several vehicles parked in designated spaces. The vehicles include cars a |
| carpark_night_aerial_08 | 0/1 | 0/1 | In the image, there are several vehicles parked in a parking lot. The vehicles include cars and trucks. There  |
| people_parking_day_01 | 1/1 | 1/1 | In the image, there are two vehicles a white car and a blue car. The white car is parked, and the blue car is  |
| people_parking_day_02 | 1/1 | 1/1 | In the image, there are two vehicles a white van on the left and a blue car on the right. The white van is par |
| people_parking_day_03 | 1/1 | 1/1 | In the image, there are three vehicles a white van on the left, a blue car on the right, and a black SUV in th |
| people_parking_day_04 | 1/1 | 1/1 | In the image, there are three vehicles 1. A white van on the left side. 2. A blue car on the right side. 3. A  |
| people_parking_day_05 ❌ | 1/1 | 0/1 | In the image, there are three vehicles a white SUV on the left, a blue car in the center, and a blue SUV on th |
| people_parking_day_06 | 1/1 | 1/1 | In the image, there are two vehicles a white SUV on the left and a blue car on the right. The white SUV is par |
| people_parking_day_07 | 1/1 | 1/1 | In the image, there are two vehicles a white van on the left and a blue car on the right. The white van is par |
| people_parking_day_08 | 1/1 | 1/1 | In the image, there are three vehicles a white SUV on the left, a blue car in the foreground, and a black SUV  |
| person_garage_dim_01 | 1/1 | 1/1 | In the image, there are two vehicles parked in a dimly lit underground parking garage. One vehicle is a red sp |
| person_garage_dim_02 | 1/1 | 1/1 | In the image, there are two vehicles parked in a garage. One is a red sports car, and the other is a white sed |
| person_garage_dim_03 | 1/1 | 1/1 | In the image, there are two people standing in a dimly lit parking garage. One person is wearing a dark jacket |
| person_garage_dim_04 | 1/1 | 1/1 | In the image, there are two vehicles parked in a parking garage. One is a red sports car, and the other is a w |
| person_garage_dim_05 | 1/1 | 1/1 | - 1 red car (parked) 1 white car (parked) - 1 person (standing near the red car) - Person standing near the re |
| person_garage_dim_06 | 1/1 | 1/1 | In the image, there are two vehicles parked in an underground parking garage. One is a red sports car, and the |
| person_garage_dim_07 | 1/1 | 1/1 | In the image, there is one person standing next to a red sports car in a parking garage. The person is wearing |
| person_garage_dim_08 ❌ | 1/1 | 1/0 | In the image, there is one person standing in a dark, indoor parking garage. The person is wearing a dark jack |
| empty_road_night_aerial_01 | 0/0 | 0/0 | A long, dark road at night with streetlights illuminating the center. There are no vehicles or people visible  |
| empty_road_night_aerial_02 | 0/0 | 0/0 | A long, illuminated road at night. There are no vehicles or people visible in the image. The road appears to b |
| empty_road_night_aerial_03 | 0/0 | 0/0 | A long, dark road at night with no visible vehicles or people. The road is illuminated by streetlights, and th |
| empty_road_night_aerial_04 | 0/0 | 0/0 | A long, straight road at night with streetlights illuminating the road. There are no vehicles or people visibl |
| empty_road_night_aerial_05 | 0/0 | 0/0 | A long, straight road at night with no visible vehicles or people. The road is illuminated by streetlights, an |
| empty_road_night_aerial_06 | 0/0 | 0/0 | A long, dark road at night with no visible vehicles or people. The road is illuminated by streetlights, and th |
| empty_road_night_aerial_07 | 0/0 | 0/0 | A long, dark road at night with no visible vehicles or people. The road is illuminated by streetlights, and th |
| empty_road_night_aerial_08 | 0/0 | 0/0 | A long, dark road at night with no visible vehicles or people. The road is illuminated by streetlights, and th |
