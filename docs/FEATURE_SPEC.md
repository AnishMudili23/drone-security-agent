# Feature Spec: Drone Security Analyst Agent

## Problem
A docked drone patrols a fixed property every day and produces hours of video and telemetry. No owner or
guard watches all of it. The useful information is a handful of moments, such as *"a person loitered at the
gate at midnight"* or *"the same blue F150 came in twice today"*. Today those moments are found late,
if they are found at all.

## Value to property owners
**The agent watches every frame, remembers everything, tells you right away what needs attention, and
answers questions about your property in plain language.**

* **Automated 24/7 monitoring:** the agent reviews every frame, not just the clips a person happened to watch.
* **Real-time alerts with context:** a loitering person or a fence climber triggers an alert within
  seconds. The alert says what happened and what to do next, for example: hover, spotlight, notify guard.
* **Memory across the day:** the agent recognises repeat vehicles and visitors ("Blue Ford F150 entered
  twice today, 11:58 and 18:30"). A frame-by-frame motion alarm cannot do this.
* **Searchable history:** "show all truck events", "what happened between 00:00 and 03:00". This replaces
  scrubbing through video.
* **Fewer false alarms:** whitelisted household vehicles, daytime walkers and animals do not page anyone.
  Cooldowns stop the system from sending a flood of repeat alerts.
* **Drone safety:** the agent watches battery, altitude and geofence telemetry, and reports gaps in
  coverage while the drone recharges.

## Users
1. **Owner or resident:** gets the important alerts, asks follow-up questions, and reads the daily summary.
2. **Site guard or operator:** acts on the recommendations and queries the index during an incident.
3. **Integrator or admin:** tunes zones, night hours, known vehicles and thresholds in `config/property.json`.

## Key requirements
| # | Requirement | Acceptance criteria |
|---|---|---|
| R1 | **Detect and log** objects and events from each frame with time, zone and identity | "Blue Ford F150 spotted at garage, 12:00." logged. The same vehicle keeps one entity id across frames. |
| R2 | **Real-time rule-based alerts** for security and safety events, without alert storms | "Person loitering at main gate, 00:01." raised on that frame. A rule fires once per entity per cooldown window. Known vehicles do not alert. |
| R3 | **Frame-by-frame index** that can be queried by time, object, zone and meaning | `query truck` returns every F150 event. Time-window, zone and colour filters work. Semantic search finds "climbing fence" from "someone acting suspicious near the boundary". |
| R4 | **Context-aware agent** that answers follow-ups and summarises the video | Answers "What objects were in the video?" and "How many times did the F150 enter?" correctly, and produces a one-sentence day summary. |
| R5 | **Explainable alerts** | "Why was this classified as suspicious?" is answered from the rule's inputs, the evidence frame, detector agreement, the entity's history and the incident outcome. It never claims an action that was not logged. |
| R6 | **Safe, human-approved response** | A serious alert is worked by the incident team. No flight without a plan that Safety checked, a human approval, and a pre-flight re-check. A veto produces a ground response. |
| R7 | **Daily reports** | Daily, incident, vehicle, people and suspicious-activity summaries, each line traceable to an alert, incident or entity. |

## Non-goals (prototype)
* Licence plate reading, face recognition, and identifying individuals. These are a privacy and legal
  decision for the operator, not a default.
* Autonomous flight control. The agent *recommends* drone actions, and a human or the flight stack executes them.

## Success metrics
* Expected sample outputs reproduced exactly (see tests).
* 0 false alerts on routine patrol frames in the scenario.
* Pipeline at least 1,000 frames/s without the vector index. Measured 26 Nov: 1,354 frames/s at 20k frames,
  794 frames/s at 100k (below target at that size; still ~25,000x faster than VLM captioning, the real
  bottleneck). Index queries take 20–128 ms at 100k frames.
