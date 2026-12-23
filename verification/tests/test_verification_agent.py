"""Tests for the Verification Agent. Standard library only:

    python -m unittest discover -s tests -v      (or: python -m pytest tests)
"""
import io
import json
import os
import sys
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from verification_agent import (VerificationAgent, VerificationConfig, make_handler,  # noqa: E402
                                run_jsonl, iou)

T0 = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)


def result(fid, dets=(), source="cam1", status=None, dt=None, size=(640, 480)):
    """Build a Vision Agent result the way vision_agent.py does."""
    dets = [{"class_name": c, "confidence": conf, "bbox": list(b)} for c, conf, b in dets]
    if status is None:
        status = "ok" if dets else "no_detections"
    ts = T0 + timedelta(seconds=(fid * 0.1 if dt is None else dt))
    return {"source_id": source, "frame_id": fid, "timestamp": ts.isoformat(), "status": status,
            "image_size": {"width": size[0], "height": size[1]}, "inference_ms": 20.0,
            "model_version": "best.pt", "error": None, "detections": dets}


KNIFE = (100, 100, 160, 220)


def feed(agent, frames):
    out = []
    for r in frames:
        out += agent.process_result(r)
    return out


class TemporalRules(unittest.TestCase):
    def test_single_frame_is_dropped(self):
        a = VerificationAgent()
        ev = feed(a, [result(1, [("knife", 0.9, KNIFE)])] + [result(i) for i in range(2, 12)])
        self.assertEqual(ev, [])
        self.assertEqual(a.stats["discarded_unconfirmed"], 1)

    def test_consistent_detection_is_stable(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("knife", 0.8, KNIFE)]) for i in range(1, 6)])
        self.assertEqual(len(ev), 1)                       # exactly one event per track
        e = ev[0]
        self.assertEqual((e["event"], e["status"], e["reason"]), ("new", "stable", "consistent_detection"))
        self.assertEqual(e["class_name"], "knife")
        self.assertEqual(e["detection_ref"]["first_frame_id"], 1)
        self.assertEqual(e["detection_ref"]["last_frame_id"], 3)   # reported when confirmed
        self.assertTrue(e["human_review_required"])
        self.assertFalse(e["automatic_action"])

    def test_low_confidence_needs_review(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("vape", 0.30, KNIFE)]) for i in range(1, 5)])
        self.assertEqual([e["status"] for e in ev], ["needs_review"])
        self.assertEqual(ev[0]["reason"], "low_confidence")

    def test_intermittent_needs_review_then_upgrades(self):
        a = VerificationAgent()
        frames = [result(1, [("suitcase", 0.9, KNIFE)]), result(2), result(3, [("suitcase", 0.9, KNIFE)]),
                  result(4), result(5, [("suitcase", 0.9, KNIFE)])]
        # hits 1,3,5 inside a window of 5 -> ratio 0.6 -> stable immediately
        ev = feed(a, frames)
        self.assertEqual(ev[0]["status"], "stable")

        a = VerificationAgent(VerificationConfig(window=6, confirm_hits=3, stable_hit_ratio=0.7))
        frames = [result(1, [("suitcase", 0.9, KNIFE)]), result(2), result(3, [("suitcase", 0.9, KNIFE)]),
                  result(4), result(5, [("suitcase", 0.9, KNIFE)])]
        ev = feed(a, frames)
        self.assertEqual((ev[0]["status"], ev[0]["reason"]), ("needs_review", "intermittent_detection"))
        more = feed(a, [result(i, [("suitcase", 0.9, KNIFE)]) for i in range(6, 12)])
        self.assertEqual([(e["event"], e["status"]) for e in more], [("upgraded", "stable")])
        self.assertEqual(feed(a, [result(i, [("suitcase", 0.9, KNIFE)]) for i in range(12, 20)]), [])

    def test_track_survives_short_gap_but_not_long_one(self):
        a = VerificationAgent()
        frames = [result(i, [("knife", 0.8, KNIFE)]) for i in range(1, 4)]
        frames += [result(i) for i in range(4, 7)]                       # 3 misses < max_age
        frames += [result(i, [("knife", 0.8, KNIFE)]) for i in range(7, 10)]
        ev = feed(a, frames)
        self.assertEqual(len(ev), 1)                                     # same track, no 2nd alert
        a = VerificationAgent()
        frames = [result(i, [("knife", 0.8, KNIFE)]) for i in range(1, 4)]
        frames += [result(i) for i in range(4, 12)]                      # 8 misses > max_age
        frames += [result(i, [("knife", 0.8, KNIFE)]) for i in range(12, 15)]
        ev = feed(a, frames)
        self.assertEqual([e["track_id"] for e in ev], ["knife-001", "knife-002"])

    def test_moving_small_object_keeps_its_track(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("cigarette", 0.6, (100 + 14 * i, 100, 122 + 14 * i, 110))])
                      for i in range(1, 7)])
        self.assertEqual(len(ev), 1)
        self.assertEqual(a.snapshot()["sources"]["cam1"]["active_tracks"], 1)

    def test_two_objects_two_tracks(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("knife", 0.8, (10, 10, 60, 90)), ("knife", 0.8, (400, 300, 460, 400))])
                      for i in range(1, 5)])
        self.assertEqual(sorted(e["track_id"] for e in ev), ["knife-001", "knife-002"])

    def test_sources_are_independent(self):
        a = VerificationAgent()
        frames = []
        for i in range(1, 5):
            frames.append(result(i, [("knife", 0.8, KNIFE)], source="camA"))
            frames.append(result(i, source="camB"))
        ev = feed(a, frames)
        self.assertEqual({e["source_id"] for e in ev}, {"camA"})

    def test_skip_empty_gaps_count_as_misses(self):
        # Vision run with --skip-empty: empty frames are never sent, ids jump.
        a = VerificationAgent()
        ids = [1, 2, 3, 10, 11, 12]                                      # long absence in between
        ev = feed(a, [result(i, [("knife", 0.8, KNIFE)], dt=i * 0.1) for i in ids])
        self.assertEqual([e["track_id"] for e in ev], ["knife-001", "knife-002"])

    def test_every_n_stride_does_not_create_false_misses(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("knife", 0.8, KNIFE)]) for i in range(3, 30, 3)])
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["status"], "stable")


class FalsePositiveFilters(unittest.TestCase):
    def test_phone_wins_over_vape_on_same_box(self):
        a = VerificationAgent()
        frames = [result(i, [("vape", 0.45, KNIFE), ("smartphone", 0.90, KNIFE)]) for i in range(1, 8)]
        self.assertEqual([e["class_name"] for e in feed(a, frames)], ["smartphone"])
        self.assertEqual(a.stats_by_class["vape"]["suppressed_conflict"], 7)
        self.assertEqual(a.snapshot()["sources"]["cam1"]["active_tracks"], 1)

    def test_context_classes_are_never_reported(self):
        a = VerificationAgent(VerificationConfig(
            monitored_classes=["vape"], context_classes=["smartphone"]))
        self.assertEqual(feed(a, [result(i, [("smartphone", 0.95, KNIFE)]) for i in range(1, 8)]), [])

    def test_unknown_class_ignored(self):
        a = VerificationAgent()
        self.assertEqual(feed(a, [result(i, [("banana", 0.95, KNIFE)]) for i in range(1, 8)]), [])
        self.assertEqual(a.stats_by_class["banana"]["ignored_class"], 7)

    def test_class_name_normalisation(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("Torn Pants", 0.9, KNIFE)]) for i in range(1, 5)])
        self.assertEqual(ev[0]["class_name"], "torn_pants")


class Robustness(unittest.TestCase):
    def test_garbage_never_raises(self):
        a = VerificationAgent()
        junk = [None, 5, "x", [], {}, {"source_id": "c"}, {"source_id": "c", "frame_id": "1"},
                {"source_id": "c", "frame_id": True}, {"source_id": "c", "frame_id": -1},
                {"source_id": "c", "frame_id": 1, "status": "weird"},
                {"source_id": "c", "frame_id": 1, "detections": "no"},
                {"source_id": "", "frame_id": 1}]
        for j in junk:
            self.assertEqual(a.process_result(j), [])
        self.assertEqual(a.stats["internal_errors"], 0)

    def test_bad_detections_are_dropped_not_fatal(self):
        a = VerificationAgent()
        bad = [{"class_name": "knife", "confidence": 2, "bbox": [0, 0, 10, 10]},
               {"class_name": "knife", "confidence": float("nan"), "bbox": [0, 0, 10, 10]},
               {"class_name": "knife", "confidence": 0.9, "bbox": [10, 10, 5, 5]},
               {"class_name": "knife", "confidence": 0.9, "bbox": [0, 0, 10]},
               {"class_name": "knife", "confidence": 0.9, "bbox": ["a", 0, 1, 2]},
               {"class_name": "knife", "confidence": 0.9, "bbox": [700, 500, 800, 600]},  # outside image
               {"confidence": 0.9, "bbox": [0, 0, 10, 10]}, "oops", 7]
        r = result(1)
        r["detections"] = bad
        r["status"] = "ok"
        self.assertEqual(a.process_result(r), [])
        self.assertEqual(a.stats["internal_errors"], 0)
        self.assertEqual(a.stats["bad_detections"], len(bad))

    def test_vision_errors_are_neutral(self):
        a = VerificationAgent()
        frames = [result(1, [("knife", 0.8, KNIFE)]), result(2, [("knife", 0.8, KNIFE)]),
                  result(3, status="model_error"), result(4, status="invalid_frame"),
                  result(5, [("knife", 0.8, KNIFE)])]
        ev = feed(a, frames)
        self.assertEqual(len(ev), 1)   # 2 error frames neither helped nor hurt the track

    def test_duplicates_and_late_frames_ignored(self):
        a = VerificationAgent()
        feed(a, [result(5, [("knife", 0.8, KNIFE)]), result(5, [("knife", 0.8, KNIFE)]),
                 result(4, [("knife", 0.8, KNIFE)])])
        self.assertEqual(a.stats["duplicate_frames"], 1)
        self.assertEqual(a.stats["late_frames"], 1)

    def test_stream_restart_starts_new_session(self):
        a = VerificationAgent()
        feed(a, [result(i, [("knife", 0.8, KNIFE)]) for i in range(100, 105)])
        old = a.snapshot()["sources"]["cam1"]["session_id"]
        ev = feed(a, [result(i, [("knife", 0.8, KNIFE)], dt=1000 + i * 0.1) for i in range(1, 5)])
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["track_id"], "knife-001")
        self.assertNotEqual(ev[0]["session_id"], old)
        self.assertEqual(a.stats["stream_restart"], 1)

    def test_time_gap_expires_tracks(self):
        a = VerificationAgent()
        feed(a, [result(i, [("knife", 0.8, KNIFE)]) for i in range(1, 5)])
        feed(a, [result(5, dt=60)])
        self.assertEqual(a.snapshot()["sources"]["cam1"]["active_tracks"], 0)
        self.assertEqual(a.stats["stream_gap"], 1)

    def test_missing_timestamp_is_ok(self):
        a = VerificationAgent()
        frames = [result(i, [("knife", 0.8, KNIFE)]) for i in range(1, 5)]
        for f in frames:
            f.pop("timestamp")
        self.assertEqual(len(feed(a, frames)), 1)

    def test_bounded_memory(self):
        a = VerificationAgent(VerificationConfig(max_tracks_per_source=5))
        dets = [("knife", 0.8, (i * 30, 10, i * 30 + 20, 40)) for i in range(20)]
        feed(a, [result(1, dets, size=(1000, 480))])
        self.assertEqual(a.snapshot()["sources"]["cam1"]["active_tracks"], 5)

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            VerificationAgent(VerificationConfig(window=3, confirm_hits=4))


class PersonPrivacy(unittest.TestCase):
    PERSON = (50, 50, 300, 450)

    def test_anonymous_person_link(self):
        a = VerificationAgent()
        frames = [result(i, [("person", 0.9, self.PERSON), ("cigarette", 0.7, (120, 100, 150, 115))])
                  for i in range(1, 6)]
        ev = feed(a, frames)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["temp_person_id"], "Person_01")
        self.assertEqual(ev[0]["event_type"], "object_overlaps_person_box")

    def test_person_alone_is_never_an_event(self):
        a = VerificationAgent()
        self.assertEqual(feed(a, [result(i, [("person", 0.95, self.PERSON)]) for i in range(1, 10)]), [])

    def test_no_person_no_id(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("knife", 0.8, KNIFE)]) for i in range(1, 5)])
        self.assertIsNone(ev[0]["temp_person_id"])
        self.assertEqual(ev[0]["event_type"], "object_detected")

    def test_ids_reset_with_a_new_session(self):
        a = VerificationAgent()
        feed(a, [result(i, [("person", 0.9, self.PERSON)]) for i in range(100, 104)])
        ev = feed(a, [result(i, [("person", 0.9, self.PERSON), ("knife", 0.8, (120, 100, 160, 200))],
                             dt=500 + i * .1) for i in range(1, 5)])
        self.assertEqual(ev[0]["temp_person_id"], "Person_01")   # counter restarted

    def test_output_has_no_identity_or_image_fields(self):
        a = VerificationAgent()
        ev = feed(a, [result(i, [("person", 0.9, self.PERSON), ("knife", 0.8, (120, 100, 160, 200))])
                      for i in range(1, 6)])
        text = json.dumps(ev).lower()
        for forbidden in ("name", "face", "student", "university_id", "embedding", "image_data", "base64"):
            self.assertNotIn(f'"{forbidden}"', text)


class Interfaces(unittest.TestCase):
    def test_jsonl_skips_non_result_lines(self):
        a = VerificationAgent()
        lines = [json.dumps({"event": "stream_health", "fps_average": 30}), "not json", ""]
        lines += [json.dumps(result(i, [("knife", 0.8, KNIFE)])) for i in range(1, 5)]
        out = []
        run_jsonl(a, io.StringIO("\n".join(lines)), out.append)
        self.assertEqual(len(out), 1)
        self.assertEqual(a.stats["non_result_lines"], 1)
        self.assertEqual(a.stats["unparsable_lines"], 1)

    def test_http_endpoint(self):
        a = VerificationAgent()
        out = []
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(a, out.append))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{port}"
            def post(body, raw=False):
                data = body if raw else json.dumps(body).encode()
                req = urllib.request.Request(base + "/detections", data=data, method="POST",
                                             headers={"Content-Type": "application/json"})
                try:
                    return urllib.request.urlopen(req, timeout=3).status
                except urllib.error.HTTPError as e:
                    return e.code
            for i in range(1, 5):
                self.assertEqual(post(result(i, [("knife", 0.8, KNIFE)])), 200)
            self.assertEqual(post(b"{broken", raw=True), 400)
            self.assertEqual(post([result(5), result(6)]), 200)       # batch
            self.assertEqual(len(out), 1)
            self.assertEqual(json.load(urllib.request.urlopen(base + "/health"))["status"], "ok")
            self.assertIn("stats", json.load(urllib.request.urlopen(base + "/stats")))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_events_are_json_serialisable_and_follow_schema_keys(self):
        a = VerificationAgent(VerificationConfig(emit_closed=True))
        ev = feed(a, [result(i, [("knife", 0.8, KNIFE)]) for i in range(1, 5)] +
                  [result(i) for i in range(5, 14)])
        self.assertEqual([e["event"] for e in ev], ["new", "closed"])
        required = {"schema_version", "verification_id", "event", "status", "reason", "reason_text",
                    "source_id", "session_id", "track_id", "class_name", "event_type", "temp_person_id",
                    "timestamp", "first_seen", "stability", "detection_ref", "model_version",
                    "human_review_required", "automatic_action"}
        for e in ev:
            json.dumps(e)
            self.assertTrue(required <= set(e), required - set(e))

    def test_iou_helper(self):
        self.assertAlmostEqual(iou([0, 0, 10, 10], [0, 0, 10, 10]), 1.0)
        self.assertEqual(iou([0, 0, 10, 10], [20, 20, 30, 30]), 0.0)


if __name__ == "__main__":
    unittest.main()
