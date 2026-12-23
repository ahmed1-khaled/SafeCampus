# Architecture

SafeCampus is split into small processes so a model prediction is not treated as an alert by itself.

## Request flow

1. **Video input** — `vision/video_receiver.py` reads frames from a connected camera. For offline tests, `vision_agent.py --video` reads a saved clip instead.
2. **Vision agent** — `vision/vision_agent.py` calls the custom detector in `vision/inference.py` and, by default, a COCO-trained YOLO11 model for selected classes. It emits structured JSON containing source, frame, timestamp, model version and detections.
3. **Verification agent** — `verification/verification_agent.py` tracks detections over recent frames and emits a stable or review-needed event. It does not make the policy decision.
4. **Policy agent** — `policy/policy_agent.py` applies `policy/rules.json`, thresholds, approval flags and cooldowns. An eligible event is queued for the dashboard; filtered events are not sent.
5. **Dashboard** — `dashboard/app/` validates and stores alerts, exposes the API, and lets an authenticated reviewer inspect a case and save a decision.

```mermaid
flowchart TD
    V[Camera or local video] --> VA[Vision agent]
    VA -->|JSON detections per frame| T[Temporal verification]
    T -->|Verified track event| P[Policy agent]
    P -->|Eligible alert| API[Dashboard API]
    API --> DB[(SQLite locally / PostgreSQL with Compose)]
    API --> UI[Review dashboard]
    UI --> R[Human reviewer]
```

## Local endpoints

| Process | Default port | Purpose |
| --- | ---: | --- |
| Dashboard | 8000 | Review UI, alerts API and health endpoint |
| Verification agent | 8001 | Receives detections and emits verified track events |
| Policy agent | 8002 | Applies alert rules and forwards eligible alerts |

The launcher `run_all.py` starts the dashboard first, waits for health checks, starts policy and verification, then starts the vision process. It stops child processes when the launcher exits.

## Runtime data and secrets

On first local dashboard startup, keys and the SQLite database are created under `dashboard/.local/`. This folder is intentionally ignored by Git. The policy and vision agents read the role-specific keys from that local configuration. Do not commit it.

The live path sends detection metadata, not the captured frames, to the verification and policy services. The dashboard stores alert metadata and human review decisions. The bundled historical clip is a separate file in `media/`.

## Policy status

The example configuration is explicitly marked `proposed_pending_university_signature`. It is a configuration template and must not be treated as an approved institutional policy.
