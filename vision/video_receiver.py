"""
SafeCampus AI - Person 5: DroidCam video receiver.
Reads a locally connected DroidCam/OBS camera through OpenCV.
No video or frames are saved to disk. Use only an authorized test camera/feed.
"""
import argparse
import json
import time
from datetime import datetime, timezone

import cv2


BACKENDS = {
    "msmf": cv2.CAP_MSMF,
    "any": cv2.CAP_ANY,
    "dshow": cv2.CAP_DSHOW,
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class FrameReader:
    """Reconnectable frame source. Person 6 can consume get_frames()."""

    def __init__(self, camera_index=2, backend="dshow", reconnect_delay=2.0):
        self.camera_index = camera_index
        self.backend_name = backend
        self.backend = BACKENDS[backend]
        self.reconnect_delay = reconnect_delay
        self.cap = None
        self.frame_number = 0
        self.last_status = "not_started"

    def connect(self):
        self.close()
        self.cap = cv2.VideoCapture(self.camera_index, self.backend)
        if not self.cap.isOpened():
            self.last_status = "disconnected"
            return False
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.last_status = "connected"
        return True

    def close(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None

    def get_frames(self):
        """Yield (frame, metadata); reconnect after read failures."""
        while True:
            if self.cap is None or not self.cap.isOpened():
                if not self.connect():
                    print(json.dumps({
                        "event": "reconnect_wait",
                        "time": utc_now(),
                        "source": self.camera_index
                    }), flush=True)
                    time.sleep(self.reconnect_delay)
                    continue

            ok, frame = self.cap.read()
            if not ok or frame is None:
                self.last_status = "read_error"
                self.close()
                print(json.dumps({
                    "event": "read_failed",
                    "time": utc_now(),
                    "source": self.camera_index
                }), flush=True)
                time.sleep(self.reconnect_delay)
                continue

            self.frame_number += 1
            metadata = {
                "frame_id": self.frame_number,
                "captured_at": utc_now(),
                "source_id": f"droidcam:{self.camera_index}",
                "connection_status": "connected",
                "width": int(frame.shape[1]),
                "height": int(frame.shape[0]),
            }
            yield frame, metadata

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def main():
    parser = argparse.ArgumentParser(description="SafeCampus Person 5 video receiver")
    parser.add_argument("--index", type=int, default=2, help="Windows camera index (DroidCam Video)")
    parser.add_argument("--backend", choices=BACKENDS, default="dshow")
    parser.add_argument("--reconnect-delay", type=float, default=2.0)
    parser.add_argument("--preview", action="store_true", help="Show local test preview")
    args = parser.parse_args()

    print(json.dumps({
        "event": "receiver_starting",
        "time": utc_now(),
        "source": args.index,
        "backend": args.backend,
        "privacy": "preview_only_no_recording"
    }), flush=True)

    started = time.monotonic()
    count = 0
    with FrameReader(args.index, args.backend, args.reconnect_delay) as reader:
        try:
            for frame, metadata in reader.get_frames():
                count += 1
                if count == 1:
                    print(json.dumps({"event": "first_frame", **metadata}), flush=True)
                if count % 30 == 0:
                    elapsed = max(time.monotonic() - started, 0.001)
                    print(json.dumps({
                        "event": "stream_health",
                        "time": utc_now(),
                        "frames_received": count,
                        "fps_average": round(count / elapsed, 2),
                        "frame_width": metadata["width"],
                        "frame_height": metadata["height"],
                        "source_id": metadata["source_id"]
                    }), flush=True)
                if args.preview:
                    cv2.imshow("SafeCampus - Authorized Test Feed (Q to quit)", frame)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break
        except KeyboardInterrupt:
            pass
        finally:
            reader.close()
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
