# SafeCampus AI Approved Categories

**Version:** `0.2-proposed`
**Status:** `proposed_pending_university_signature`
**Approved by:** SafeCampus AI team proposal (Person 8), pending university signature
**Date:** 2026-12-20

---

## Summary

| Category | Approved | Review Level | Confidence Threshold | Model Accuracy (mAP50-95) | Test Samples |
|---|---|---|---|---|---|
| `knife` | Yes | high | 0.35 | 0.19 | 16 |
| `suitcase` | Yes | medium | 0.40 | 0.29 | 51 |
| `cigarette` | Yes | low | 0.55 | 0.49 | 150 |
| `vape` | Yes | low | 0.60 | 0.61 | 185 |
| `torn_pants` | Yes (team demo) | low | 0.50 | 0.64 | 7 |
| `smartphone` | Yes (team demo) | low | 0.55 | not recorded | not recorded |
| `smartwatch` | Yes (team demo) | low | 0.70 | not recorded | not recorded |

---

## Review Levels

| Level | Review Time | Routed To |
|---|---|---|
| `high` | 10 minutes | dashboard, supervisor, security_office |
| `medium` | 30 minutes | dashboard, supervisor |
| `low` | 120 minutes | dashboard |

---

## Category Details

### knife

- **Definition:** A sharp object resembling a knife appears in the frame.
- **Approved:** Yes
- **Review level:** `high`
- **Confidence threshold:** 0.35
- **Model accuracy (mAP50-95):** 0.19 on 16 test samples
- **Rationale:** Provisionally approved. This is a safety category and review is urgent. The model is weak here, so the threshold is intentionally low.

### suitcase

- **Definition:** An abandoned or carried bag. Used to detect unattended items, not to classify people.
- **Approved:** Yes
- **Review level:** `medium`
- **Confidence threshold:** 0.40
- **Model accuracy (mAP50-95):** 0.29 on 51 test samples
- **Rationale:** Provisionally approved. Tied to unattended-item monitoring. Needs a time-based rule to define when an item counts as abandoned.

### cigarette

- **Definition:** Something resembling a cigarette in the hand or mouth.
- **Approved:** Yes
- **Review level:** `low`
- **Confidence threshold:** 0.55
- **Model accuracy (mAP50-95):** 0.49 on 150 test samples
- **Rationale:** Provisionally approved. Tied to the campus smoking policy.

### vape

- **Definition:** Something resembling an electronic smoking device.
- **Approved:** Yes
- **Review level:** `low`
- **Confidence threshold:** 0.60
- **Model accuracy (mAP50-95):** 0.61 on 185 test samples
- **Rationale:** Provisionally approved. Tied to the campus smoking policy. This is the model's strongest category.

### torn_pants, smartphone, smartwatch

- **Approved:** Yes, for the team demo, at review level `low`.
- **Pending:** The university has not signed any of these. They have no official definition yet, and `torn_pants` accuracy rests on only 7 test samples.

---

## Overall Model Performance

| Metric | Value |
|---|---|
| Precision | 0.649 |
| Recall | 0.666 |
| mAP50 | 0.665 |
| mAP50-95 | 0.378 |

> **Note:** The competition form targets are 85% recall and 80% precision. Current measurements are below both. Do **not** present these as achieved targets.

---

## If the University Approves a Different List

Edit the `approved` and `review_level` fields for each category in `rules.json`, then update `approved_by`, `approved_at`, and `policy_version`. No code changes are required.
