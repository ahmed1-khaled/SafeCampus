"""
SafeCampus AI - Person 6: Vision Agent.

frames (Person 5: video_receiver.FrameReader)
   -> Detector (Person 4: inference.Detector)
   -> one standard JSON result per frame
   -> Verification Agent (Person 7)

This agent only DETECTS. It never decides that something is an alert.
No frames or video are saved to disk.
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

# Default weights: best.pt (the trained YOLO11 model). Works the same with
# YOLOv8 weights, since Ultralytics loads both. If best.pt is not found,
# the trained model saved by the training script is used instead.
DEFAULT_WEIGHTS = "best.pt"
FALLBACK_WEIGHTS = "models/safecampus_best.pt"
# Same size the model was trained at.
DEFAULT_IMGSZ = 640


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class VisionAgent:
    def __init__(self, detector, model_version="unknown"):
        """detector: any object with detect(frame, source_id, frame_no) -> list of dicts
        (Person 4's inference.Detector)."""
        self.detector = detector
        self.model_version = model_version

    # ------------------------------------------------------------------ core
    def process_frame(self, frame, meta):
        """Return the standard result dict for one frame. Never raises."""
        meta = meta or {}
        source_id = str(meta.get("source_id", "unknown"))
        frame_id = int(meta.get("frame_id", 0))
        result = {
            "source_id": source_id,
            "frame_id": frame_id,
            "timestamp": str(meta.get("captured_at") or meta.get("timestamp") or utc_now()),
            "status": "ok",
            "image_size": {"width": 0, "height": 0},
            "inference_ms": None,
            "model_version": self.model_version,
            "error": None,
            "detections": [],
        }

        if not self._valid_frame(frame):
            result["status"] = "invalid_frame"
            result["error"] = "frame is None, empty or not an HxWx3 image"
            return result

        h, w = frame.shape[:2]
        result["image_size"] = {"width": int(w), "height": int(h)}

        try:
            t0 = time.perf_counter()
            raw = self.detector.detect(frame, source_id=source_id, frame_no=frame_id)
            result["inference_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            result["detections"] = [self._convert(d) for d in raw]
        except Exception as e:  # a model failure must not kill the stream
            result["status"] = "model_error"
            result["error"] = f"{type(e).__name__}: {e}"[:200]
            result["detections"] = []
            return result

        if not result["detections"]:
            result["status"] = "no_detections"
        return result

    @staticmethod
    def _valid_frame(frame):
        return (
            isinstance(frame, np.ndarray)
            and frame.ndim == 3
            and frame.shape[2] == 3
            and frame.shape[0] > 0
            and frame.shape[1] > 0
        )

    @staticmethod
    def _convert(d):
        """Person 4's dict -> our standard detection."""
        return {
            "class_name": str(d["class"]),
            "confidence": round(float(d["confidence"]), 3),
            "bbox": [round(float(v), 1) for v in d["bbox"]],
        }

    # ---------------------------------------------------------------- stream
    def run(self, frames, sink, every_n=1, skip_empty=False, on_frame=None):
        """frames: iterable of (frame, meta), e.g. FrameReader.get_frames()."""
        for frame, meta in frames:
            if every_n > 1 and int(meta.get("frame_id", 0)) % every_n != 0:
                continue
            result = self.process_frame(frame, meta)
            if on_frame is not None and on_frame(frame, result) is False:
                break
            if skip_empty and result["status"] == "no_detections":
                continue
            sink(result)


# --------------------------------------------------------------- detectors
class CocoDetector:
    """Ready-made COCO model, used ONLY for the classes the custom model is weak at.

    Same interface as Person 4's Detector: detect(frame, source_id, frame_no)
    -> list of {"class", "confidence", "bbox"}.
    """
    CLASS_CONF = {"knife": 0.20, "suitcase": 0.25}  # per-class minimum confidence

    def __init__(self, weights="yolo11m.pt", imgsz=640, device=None, class_conf=None):
        from ultralytics import YOLO  # downloads the weights on first use
        self.model = YOLO(weights)
        self.imgsz = imgsz
        self.device = device
        self.class_conf = dict(class_conf or self.CLASS_CONF)
        names = self.model.names
        self.ids = [i for i, n in names.items() if n in self.class_conf]
        missing = set(self.class_conf) - {names[i] for i in self.ids}
        if missing:
            raise ValueError(f"{weights} has no class named {sorted(missing)}; "
                             "use a COCO-trained model such as yolo11m.pt")

    def detect(self, frame, source_id=None, frame_no=None):
        res = self.model.predict(
            frame, imgsz=self.imgsz, conf=min(self.class_conf.values()),
            classes=self.ids, device=self.device, verbose=False)[0]
        out = []
        for b in res.boxes:
            name = res.names[int(b.cls)]
            conf = float(b.conf)
            if conf < self.class_conf[name]:
                continue
            out.append({"class": name, "confidence": conf,
                        "bbox": [float(v) for v in b.xyxy[0].tolist()]})
        return out


class CombinedDetector:
    """Custom model for its strong classes + COCO model for the weak ones.

    The primary model's detections of the secondary classes (knife, suitcase)
    are dropped, so each of those classes comes from exactly one model.
    """
    def __init__(self, primary, secondary, secondary_classes):
        self.primary = primary
        self.secondary = secondary
        self.secondary_classes = set(secondary_classes)

    def detect(self, frame, source_id=None, frame_no=None):
        dets = [d for d in self.primary.detect(frame, source_id=source_id, frame_no=frame_no)
                if str(d["class"]) not in self.secondary_classes]
        dets += self.secondary.detect(frame, source_id=source_id, frame_no=frame_no)
        return dets


# ------------------------------------------------------------------- sinks
def stdout_sink(result):
    print(json.dumps(result, ensure_ascii=False), flush=True)


def http_sink(url):
    def send(result):
        req = urllib.request.Request(
            url, data=json.dumps(result).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=3).read()
        except Exception as e:  # keep the stream alive if the receiver is down
            print(json.dumps({"event": "send_failed", "error": str(e)[:120]}), flush=True)
    return send


# ---------------------------------------------------------------- heartbeat
def start_heartbeat(url, key, source_id, last_frame):
    """Every 10 s tell the dashboard whether frames are really arriving."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dashboard" / "integration"))
    from safecampus_client import send_heartbeat
    camera = re.sub(r"[^a-zA-Z0-9_.-]", "-", source_id).lstrip("_.-")[:64] or "camera"

    def loop():
        previous = None
        sent_at = 0.0
        while True:
            online = time.monotonic() - last_frame[0] < 5
            if online != previous or time.monotonic() - sent_at >= 10:
                try:
                    send_heartbeat(url, key, camera, online)
                    previous, sent_at = online, time.monotonic()
                except Exception as e:
                    print(f"heartbeat failed: {type(e).__name__}", flush=True)
            time.sleep(1)

    threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------------------------ preview
def make_preview(cv2):
    """Local test window with boxes. Press Q to quit."""
    title = "SafeCampus Vision Agent - authorized test feed (Q or Esc to quit)"
    cv2.namedWindow(title, cv2.WINDOW_NORMAL)  # resizable window: image scales with it

    def show(frame, result):
        img = frame.copy()
        for d in result["detections"]:
            x1, y1, x2, y2 = (int(v) for v in d["bbox"])
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 255, 0), 2)
            cv2.putText(img, f'{d["class_name"]} {d["confidence"]:.2f}', (x1, max(y1 - 6, 12)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
        cv2.imshow(title, img)
        key = cv2.waitKey(1) & 0xFF
        return key not in (ord("q"), ord("Q"), 27)  # q, Q or Esc quits
    return show


# --------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="SafeCampus Vision Agent")
    ap.add_argument("--weights", default=DEFAULT_WEIGHTS, help="path to the trained YOLO weights")
    ap.add_argument("--imgsz", type=int, default=DEFAULT_IMGSZ)
    ap.add_argument("--device", default=None, help="cpu or 0 for the first GPU")
    ap.add_argument("--coco-weights", default=str(Path(__file__).resolve().parent / "yolo11m.pt"),
                    help="ready-made COCO model used for knife and suitcase (auto-downloaded)")
    ap.add_argument("--no-coco", action="store_true",
                    help="use only the custom model (no COCO model for knife/suitcase)")
    ap.add_argument("--image", help="one still image")
    ap.add_argument("--video", help="a recorded video file")
    ap.add_argument("--index", type=int, default=2, help="camera index (DroidCam)")
    ap.add_argument("--backend", default="dshow", choices=["dshow", "msmf", "any"])
    ap.add_argument("--reconnect-delay", type=float, default=2.0)
    ap.add_argument("--every-n", type=int, default=1, help="process 1 frame out of N")
    ap.add_argument("--skip-empty", action="store_true", help="do not send no_detections results")
    ap.add_argument("--post-url", default="", help="POST results to the Verification Agent")
    ap.add_argument("--no-preview", dest="preview", action="store_false", help="run without a window")
    ap.add_argument("--no-person", action="store_true",
                    help="do not detect persons (no anonymous session IDs)")
    ap.add_argument("--dashboard-url", default="", help="send camera heartbeats (needs STREAM_KEY)")
    args = ap.parse_args()

    import cv2
    from inference import Detector  # Person 4

    # Look for the weights in the current folder, then next to this script.
    # With the default name, also fall back to the trained YOLO11 model in models/.
    here = Path(__file__).resolve().parent
    candidates = [Path(args.weights), here / args.weights]
    if args.weights == DEFAULT_WEIGHTS:
        candidates += [Path(FALLBACK_WEIGHTS), here / FALLBACK_WEIGHTS]
    weights = next((c for c in candidates if c.is_file()), None)
    if weights is None:
        raise SystemExit(
            f"Weights file not found: {args.weights}\n"
            f"Put best.pt in {Path.cwd()} or next to this script, "
            f"or pass --weights <full path>."
        )

    detector = Detector(str(weights), imgsz=args.imgsz, device=args.device)
    model_version = weights.name
    if not args.no_coco:
        try:
            conf = dict(CocoDetector.CLASS_CONF)
            if not args.no_person:
                conf["person"] = 0.50   # only for anonymous, session-only IDs
            coco = CocoDetector(args.coco_weights, imgsz=args.imgsz, device=args.device,
                                class_conf=conf)
        except Exception as e:
            raise SystemExit(f"Could not load the COCO model '{args.coco_weights}': {e}\n"
                             "Check the internet connection (first run downloads it), "
                             "or run with --no-coco.")
        detector = CombinedDetector(detector, coco, coco.class_conf)
        model_version = f"{weights.name}+{Path(args.coco_weights).name}"

    agent = VisionAgent(detector, model_version=model_version)
    sink = http_sink(args.post_url) if args.post_url else stdout_sink
    on_frame = make_preview(cv2) if args.preview else None

    if args.image:
        frame = cv2.imread(args.image)
        result = agent.process_frame(frame, {
            "source_id": f"image:{Path(args.image).name}", "frame_id": 1, "captured_at": utc_now()})
        sink(result)
        if on_frame and frame is not None:
            on_frame(frame, result)
            cv2.waitKey(0)
        if args.preview:
            cv2.destroyAllWindows()
        return

    if args.video:
        def video_frames():
            cap = cv2.VideoCapture(args.video)
            if not cap.isOpened():
                raise SystemExit(f"Cannot open video: {args.video}")
            n = 0
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                n += 1
                yield frame, {"source_id": f"video:{Path(args.video).name}",
                              "frame_id": n, "captured_at": utc_now()}
            cap.release()
        agent.run(video_frames(), sink, args.every_n, args.skip_empty, on_frame)
        if args.preview:
            cv2.destroyAllWindows()
        return

    from video_receiver import FrameReader  # Person 5
    with FrameReader(args.index, args.backend, args.reconnect_delay) as reader:
        try:
            frames = reader.get_frames()
            key = os.environ.get("STREAM_KEY")
            if args.dashboard_url and key:
                last_frame = [float("-inf")]
                start_heartbeat(args.dashboard_url, key, f"droidcam:{args.index}", last_frame)

                def tracked(source):
                    for item in source:
                        last_frame[0] = time.monotonic()
                        yield item
                frames = tracked(frames)
            agent.run(frames, sink, args.every_n, args.skip_empty, on_frame)
        except KeyboardInterrupt:
            pass
        finally:
            if args.preview:
                cv2.destroyAllWindows()


if __name__ == "__main__":
    main()