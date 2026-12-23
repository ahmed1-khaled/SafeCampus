# Testing and smoke checks

## Unit tests

Run from the repository root after installing the dashboard requirements and development tools.

```powershell
python -m pytest -q tests/test_policy.py verification/tests
cd dashboard
..\.venv\Scripts\python.exe -m pytest -q tests
```

Policy and verification tests do not need a camera or model weights. Dashboard tests use a temporary test database and check the local API and review behavior.

## Dashboard-only smoke check

```powershell
cd dashboard
..\.venv\Scripts\python.exe run.py --demo
```

With the service running, check the `/health` endpoint and open the dashboard root path in the browser. Demo events are separate from live alerts.

## End-to-end video smoke check

From the repository root:

```powershell
python run_all.py --no-browser --video media/legacy-model-demo.mp4 --every-n 3
```

This exercises both model files and the local services. The first run may be slower while model and framework files are loaded. Use `--no-preview` after the video options if you want a headless pass, for example:

```powershell
python run_all.py --no-browser --video media/legacy-model-demo.mp4 --every-n 5 --no-preview
```

A successful process exit is not a claim of model accuracy; it only confirms that the input could be processed by the configured pipeline. Save new evaluation metrics only when the dataset split and test conditions are known and reproducible.
