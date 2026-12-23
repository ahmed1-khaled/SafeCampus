# Model notes

## Intended use

SafeCampus is an educational prototype for exploring an object-detection-to-review pipeline. It may help demonstrate frame-level detections and the importance of temporal verification and human review.

It is not intended to identify people, infer intent, automatically discipline anyone, or operate as the sole source of evidence in an incident.

## Components

- `vision/best.pt` — the custom-trained weights used by the primary detector.
- `vision/yolo11m.pt` — a COCO-trained YOLO11 checkpoint used by the default combined detector for selected classes such as knife and suitcase.
- `vision/inference.py` — class-specific confidence thresholds for primary detections.
- `verification/verification_agent.py` — temporal consistency checks before events reach policy.
- `policy/rules.json` — approved/unapproved class flags, confidence thresholds and cooldowns.

## Data and evaluation

The training dataset is not included in this repository. The scripts in `vision/` support dataset cleaning, training, inference and evaluation, but reproducing training requires the original dataset, its labels and the matching YOLO-format `data.yaml`.

The project's previous README notes report mAP50–95 values of 0.19 for knife and 0.29 for suitcase. The repository does not contain the original evaluation dataset or complete run artifacts needed to independently reproduce those numbers. Treat them as historical project notes, not a fresh benchmark or a guarantee of end-to-end performance.

## Known limitations

- Low-contrast, small or partially occluded objects can be missed or misclassified.
- Confidence scores are not probabilities that an incident occurred.
- Model output depends on lighting, camera angle, resolution and environment.
- The abandoned-suitcase duration rule is not implemented; a visible suitcase can be sent to review.
- The policy categories and thresholds are proposed and pending institutional approval.
- The bundled legacy clip predates the current package and is not a controlled test set.
- No real-world false-positive/false-negative rate is claimed by this repository.

## Human review and privacy

All outputs are for human review. The system must not automatically accuse, punish, or take action against a person. Person detections use temporary session-scoped identifiers only; the project does not implement face recognition. Deployments must follow local law, institutional approval, notice/consent requirements and a documented retention policy.
