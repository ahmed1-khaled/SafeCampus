"""
SafeCampus AI - Person 7: Verification Agent.

    Vision Agent (Person 6)  ->  Verification Agent (this file)  ->  Policy Agent (Person 8)
    one JSON result / frame      temporal verification               one JSON event / verified track

What it does
------------
The Vision Agent reports what YOLO saw in a SINGLE frame. A single frame is
noisy, so this agent follows each detection over several frames and answers
one question: "is this detection stable enough to hand to the Policy Agent?"

  * stable        -> seen consistently, with decent confidence
  * needs_review  -> seen, but flickering and/or low confidence: a human
                     should look at it before anyone relies on it

A detection seen in only one or two frames is silently dropped (counted in the
stats). Nothing here decides that something is an alert, nothing here accuses
anyone, and no automatic action is ever taken: every output carries
human_review_required=true and automatic_action=false.

Privacy
-------
  * Standard library only; no images, frames or video are ever received/stored.
  * No face recognition. "person" boxes are only used to hand out anonymous,
    session-only IDs (Person_01 ...) and to say "this object overlaps that
    person's box". The ID is not an identity and is forgotten when the track
    ends, the stream restarts, or the process stops.
  * Everything lives in memory and is bounded in size.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
import urllib.request
import uuid
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

SCHEMA_VERSION = "1.0"
VALID_VISION_STATUS = {"ok", "no_detections", "invalid_frame", "model_error"}
MAX_BODY_BYTES = 2_000_000


# ----------------------------------------------------------------------------
# configuration
# ----------------------------------------------------------------------------
@dataclass
class VerificationConfig:
    """All tunable numbers live here (or in a JSON file passed with --config)."""

    # Temporal rule: a track is reported once it was seen in >= confirm_hits of
    # the last `window` processed frames.
    window: int = 5
    confirm_hits: int = 3
    # "stable" needs hit_ratio >= stable_hit_ratio AND avg confidence >= the
    # class threshold below; otherwise the track is "needs_review".
    stable_hit_ratio: float = 0.6
    default_stable_conf: float = 0.50
    class_stable_conf: Dict[str, float] = field(default_factory=lambda: {
        "knife": 0.35, "suitcase": 0.45, "cigarette": 0.35,
        "vape": 0.45, "torn_pants": 0.50, "smartphone": 0.55, "smartwatch": 0.70,
    })
    # Detections below these confidences are ignored before tracking.
    min_conf: float = 0.20
    class_min_conf: Dict[str, float] = field(default_factory=dict)

    # A track dies after this many consecutive processed frames without a match
    # or when no result arrives for max_gap_s seconds (stream drop / restart).
    max_age: int = 5
    max_gap_s: float = 5.0

    # Matching a detection to an existing track (same class only).
    iou_match: float = 0.15
    dist_ratio: float = 0.75        # fallback: centre distance <= ratio * track-box diagonal

    # Classes.
    monitored_classes: List[str] = field(default_factory=lambda: [
        "knife", "suitcase", "cigarette", "vape", "torn_pants",
        "smartphone", "smartwatch"])
    # Look-alike classes: never reported, only used to suppress confusions.
    # Empty by default: phones and watches are monitored classes now, and
    # overlapping monitored detections are still resolved by confidence.
    context_classes: List[str] = field(default_factory=list)
    person_classes: List[str] = field(default_factory=lambda: ["person"])
    conflict_iou: float = 0.60
    person_overlap: float = 0.30    # share of the object box that must lie inside the person box
    person_min_hits: int = 2        # a person box must persist this long before it gets an ID

    min_box_area: float = 4.0
    max_tracks_per_source: int = 200
    max_sources: int = 64
    emit_closed: bool = False       # also emit {"event": "closed"} when a reported track ends

    def stable_conf(self, cls: str) -> float:
        return float(self.class_stable_conf.get(cls, self.default_stable_conf))

    def floor_conf(self, cls: str) -> float:
        return float(self.class_min_conf.get(cls, self.min_conf))

    def validate(self) -> "VerificationConfig":
        if self.window < 1 or self.confirm_hits < 1 or self.confirm_hits > self.window:
            raise ValueError("need 1 <= confirm_hits <= window")
        if not 0 <= self.stable_hit_ratio <= 1:
            raise ValueError("stable_hit_ratio must be in [0, 1]")
        if self.max_age < 0 or self.max_gap_s <= 0:
            raise ValueError("max_age >= 0 and max_gap_s > 0 required")
        return self

    @classmethod
    def from_json(cls, path: str) -> "VerificationConfig":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        known = set(cls.__dataclass_fields__)
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        return cls(**data).validate()


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_ts(value: Any) -> Optional[float]:
    """ISO-8601 string -> epoch seconds, or None if it cannot be parsed."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def norm_class(name: Any) -> str:
    return str(name).strip().lower().replace(" ", "_").replace("-", "_")


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def iou(a: List[float], b: List[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def inside_share(obj: List[float], container: List[float]) -> float:
    """Fraction of `obj`'s area that lies inside `container`."""
    ix = max(0.0, min(obj[2], container[2]) - max(obj[0], container[0]))
    iy = max(0.0, min(obj[3], container[3]) - max(obj[1], container[1]))
    area = (obj[2] - obj[0]) * (obj[3] - obj[1])
    return (ix * iy) / area if area > 0 else 0.0


def centre(b: List[float]) -> Tuple[float, float]:
    return (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0


def diag(b: List[float]) -> float:
    return math.hypot(b[2] - b[0], b[3] - b[1])


@dataclass
class Det:
    cls: str
    conf: float
    bbox: List[float]


# ----------------------------------------------------------------------------
# tracks
# ----------------------------------------------------------------------------
class Track:
    def __init__(self, tid: str, cls: str, det: Det, frame_id: int, ts: str, t: float,
                 window: int, image_size: Dict[str, int]):
        self.tid = tid
        self.cls = cls
        self.bbox = det.bbox
        self.window: deque = deque(maxlen=window)   # conf if seen, None if missed
        self.window.append(det.conf)
        self.hits = 1
        self.misses = 0                             # consecutive
        self.max_conf = det.conf
        self.first_frame = self.last_frame = frame_id
        self.first_ts = self.last_ts = ts
        self.first_t = self.last_t = t
        self.image_size = image_size
        self.emitted: Optional[str] = None          # None | needs_review | stable
        self.persons: Counter = Counter()
        self.person_id: Optional[str] = None        # display ID (persons only)

    def hit(self, det: Det, frame_id: int, ts: str, t: float, image_size: Dict[str, int]) -> None:
        self.bbox = det.bbox
        self.window.append(det.conf)
        self.hits += 1
        self.misses = 0
        self.max_conf = max(self.max_conf, det.conf)
        self.last_frame, self.last_ts, self.last_t = frame_id, ts, t
        self.image_size = image_size

    def miss(self) -> None:
        self.window.append(None)
        self.misses += 1

    # window statistics -------------------------------------------------
    def window_hits(self) -> int:
        return sum(1 for v in self.window if v is not None)

    def hit_ratio(self) -> float:
        return self.window_hits() / len(self.window) if self.window else 0.0

    def avg_conf(self) -> float:
        seen = [v for v in self.window if v is not None]
        return sum(seen) / len(seen) if seen else 0.0


class SourceState:
    """Everything remembered about ONE video source (kept in memory only)."""

    def __init__(self, source_id: str):
        self.source_id = source_id
        self.session_id = uuid.uuid4().hex[:8]
        self.tracks: Dict[str, Track] = {}
        self.persons: Dict[str, Track] = {}
        self.counters: Counter = Counter()
        self.person_counter = 0
        self.last_frame_id: Optional[int] = None
        self.last_t: Optional[float] = None
        self.stride: Optional[int] = None


# ----------------------------------------------------------------------------
# the agent
# ----------------------------------------------------------------------------
class VerificationAgent:
    def __init__(self, config: Optional[VerificationConfig] = None):
        self.cfg = (config or VerificationConfig()).validate()
        self.sources: Dict[str, SourceState] = {}
        self.stats: Counter = Counter()
        self.stats_by_class: Dict[str, Counter] = {}
        self.last_error: Optional[str] = None
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- public
    def process_result(self, result: Any) -> List[Dict[str, Any]]:
        """Consume ONE Vision Agent result; return the verification events it caused.

        Never raises: malformed input is counted in stats and ignored.
        """
        with self._lock:
            try:
                return self._process(result)
            except Exception as e:  # last line of defence: the stream must survive
                self.stats["internal_errors"] += 1
                self.last_error = f"{type(e).__name__}: {e}"[:200]
                return []

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "stats": dict(self.stats),
                "by_class": {k: dict(v) for k, v in self.stats_by_class.items()},
                "sources": {
                    sid: {"active_tracks": len(s.tracks), "session_id": s.session_id,
                          "last_frame_id": s.last_frame_id}
                    for sid, s in self.sources.items()},
                "last_error": self.last_error,
            }

    # --------------------------------------------------------------- internals
    def _bump(self, key: str, cls: Optional[str] = None) -> None:
        self.stats[key] += 1
        if cls:
            self.stats_by_class.setdefault(cls, Counter())[key] += 1

    def _reject(self, why: str) -> List[Dict[str, Any]]:
        self._bump("rejected_results")
        self.last_error = why
        return []

    def _process(self, result: Any) -> List[Dict[str, Any]]:
        cfg = self.cfg
        # ---- 1. validate the envelope --------------------------------------
        if not isinstance(result, dict):
            return self._reject("result is not a JSON object")
        sid = result.get("source_id")
        fid = result.get("frame_id")
        if not isinstance(sid, str) or not sid:
            return self._reject("missing source_id")
        if isinstance(fid, bool) or not isinstance(fid, int) or fid < 0:
            return self._reject("frame_id must be a non-negative integer")
        status = result.get("status", "ok")
        if status not in VALID_VISION_STATUS:
            return self._reject(f"unknown status {status!r}")
        dets_raw = result.get("detections", [])
        if not isinstance(dets_raw, list):
            return self._reject("detections must be a list")
        self._bump("results_received")

        if status in ("invalid_frame", "model_error"):
            # The model told us nothing about this frame: neither a hit nor a miss.
            self._bump("vision_" + status)
            return []

        ts_raw = result.get("timestamp")
        ts = ts_raw if isinstance(ts_raw, str) and ts_raw else utc_now()
        t = parse_ts(ts)
        if t is None:
            t = time.time()
            ts = utc_now()
        size = result.get("image_size") if isinstance(result.get("image_size"), dict) else {}
        width = size.get("width") if _is_num(size.get("width")) else 0
        height = size.get("height") if _is_num(size.get("height")) else 0
        image_size = {"width": int(width), "height": int(height)}
        model_version = str(result.get("model_version", "unknown"))

        # ---- 2. per-source state, duplicates, restarts, gaps -------------
        src = self.sources.get(sid)
        events: List[Dict[str, Any]] = []
        if src is None:
            if len(self.sources) >= cfg.max_sources:
                return self._reject("too many distinct sources")
            src = self.sources[sid] = SourceState(sid)
        elif src.last_frame_id is not None:
            diff = fid - src.last_frame_id
            if diff == 0:
                self._bump("duplicate_frames")
                return []
            if diff < 0:
                if -diff <= cfg.window:      # slightly late / out-of-order frame
                    self._bump("late_frames")
                    return []
                events += self._reset_source(src, "stream_restart", model_version)
                src = self.sources[sid]
            elif src.last_t is not None and t - src.last_t > cfg.max_gap_s:
                events += self._reset_source(src, "stream_gap", model_version, keep_ids=True)

        missed = 0
        if src.last_frame_id is not None and fid > src.last_frame_id:
            diff = fid - src.last_frame_id
            if src.stride is None or diff < src.stride:
                src.stride = diff            # first gap never counted as "missing"
            elif src.stride > 0:
                missed = min(max(0, round(diff / src.stride) - 1), cfg.window + cfg.max_age)
        src.last_frame_id, src.last_t = fid, t

        # frames Vision did not send (e.g. --skip-empty) count as misses
        for _ in range(missed):
            events += self._age_tracks(src, set(), set(), model_version)

        # ---- 3. clean detections ---------------------------------------------
        monitored, context, persons = self._clean(dets_raw, image_size)
        monitored = self._suppress_conflicts(monitored, context)

        # ---- 4. persons first (anonymous IDs), then objects ----------------
        p_matched = self._match(src.persons, persons)
        p_seen: set = set()
        for tr_id, det in p_matched.items():
            tr = src.persons[tr_id]
            tr.hit(det, fid, ts, t, image_size)
            if tr.person_id is None and tr.hits >= cfg.person_min_hits:
                src.person_counter += 1
                tr.person_id = f"Person_{src.person_counter:02d}"
            p_seen.add(tr_id)
        for det in self._unmatched(persons, p_matched):
            if len(src.persons) < cfg.max_tracks_per_source:
                tid = f"_p{src.counters['_person_tracks'] + 1}"
                src.counters["_person_tracks"] += 1
                src.persons[tid] = Track(tid, "person", det, fid, ts, t, cfg.window, image_size)
                p_seen.add(tid)
        person_boxes = [(tr.person_id, tr.bbox) for tid, tr in src.persons.items()
                        if tid in p_seen and tr.person_id]

        o_matched = self._match(src.tracks, monitored)
        o_seen: set = set()
        for tr_id, det in o_matched.items():
            tr = src.tracks[tr_id]
            tr.hit(det, fid, ts, t, image_size)
            o_seen.add(tr_id)
            self._associate(tr, person_boxes)
        for det in self._unmatched(monitored, o_matched):
            if len(src.tracks) >= cfg.max_tracks_per_source:
                self._bump("dropped_track_limit", det.cls)
                continue
            src.counters[det.cls] += 1
            tid = f"{det.cls}-{src.counters[det.cls]:03d}"
            tr = Track(tid, det.cls, det, fid, ts, t, cfg.window, image_size)
            src.tracks[tid] = tr
            o_seen.add(tid)
            self._associate(tr, person_boxes)

        # ---- 5. misses, expiry, then verdicts for tracks that were seen ----
        events += self._age_tracks(src, o_seen, p_seen, model_version)
        for tid in sorted(o_seen):
            tr = src.tracks.get(tid)
            if tr is not None:
                ev = self._verdict(src, tr, model_version)
                if ev:
                    events.append(ev)
        return events

    # ---- detection cleaning ------------------------------------------------
    def _clean(self, raw: List[Any], image_size: Dict[str, int]):
        cfg = self.cfg
        mon, ctx, per = [], [], []
        mon_set, ctx_set, per_set = set(cfg.monitored_classes), set(cfg.context_classes), set(cfg.person_classes)
        W, H = image_size["width"], image_size["height"]
        for d in raw:
            if not isinstance(d, dict):
                self._bump("bad_detections")
                continue
            name, conf, box = d.get("class_name", d.get("class")), d.get("confidence"), d.get("bbox")
            if (name is None or not _is_num(conf) or not 0.0 <= conf <= 1.0
                    or not isinstance(box, (list, tuple)) or len(box) != 4
                    or not all(_is_num(v) for v in box)):
                self._bump("bad_detections")
                continue
            x1, y1, x2, y2 = (float(v) for v in box)
            if W > 0 and H > 0:   # clip to the image, then drop boxes that vanish
                x1, x2 = max(0.0, min(x1, W)), max(0.0, min(x2, W))
                y1, y2 = max(0.0, min(y1, H)), max(0.0, min(y2, H))
            if x2 <= x1 or y2 <= y1 or (x2 - x1) * (y2 - y1) < cfg.min_box_area:
                self._bump("bad_detections")
                continue
            cls = norm_class(name)
            if conf < cfg.floor_conf(cls):
                self._bump("below_min_conf", cls)
                continue
            det = Det(cls, float(conf), [x1, y1, x2, y2])
            if cls in mon_set:
                mon.append(det)
            elif cls in ctx_set:
                ctx.append(det)
            elif cls in per_set:
                det.cls = "person"
                per.append(det)
            else:
                self._bump("ignored_class", cls)
        return mon, ctx, per

    def _suppress_conflicts(self, mon: List[Det], ctx: List[Det]) -> List[Det]:
        """Drop a monitored detection when a different class sits on the same box
        with a higher confidence (phone-vs-vape, cigarette-vs-vape ...)."""
        thr = self.cfg.conflict_iou
        keep = []
        for d in mon:
            lost = any(o.conf > d.conf and iou(d.bbox, o.bbox) >= thr
                       for o in ctx + [m for m in mon if m is not d and m.cls != d.cls])
            if lost:
                self._bump("suppressed_conflict", d.cls)
            else:
                keep.append(d)
        return keep

    # ---- matching ------------------------------------------------------------
    def _match(self, tracks: Dict[str, Track], dets: List[Det]) -> Dict[str, Det]:
        """Greedy per-class matching. Returns {track_id: detection}."""
        cfg = self.cfg
        pairs = []
        for di, d in enumerate(dets):
            for tid, tr in tracks.items():
                if tr.cls != d.cls:
                    continue
                o = iou(tr.bbox, d.bbox)
                (cx, cy), (dx, dy) = centre(tr.bbox), centre(d.bbox)
                dist = math.hypot(cx - dx, cy - dy)
                if o >= cfg.iou_match or dist <= cfg.dist_ratio * max(diag(tr.bbox), 1.0):
                    pairs.append((-o, dist, di, tid))
        pairs.sort()
        used_d, out = set(), {}
        for _, _, di, tid in pairs:
            if di in used_d or tid in out:
                continue
            used_d.add(di)
            out[tid] = dets[di]
        return out

    @staticmethod
    def _unmatched(dets: List[Det], matched: Dict[str, Det]) -> List[Det]:
        taken = {id(d) for d in matched.values()}
        return [d for d in dets if id(d) not in taken]

    def _associate(self, tr: Track, person_boxes) -> None:
        best, best_share = None, self.cfg.person_overlap
        for pid, box in person_boxes:
            share = inside_share(tr.bbox, box)
            if share >= best_share:
                best, best_share = pid, share
        if best:
            tr.persons[best] += 1

    # ---- ageing ----------------------------------------------------------------
    def _age_tracks(self, src: SourceState, o_seen: set, p_seen: set, model_version: str):
        events = []
        for store, seen in ((src.persons, p_seen), (src.tracks, o_seen)):
            for tid in list(store):
                tr = store[tid]
                if tid in seen:
                    continue
                tr.miss()
                if tr.misses > self.cfg.max_age:
                    del store[tid]
                    if store is src.tracks:
                        ev = self._finish(src, tr, "track_lost", model_version)
                        if ev:
                            events.append(ev)
        return events

    def _reset_source(self, src: SourceState, why: str, model_version: str,
                      keep_ids: bool = False) -> List[Dict[str, Any]]:
        events = []
        for tr in list(src.tracks.values()):
            ev = self._finish(src, tr, why, model_version)
            if ev:
                events.append(ev)
        self._bump(why)
        if keep_ids:       # same session, just forget the old boxes
            src.tracks.clear()
            src.persons.clear()
            src.stride = None
        else:              # new session: counters and anonymous IDs start over
            self.sources[src.source_id] = SourceState(src.source_id)
        return events

    def _finish(self, src: SourceState, tr: Track, why: str, model_version: str):
        if tr.emitted is None:
            self._bump("discarded_unconfirmed", tr.cls)
            return None
        self._bump("closed_tracks", tr.cls)
        if not self.cfg.emit_closed:
            return None
        return self._event(src, tr, "closed", tr.emitted, "track_closed", why, model_version)

    # ---- verdict ---------------------------------------------------------------
    def _verdict(self, src: SourceState, tr: Track, model_version: str):
        cfg = self.cfg
        if tr.window_hits() < cfg.confirm_hits:
            return None
        ratio, avg = tr.hit_ratio(), tr.avg_conf()
        ok_ratio = ratio >= cfg.stable_hit_ratio
        ok_conf = avg >= cfg.stable_conf(tr.cls)
        if ok_ratio and ok_conf:
            status, code = "stable", "consistent_detection"
        else:
            status = "needs_review"
            code = ("intermittent_low_confidence" if not ok_ratio and not ok_conf
                    else "intermittent_detection" if not ok_ratio else "low_confidence")
        if tr.emitted is None:
            kind = "new"
        elif tr.emitted == "needs_review" and status == "stable":
            kind = "upgraded"
        else:
            return None                       # one alert per track; never downgrade
        tr.emitted = status
        self._bump("events_" + status, tr.cls)
        return self._event(src, tr, kind, status, code, None, model_version)

    REASONS = {
        "consistent_detection": "Detected in {hits}/{n} recent frames with average confidence {avg:.2f}.",
        "intermittent_detection": "Detected in only {hits}/{n} recent frames (flickering); needs a human look.",
        "low_confidence": "Detected steadily but average confidence {avg:.2f} is below {thr:.2f}; needs a human look.",
        "intermittent_low_confidence": "Flickering ({hits}/{n} frames) and low average confidence {avg:.2f}; needs a human look.",
        "track_closed": "Track ended ({why}).",
    }

    def _event(self, src, tr: Track, kind: str, status: str, code: str,
               why: Optional[str], model_version: str) -> Dict[str, Any]:
        n = len(tr.window)
        avg = tr.avg_conf()
        person = tr.persons.most_common(1)[0][0] if tr.persons else None
        text = self.REASONS[code].format(hits=tr.window_hits(), n=n, avg=avg,
                                         thr=self.cfg.stable_conf(tr.cls), why=why)
        return {
            "schema_version": SCHEMA_VERSION,
            "verification_id": f"ver-{uuid.uuid4().hex[:12]}",
            "event": kind,                       # new | upgraded | closed
            "status": status,                    # stable | needs_review
            "reason": code,
            "reason_text": text,
            "source_id": src.source_id,
            "session_id": src.session_id,
            "track_id": tr.tid,
            "class_name": tr.cls,
            "event_type": "object_overlaps_person_box" if person else "object_detected",
            "temp_person_id": person,            # anonymous, session-only; never an identity
            "timestamp": tr.last_ts,
            "first_seen": tr.first_ts,
            "stability": {
                "hits_in_window": tr.window_hits(),
                "window_frames": n,
                "hit_ratio": round(tr.hit_ratio(), 3),
                "avg_confidence": round(avg, 3),
                "max_confidence": round(tr.max_conf, 3),
                "total_hits": tr.hits,
                "duration_s": round(max(0.0, tr.last_t - tr.first_t), 2),
            },
            "detection_ref": {
                "first_frame_id": tr.first_frame,
                "last_frame_id": tr.last_frame,
                "last_bbox": [round(v, 1) for v in tr.bbox],
                "image_size": tr.image_size,
            },
            "model_version": model_version,
            "human_review_required": True,
            "automatic_action": False,
        }


# ----------------------------------------------------------------------------
# sinks
# ----------------------------------------------------------------------------
def stdout_sink(event: Dict[str, Any]) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def http_sink(url: str, timeout: float = 3.0, max_pending: int = 1000) -> Callable[[Dict[str, Any]], None]:
    """POST events to the Policy Agent. Unsent events are retried (bounded queue)."""
    pending: deque = deque(maxlen=max_pending)
    lock = threading.Lock()

    def post(ev: Dict[str, Any]) -> None:
        req = urllib.request.Request(url, data=json.dumps(ev).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=timeout).read()

    def send(event: Dict[str, Any]) -> None:
        with lock:
            pending.append(event)
            while pending:
                try:
                    post(pending[0])
                except Exception as e:
                    print(json.dumps({"event": "send_failed", "error": str(e)[:120],
                                      "queued": len(pending)}), flush=True)
                    return
                pending.popleft()
    return send


# ----------------------------------------------------------------------------
# input modes: HTTP server (Vision --post-url) and JSON-lines (stdin / file)
# ----------------------------------------------------------------------------
def make_handler(agent: VerificationAgent, sink: Callable[[Dict[str, Any]], None]):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):      # keep stdout clean for JSON lines
            pass

        def _reply(self, code: int, body: Dict[str, Any]) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.rstrip("/") == "/health":
                self._reply(200, {"status": "ok", "agent": "verification", "schema_version": SCHEMA_VERSION})
            elif self.path.rstrip("/") == "/stats":
                self._reply(200, agent.snapshot())
            else:
                self._reply(404, {"error": "not found"})

        def do_POST(self):
            if self.path.rstrip("/") not in ("", "/detections"):
                return self._reply(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._reply(400, {"error": "bad Content-Length"})
            if length <= 0 or length > MAX_BODY_BYTES:
                return self._reply(400, {"error": "empty or too large body"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._reply(400, {"error": "invalid JSON"})
            items = payload if isinstance(payload, list) else [payload]
            events: List[Dict[str, Any]] = []
            for item in items:
                events += agent.process_result(item)
            for ev in events:
                sink(ev)
            self._reply(200, {"accepted": True, "events": len(events)})
    return Handler


def run_server(agent: VerificationAgent, sink, host: str, port: int) -> None:
    server = ThreadingHTTPServer((host, port), make_handler(agent, sink))
    print(json.dumps({"event": "verification_listening", "host": host, "port": port,
                      "endpoint": "/detections"}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def run_jsonl(agent: VerificationAgent, lines, sink) -> None:
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            agent.stats["unparsable_lines"] += 1
            continue
        if not isinstance(obj, dict) or "frame_id" not in obj or "source_id" not in obj:
            agent.stats["non_result_lines"] += 1   # e.g. receiver "stream_health" lines
            continue
        for ev in agent.process_result(obj):
            sink(ev)


def main() -> None:
    ap = argparse.ArgumentParser(description="SafeCampus Verification Agent (Person 7)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true", help="listen for Vision Agent POSTs (default mode)")
    mode.add_argument("--stdin", action="store_true", help="read Vision Agent JSON lines from stdin")
    mode.add_argument("--input", help="read Vision Agent JSON lines from a file")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--post-url", default="", help="POST verification events to the Policy Agent")
    ap.add_argument("--config", help="JSON file overriding VerificationConfig fields")
    ap.add_argument("--emit-closed", action="store_true", help="also emit 'closed' events")
    args = ap.parse_args()

    try:
        cfg = VerificationConfig.from_json(args.config) if args.config else VerificationConfig()
        if args.emit_closed:
            cfg.emit_closed = True
        agent = VerificationAgent(cfg)
    except (OSError, ValueError, TypeError) as e:
        raise SystemExit(f"Bad configuration: {e}")

    sink = http_sink(args.post_url) if args.post_url else stdout_sink
    if args.stdin:
        run_jsonl(agent, sys.stdin, sink)
    elif args.input:
        with open(args.input, "r", encoding="utf-8") as f:
            run_jsonl(agent, f, sink)
    else:
        run_server(agent, sink, args.host, args.port)
    print(json.dumps({"event": "verification_stats", **agent.snapshot()["stats"]}), file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
