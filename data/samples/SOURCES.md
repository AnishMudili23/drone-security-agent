# Sample footage sources

All clips are free stock videos from [Pexels](https://www.pexels.com), used under the
[Pexels License](https://www.pexels.com/license/) (free to use, no attribution required; credited anyway).
The `.mp4` files are git-ignored (download them again with the commands below). The `.jpg` stills
in this folder are single mid-clip frames, downscaled to 640x360, and are used by the live VLM test.

| File | Pexels page | What it shows | Used as zone / time |
|---|---|---|---|
| `videos/truck_parking_lot.mp4` | https://www.pexels.com/video/truck-moving-through-the-parking-lot-18372583/ | aerial, truck stop with rows of trucks and trailers | parking_lot, 14:00 |
| `videos/carpark_busy_aerial.mp4` | https://www.pexels.com/video/drone-shot-of-a-busy-carpark-4196207/ | aerial, busy car park | parking_lot, 09:30 |
| `videos/carpark_night_aerial.mp4` | https://www.pexels.com/video/aerial-footage-of-a-parking-lot-during-night-time-9782492/ | top-down, lit car park at night | parking_lot, 23:10 |
| `videos/person_walking_night.mp4` | https://www.pexels.com/video/person-walking-at-night-11839720/ | one person walking a snowy path at night | main_gate, 23:40 |
| `videos/people_parking_day.mp4` | https://www.pexels.com/video/people-walking-in-the-parking-lot-4609915/ | daylight, people walking among parked cars | parking_lot, 14:00 |
| `videos/person_garage_dim.mp4` | https://www.pexels.com/video/person-walking-in-a-parking-lot-7700719/ | dim parking garage, one person partly behind cars | garage, 22:30 |
| `videos/empty_road_night_aerial.mp4` | https://www.pexels.com/video/an-aerial-footage-of-an-empty-road-at-night-15014976/ | aerial, empty road at night (no people) | driveway, 02:00 |

```bash
cd data/samples/videos
curl -L -o truck_parking_lot.mp4    https://videos.pexels.com/video-files/18372583/18372583-hd_1280_720_30fps.mp4
curl -L -o carpark_busy_aerial.mp4  https://videos.pexels.com/video-files/4196207/4196207-hd_1280_720_24fps.mp4
curl -L -o carpark_night_aerial.mp4 https://videos.pexels.com/video-files/9782492/9782492-hd_1280_720_24fps.mp4
curl -L -o person_walking_night.mp4 https://videos.pexels.com/video-files/11839720/11839720-hd_1280_720_25fps.mp4
curl -L -o people_parking_day.mp4    https://videos.pexels.com/video-files/4609915/4609915-hd_1280_720_24fps.mp4
curl -L -o person_garage_dim.mp4     https://videos.pexels.com/video-files/7700719/7700719-hd_1280_720_24fps.mp4
curl -L -o empty_road_night_aerial.mp4 https://videos.pexels.com/video-files/15014976/15014976-hd_1280_720_24fps.mp4
```

The clips have no telemetry, so `--zone` and `--start` tell the agent which property zone and time of day
each clip stands for. For example, the night walker is replayed as "someone at the main gate at 23:40".
