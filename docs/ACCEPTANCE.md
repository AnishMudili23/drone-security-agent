# End-to-end acceptance test

Run 2026-11-27 10:14 by `python scripts/acceptance_e2e.py` on `person_walking_night.mp4` (live models: qwen2.5vl:3b, qwen2.5:7b-instruct, YOLOv8n; RTX 3050 6 GB). One uninterrupted process, from video to a question about what was done.

**Result: 11/11 stages passed.**

Stages 1-7 run inside one frame-by-frame loop; their total is shown on stage 3 (perception).

| # | Stage | Result | Evidence | Time |
|---|---|---|---|---|
| 1 | telemetry | PASS | 6 simulated telemetry records (GPS, altitude, battery, zone) attached; zones ['driveway', 'main_gate'] (video mode takes the zone from the caption when it names one) | 0.0 s |
| 2 | video | PASS | 6 frames sampled every 4 s from person_walking_night.mp4 | 1.6 s |
| 3 | perception | PASS | 6/6 VLM captions, 5 YOLO boxes; 12.8 s/frame (VLM + YOLO + pipeline + incident team) | 77.1 s |
| 4 | tracking | PASS | person track ids: ['P001'] | 0.0 s |
| 5 | indexing | PASS | 6 frames, 5 detections indexed; semantic top hit frame 5 | 0.5 s |
| 6 | alert | PASS | NIGHT_PERSON(high) | 0.0 s |
| 7 | agents | PASS | incident INC-f3e749: parallel gather=True, threat high, plan check ok=True | 0.0 s |
| 8 | human | PASS | paused before any flight (0 flight commands); resumed after a simulated restart and approved by acceptance-operator | 0.2 s |
| 9 | safety+action | PASS | pre-flight ok=True; outcome executed; drone API: fly_to, record | 0.0 s |
| 10 | memory | PASS | incident record in the index: executed | 0.0 s |
| 11 | Q&A | PASS | tools ['explain_alert({"alert": "23:40 HIGH Person in dark coat detected at main gate during night hours"})', 'get_incidents({"start": "23:40", "end": "23:40", "status": "executed"})'] | 58.4 s |

**Q: Why was the alert at 23:40 raised?**

> The alert at 23:40 was raised due to the rule NIGHT_PERSON, which triggers on any confirmed person during night hours. The evidence shows a person in a dark coat walking near the main gate during the night. The person detector agreed with a high confidence level (0.95). The entity P001 has been seen multiple times walking near the main gate since 23:40. The incident was handled with a high threat level, and the drone responded by flying to the area, recording the incident, and notifying the security team. The recommended next step is to verify the identity via the live feed and notify the on-call guard if the person is not recognized.

**Q: Did the drone respond to the person at the main gate?**

> The drone responded to the person at the main gate by flying to the area and recording the incident. The incident was approved by the acceptance-operator.
