"""قياس خط الأنابيب الفعلي (نفس كود التشغيل) على داتا بصيغة YOLO.
    python evaluate.py clean/test
"""
import sys
from pathlib import Path

import cv2
import numpy as np

from inference import Detector
from vision_agent import CocoDetector, CombinedDetector

HERE = Path(__file__).resolve().parent


def iou(a, b):
    w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = w * h
    return inter / ((a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - inter + 1e-9)


def load_truth(path, w, h, names):
    out = []
    if path.exists():
        for line in path.read_text().splitlines():
            v = line.split()
            if not v:
                continue
            a = list(map(float, v[1:]))
            if len(a) == 4:  # box: cx cy w h
                x, y, bw, bh = a
                a = [x-bw/2, y-bh/2, x+bw/2, y+bh/2]
            xs, ys = a[::2], a[1::2]  # also handles polygons
            out.append((names[int(v[0])], [min(xs)*w, min(ys)*h, max(xs)*w, max(ys)*h]))
    return out


def evaluate(detector, split, names):
    stats = {n: [0, 0, 0] for n in names.values()}  # tp, fp, fn
    skipped = 0
    for img in sorted((Path(split) / "images").iterdir()):
        frame = cv2.imdecode(np.fromfile(img, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            skipped += 1
            continue
        h, w = frame.shape[:2]
        truth = load_truth(Path(split) / "labels" / (img.stem + ".txt"), w, h, names)
        used = set()
        for d in sorted(detector.detect(frame), key=lambda d: -d["confidence"]):
            score, j = max(((iou(d["bbox"], b), j) for j, (n, b) in enumerate(truth)
                            if n == d["class"] and j not in used), default=(0, None))
            if score >= 0.5:
                used.add(j)
                stats[d["class"]][0] += 1
            else:
                stats[d["class"]][1] += 1
        for j, (n, _) in enumerate(truth):
            if j not in used:
                stats[n][2] += 1
    print(f"{'class':12s} {'objects':>7s} {'precision':>9s} {'recall':>7s} {'F1':>5s}")
    total = [0, 0, 0]
    for n, (tp, fp, fn) in stats.items():
        total = [total[0]+tp, total[1]+fp, total[2]+fn]
        print(f"{n:12s} {tp+fn:7d} {tp/max(tp+fp,1):9.2f} {tp/max(tp+fn,1):7.2f} {2*tp/max(2*tp+fp+fn,1):5.2f}")
    tp, fp, fn = total
    print(f"{'ALL':12s} {tp+fn:7d} {tp/max(tp+fp,1):9.2f} {tp/max(tp+fn,1):7.2f} {2*tp/max(2*tp+fp+fn,1):5.2f}")
    if skipped:
        print(f"skipped unreadable images: {skipped}")


if __name__ == "__main__":
    main = Detector(str(HERE / "best.pt"))
    coco = CocoDetector(str(HERE / "yolo11m.pt"))
    evaluate(CombinedDetector(main, coco, coco.class_conf), sys.argv[1], main.m.names)
