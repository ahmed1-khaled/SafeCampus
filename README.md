# SafeCampus AI

SafeCampus is a campus-safety prototype that connects object detection, temporal verification, configurable policy rules, and a review dashboard. It is built to surface cases for a person to review, not to make decisions about people automatically.

![Python](https://img.shields.io/badge/Python-3.12-blue)
![Computer Vision](https://img.shields.io/badge/Computer%20Vision-YOLO11-2ea44f)
![API](https://img.shields.io/badge/API-FastAPI-009688)
![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)
![Status](https://img.shields.io/badge/status-research%20prototype-orange)
![Tests](https://github.com/ahmed1-khaled/SafeCampus/actions/workflows/tests.yml/badge.svg)

> **Important:** This is a research and demonstration project, not a validated campus-security product. Detection quality varies by class and environment. Every alert needs human review.

## What it does

- Runs a custom YOLO model alongside a COCO-trained model for selected classes.
- Checks detections across multiple frames before passing an event to the policy layer.
- Applies editable confidence thresholds, approval flags, and cooldowns.
- Sends eligible events to a local FastAPI dashboard for review.
- Tracks camera heartbeats separately from alert activity.
- Includes a demo mode, a recorded pre-update model clip, and tests for the policy, verification, and dashboard components.

## The pipeline

```mermaid
flowchart LR
    A[Camera or video] --> B[Vision agent]
    B --> C[Temporal verification]
    C --> D[Policy rules]
    D -->|Eligible event| E[Review dashboard]
    E --> F[Human decision]
```

The vision agent reports detections; the verification agent checks their stability; the policy agent filters them; and the dashboard stores cases and human review decisions. A detection alone does not trigger an automatic action.

## Screenshots

The dashboard screenshot below shows the review interface. Use **Demo data** to explore the interface without connecting a camera.

![SafeCampus review dashboard](docs/assets/dashboard.png)

A short clip from an earlier version of the model is available in [`media/legacy-model-demo.mp4`](media/legacy-model-demo.mp4). It is included as a historical demo, not as an evaluation of the current release.

## Run it on Windows

### 1. Requirements

- Python 3.12
- Git (optional, if you downloaded the ZIP)
- A compatible camera/DroidCam for live input, or a local video file for testing
- Internet access on first setup to install Python packages

### 2. Set up the environment

Open PowerShell in the repository root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks activation, call the interpreter directly instead:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Run the full pipeline with the included video

This uses the bundled legacy clip as an input to the current pipeline. Inference requires both weight files in `vision/`.

```powershell
python run_all.py --no-browser --video media/legacy-model-demo.mp4 --every-n 3
```

The dashboard and two local API agents start first. The video preview opens while frames are processed. Press **Q** in the preview to stop processing the video; the dashboard stays available for review. Press **Ctrl+C** in the terminal to stop the remaining services.

To use a connected camera instead:

```powershell
python run_all.py --index 2
```

Change the index to match your camera. Use `--device 0` to request the first CUDA GPU when a compatible PyTorch/CUDA setup is installed; otherwise omit it to use the default device.

### 4. Try the dashboard on its own

This is the quickest way to inspect the UI. It uses example data and does not require the vision models or a camera.

```powershell
cd dashboard
..\.venv\Scripts\python.exe run.py --demo
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Stop the service with **Ctrl+C**.

For a double-click launcher on Windows, run `dashboard/start_demo.bat`. For the live dashboard, use `dashboard/start.bat`.

## Tests

Install the application dependencies and test tools:

```powershell
pip install -r dashboard/requirements.txt pytest httpx
```

From the repository root, run the verification and policy tests:

```powershell
python -m pytest -q tests/test_policy.py verification/tests
```

Then run the dashboard tests:

```powershell
cd dashboard
..\.venv\Scripts\python.exe -m pytest -q tests
```

The tests do not require a camera or model inference. See [docs/TESTING.md](docs/TESTING.md) for component-level checks and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the request flow.

## Repository layout

| Path | Purpose |
| --- | --- |
| `vision/` | YOLO inference, camera/video input, training and evaluation scripts |
| `verification/` | Temporal track verification and JSON event contract |
| `policy/` | Editable alert rules, cooldown logic and policy tests |
| `dashboard/` | FastAPI API, review UI, database migrations, Docker configuration and tests |
| `tests/` | Policy unit tests |
| `media/` | Historical model demo clip |
| `docs/` | Architecture, model notes and testing instructions |

## Model files and training data

- `vision/best.pt` is the project's custom-trained model.
- `vision/yolo11m.pt` is the COCO-trained YOLO11 model.
- The original training dataset is not included. The training and evaluation scripts are kept in `vision/`, but retraining requires a dataset in YOLO format and a `data.yaml` file.
- See [docs/MODEL_CARD.md](docs/MODEL_CARD.md) for known limitations and intended use.

## Privacy and limitations

The live pipeline is designed not to save incoming camera frames or video. The included demo clip is a separate historical recording. Person detections are anonymous and session-scoped; there is no face-recognition component. Do not use the system as the sole basis for disciplinary or safety decisions.

The rules in `policy/rules.json` are marked as proposed and pending institutional approval. The existing project notes report weaker results for some classes, and the full original training dataset is not part of this repository. The abandoned-bag duration rule is not implemented; a visible suitcase can be enough to enter the review flow depending on the policy configuration.

## Licensing

This repository is released under the GNU Affero General Public License v3.0 (AGPL-3.0); see `LICENSE`. The pipeline uses Ultralytics YOLO code and model weights, which Ultralytics identifies as AGPL-3.0 by default unless a separate Enterprise agreement applies. Review [Ultralytics' official licensing terms](https://www.ultralytics.com/license) before reusing or deploying this project. This repository also includes separately licensed third-party assets; their notices remain alongside the assets. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

Maintained by **Ahmed Khaled**. The project preserves the separate components and existing team documentation.
