"""Start the whole SafeCampus pipeline with one command.

    python run_all.py                     DroidCam (camera index 2)
    python run_all.py --index 0           another camera
    python run_all.py --video test.mp4    recorded video
Any extra option is passed to vision_agent.py. Ctrl+C stops everything.
"""
import argparse
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DASH, VERIFY, POLICY = 8000, 8001, 8002


def wait_for(url, proc, name, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise SystemExit(f"{name} stopped while starting (is its port already in use?).")
        try:
            urllib.request.urlopen(url, timeout=1).read()
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"{name} did not start in time.")


def busy(port):
    import socket
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--no-browser", action="store_true")
    args, vision_args = ap.parse_known_args()
    # Make a --video/--image path absolute: vision runs inside vision/.
    for i, a in enumerate(vision_args[:-1]):
        if a in ("--video", "--image"):
            vision_args[i + 1] = str(Path(vision_args[i + 1]).resolve())
    taken = [p for p in (DASH, VERIFY, POLICY) if busy(p)]
    if taken:
        raise SystemExit(f"Ports already in use: {taken}. Close the old windows first.")

    procs = []

    def start(cmd, folder, env=None):
        p = subprocess.Popen([sys.executable, "-u", *cmd], cwd=ROOT / folder,
                             env={**os.environ, **(env or {})})
        procs.append(p)
        return p

    base = f"http://127.0.0.1:{DASH}"
    try:
        dash = start(["run.py", *(["--no-browser"] if args.no_browser else [])], "dashboard")
        wait_for(base + "/health", dash, "Dashboard")
        keys = dict(line.split("=", 1) for line in
                    (ROOT / "dashboard/.local/keys.env").read_text(encoding="utf-8").splitlines()
                    if "=" in line)
        policy = start(["policy_agent.py", "--port", str(POLICY), "--dashboard-url", base],
                       "policy", {"POLICY_KEY": keys["POLICY_KEY"]})
        wait_for(f"http://127.0.0.1:{POLICY}/", policy, "Policy Agent")
        verify = start(["verification_agent.py", "--port", str(VERIFY),
                        "--post-url", f"http://127.0.0.1:{POLICY}/verified"], "verification")
        wait_for(f"http://127.0.0.1:{VERIFY}/health", verify, "Verification Agent")
        vision = start(["vision_agent.py", "--post-url", f"http://127.0.0.1:{VERIFY}/detections",
                        "--dashboard-url", base, *vision_args],
                       "vision", {"STREAM_KEY": keys["STREAM_KEY"]})
        vision.wait()
        print(f"\nVision stopped (code {vision.returncode}). "
              "Dashboard is still running for review; Ctrl+C to quit.", flush=True)
        dash.wait()
    except KeyboardInterrupt:
        pass
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()


if __name__ == "__main__":
    main()
