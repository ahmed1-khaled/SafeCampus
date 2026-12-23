# SafeCampus AI - Person 7: Verification Agent

```
vision_agent.py (Person 6) --JSON per frame--> verification_agent.py (this) --JSON per verified track--> Policy Agent (Person 8)
```

**What it does:** follows each detection across several frames and tells the Policy Agent
whether it is `stable` or `needs_review`. One-or-two-frame detections are dropped.
It never decides an alert, never accuses anyone, never takes an action
(`human_review_required: true`, `automatic_action: false` on every event).

Standard library only. **No `pip install` needed.** Python 3.9+.

## Run

| What | Command |
|---|---|
| Listen for the Vision Agent (default, port 8001) | `python verification_agent.py` |
| ...and forward events to the Policy Agent | `python verification_agent.py --post-url http://localhost:8002/verified` |
| Replay Vision output from a file | `python verification_agent.py --input examples/sample_input.jsonl` |
| Pipe directly from the Vision Agent | `python vision_agent.py --video t.mp4 \| python verification_agent.py --stdin` |
| Custom thresholds | `python verification_agent.py --config config.example.json` |
| Also emit `closed` events | add `--emit-closed` |

Vision Agent side (Person 6), no code change needed:
`python vision_agent.py --post-url http://localhost:8001/detections`

Endpoints: `POST /detections` (one result or a JSON list), `GET /health`, `GET /stats`.
Without `--post-url`, events are printed to stdout as JSON lines.

## Rules (all tunable in `VerificationConfig`)

- Seen in **>= 3 of the last 5** processed frames -> verdict (`confirm_hits`, `window`).
- `stable` = hit ratio >= 0.6 **and** average confidence >= class threshold; else `needs_review`
  (`reason`: `intermittent_detection` / `low_confidence` / `intermittent_low_confidence`).
- One event per track (`new`); a `needs_review` track that later becomes stable sends one `upgraded`. Never downgraded.
- Track dies after 5 missed frames or 5 s without results; the same object coming back later = a new track.
- `smartphone` / `smartwatch` are look-alike classes: never reported, but a vape/cigarette box that overlaps
  a more confident phone box (IoU >= 0.6) is suppressed.
- `person` boxes only create anonymous IDs (`Person_01`, session-only) and `event_type: object_overlaps_person_box`.
  No face data, no names, no university IDs, no images are ever received or stored.
- Bad input (wrong types, NaN, boxes outside the image, duplicates, late frames, `model_error`) is counted
  in `/stats` and skipped. The agent does not crash.

## Contract with Person 8 (Policy Agent)

Schema: `docs/verification_schema.json`, example: `docs/example_output.json`.
Policy should look at: `class_name`, `status`, `reason`, `track_id`, `source_id`, `timestamp`,
`temp_person_id` (may be null), `detection_ref`. Treat `track_id` + `session_id` as the dedupe key.

## Notes for the team

- Vision `--skip-empty` works (gaps in `frame_id` are counted as misses), but plain Vision output without it is the most reliable.
- `max_gap_s` must be larger than the time between two Vision results (default 5 s).
- Thresholds are first guesses; tune `class_stable_conf` after Person 4 gives the PR curves.

## Tests

`python -m unittest discover -s tests -v`  (32 tests, no camera/weights needed; also runs under pytest)
