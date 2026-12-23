"""واجهة Inference للشخص 6 (Vision Agent).
from inference import Detector; d = Detector('best.pt'); d.detect(frame_bgr, source_id='cam1')"""
import time
from ultralytics import YOLO
# عتبات ثقة لكل فئة (تتعدل بعد رسم منحنى PR على valid)
# knife و suitcase بييجوا من موديل COCO في vision_agent.py
CONF = {'knife': .35, 'suitcase': .40, 'cigarette': .50, 'vape': .40,
        'torn_pants': .30, 'smartphone': .55, 'smartwatch': .70}
class Detector:
    def __init__(self, weights='best.pt', imgsz=640, device=None):
        self.m = YOLO(weights); self.imgsz = imgsz; self.device = device
    def detect(self, frame, source_id='cam1', frame_no=0):
        r = self.m.predict(frame, imgsz=self.imgsz, conf=0.2, verbose=False, device=self.device)[0]
        out = []
        for b in r.boxes:
            name = self.m.names[int(b.cls)]; c = float(b.conf)
            if c < CONF.get(name, .4): continue
            x1, y1, x2, y2 = map(float, b.xyxy[0])
            out.append({'class': name, 'confidence': round(c, 3), 'bbox': [x1, y1, x2, y2],
                        'frame_no': frame_no, 'timestamp': time.time(), 'source_id': source_id})
        return out
