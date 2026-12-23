import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "policy"))
from policy_agent import Policy  # noqa: E402

RULES = json.loads((ROOT / "policy/rules.json").read_text(encoding="utf-8"))


def event(name="knife", conf=0.62, track="knife-001", kind="new"):
    return {"event": kind, "class_name": name, "status": "stable", "source_id": "droidcam:2",
            "session_id": "abc123", "track_id": track, "event_type": "object_detected",
            "temp_person_id": None, "timestamp": "2026-12-21T10:00:00+00:00",
            "stability": {"avg_confidence": conf}}


def test_alert_fields():
    a = Policy(RULES).decide(event())
    assert a["camera_id"] == "droidcam-2" and a["review_level"] == "high"


def test_rules_filter():
    p = Policy(RULES)
    assert p.decide(event("torn_pants", 0.49)) is None
    assert p.decide(event("vape", 0.59)) is None
    assert p.decide(event(kind="closed")) is None


def test_below_then_upgraded():
    p = Policy(RULES)
    assert p.decide(event("vape", 0.50)) is None
    assert p.decide(event("vape", 0.70, kind="upgraded"))


def test_duplicate_and_cooldown():
    p = Policy(RULES)
    assert p.decide(event(), now=0)
    assert p.decide(event(kind="upgraded"), now=100) is None
    assert p.decide(event(track="knife-002"), now=5) is None
    assert p.decide(event(track="knife-003"), now=11)


def test_clothing_phone_watch_are_queued():
    for name in ("torn_pants", "smartphone", "smartwatch"):
        assert Policy(RULES).decide(event(name, 0.80, track=name + "-001"))
