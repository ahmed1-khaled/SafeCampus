
"""
تدريب YOLO11 على SafeCampus.

التعديلات:
1. تحميل best.pt من فولدر التدريب الفعلي باستخدام m.trainer.save_dir.
2. التأكد من وجود best.pt بعد التدريب.
3. نسخ أفضل أوزان إلى models/safecampus_best.pt
   عشان نستخدمها بسهولة في Vision Agent.
4. تقييم test باستخدام الموديل المحفوظ.
5. حساب AP50 لكل فئة باستخدام ap_class_index
   عشان كل نتيجة تظهر أمام الفئة الصحيحة.
6. إظهار NO test instances للفئات غير الموجودة في test.

"""

import argparse
import shutil
from pathlib import Path
from ultralytics import YOLO

p = argparse.ArgumentParser()
p.add_argument('--data', required=True)
p.add_argument('--model', default='yolo11s.pt')
p.add_argument('--epochs', type=int, default=200)
p.add_argument('--imgsz', type=int, default=640)
p.add_argument('--batch', type=int, default=8)
p.add_argument('--name', default='safecampus_v1')

a = p.parse_args()

m = YOLO(a.model)

m.train(
    data=a.data,
    epochs=a.epochs,
    imgsz=a.imgsz,
    batch=a.batch,
    device=0,
    patience=20,
    seed=0,
    optimizer='AdamW',
    lr0=0.002,
    cos_lr=True,
    warmup_epochs=3,
    close_mosaic=10,
    mosaic=1.0,
    mixup=0.05,
    degrees=5,
    scale=0.5,
    fliplr=0.5,
    hsv_s=0.6,
    hsv_v=0.4,
    cache=False,
    workers=0,
    project='runs',
    name=a.name,
    plots=True
)

run_dir = Path(m.trainer.save_dir)
best_path = run_dir / 'weights' / 'best.pt'

if not best_path.is_file():
    raise FileNotFoundError(f'best.pt not found: {best_path}')

models_dir = Path('models')
models_dir.mkdir(exist_ok=True)

final_path = models_dir / 'safecampus_best.pt'
shutil.copy2(best_path, final_path)

print('BEST WEIGHTS:', best_path)
print('FINAL MODEL:', final_path.resolve())

best = YOLO(str(final_path))

r = best.val(
    data=a.data,
    split='test',
    imgsz=a.imgsz,
    conf=0.001,
    iou=0.6,
    plots=True,
    name=run_dir.name + '_test'
)

print(
    'TEST P=%.3f R=%.3f mAP50=%.3f mAP50-95=%.3f'
    % (r.box.mp, r.box.mr, r.box.map50, r.box.map)
)

ap_by_class = {
    int(c): float(v)
    for c, v in zip(r.box.ap_class_index, r.box.ap50)
}

for i, n in best.names.items():
    if i in ap_by_class:
        print(f'{n:12s} AP50={ap_by_class[i]:.3f}')
    else:
        print(f'{n:12s} NO test instances')