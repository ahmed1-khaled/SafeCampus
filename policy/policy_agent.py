"""SafeCampus AI - Policy Agent (Person 8).

Verification Agent  ->  POST /verified (this)  ->  Dashboard POST /api/v1/alerts

Applies rules.json: approved category, confidence threshold, review level.
It only queues cases for HUMAN review. It never takes an action.
The dashboard key is read from the POLICY_KEY environment variable.
"""
import argparse
import json
import os
import queue
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dashboard" / "integration"))
from safecampus_client import send_alert  # noqa: E402


def safe_id(value, limit=64):
    """Make a string valid as a dashboard identifier ('droidcam:2' -> 'droidcam-2')."""
    text = re.sub(r"[^a-zA-Z0-9_.-]", "-", str(value)).lstrip("_.-")
    return text[:limit] or "camera"


class Policy:
    def __init__(self, rules):
        self.rules = rules
        self.sent = set()      # alert ids already queued
        self.last = {}         # (camera, category) -> time of last alert
        self.stats = {}
        self.lock = threading.Lock()

    def _count(self, key):
        self.stats[key] = self.stats.get(key, 0) + 1

    def decide(self, event, now=None):
        """Return a dashboard alert dict, or None if the rules filter the event out."""
        with self.lock:
            if event.get("event") not in ("new", "upgraded"):
                return None
            name = event["class_name"]
            rule = self.rules["categories"].get(name)
            if not rule or not rule["approved"]:
                self._count("not_approved")
                return None
            if event["stability"]["avg_confidence"] < rule["confidence_threshold"]:
                self._count("below_threshold")
                return None
            camera = safe_id(event["source_id"])
            session = safe_id(event["session_id"], 16)
            alert_id = safe_id(f"{camera[:24]}.{session}.{event['track_id']}")
            if alert_id in self.sent:
                self._count("duplicate_track")
                return None
            now = time.monotonic() if now is None else now
            cooldown = rule.get("cooldown_s", self.rules["default_cooldown_s"])
            if now - self.last.get((camera, name), -1e18) < cooldown:
                self._count("cooldown")
                return None
            self.sent.add(alert_id)
            self.last[(camera, name)] = now
            self._count("alerts")
            return {
                "alert_id": alert_id,
                "camera_id": camera,
                "detected_object": name,
                "event_type": safe_id(f"{event['event_type']}.{event['status']}"),
                "review_level": rule["review_level"],
                "timestamp": event["timestamp"],
                "temporary_person_id": event.get("temp_person_id"),
                "session_id": session,
            }


def deliver(outbox, url, key):
    """Send alerts to the dashboard; keep retrying while it is unreachable."""
    while True:
        alert = outbox.get()
        while True:
            try:
                send_alert(url, key, alert)
                print(f"DELIVERED {alert['alert_id']}", flush=True)
                break
            except HTTPError as e:
                if e.code < 500 and e.code != 429:   # retrying cannot fix this
                    print(f"REJECTED {alert['alert_id']}: HTTP {e.code}", flush=True)
                    break
                time.sleep(3)
            except Exception as e:
                print(f"dashboard unreachable ({type(e).__name__}), retrying", flush=True)
                time.sleep(3)
        outbox.task_done()


def main():
    ap = argparse.ArgumentParser(description="SafeCampus Policy Agent")
    ap.add_argument("--port", type=int, default=8002)
    ap.add_argument("--rules", default=str(HERE / "rules.json"))
    ap.add_argument("--dashboard-url", default="http://127.0.0.1:8000")
    ap.add_argument("--log", default=str(HERE / "alerts.jsonl"))
    args = ap.parse_args()
    key = os.environ.get("POLICY_KEY")
    if not key:
        raise SystemExit("Set POLICY_KEY (run_all.py does this for you).")
    policy = Policy(json.loads(Path(args.rules).read_text(encoding="utf-8")))
    outbox = queue.Queue()
    threading.Thread(target=deliver, args=(outbox, args.dashboard_url, key), daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _reply(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._reply(200, {"status": "ok", "stats": policy.stats, "pending": outbox.unfinished_tasks})

        def do_POST(self):
            if self.path != "/verified":
                return self._reply(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 100_000:
                    raise ValueError
                alert = policy.decide(json.loads(self.rfile.read(length)))
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._reply(400, {"error": "bad event"})
            if alert:
                with open(args.log, "a", encoding="utf-8") as f:
                    f.write(json.dumps(alert) + "\n")
                outbox.put(alert)
            self._reply(200, {"alert": bool(alert)})

    print(f"Policy Agent on http://127.0.0.1:{args.port}/verified", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
