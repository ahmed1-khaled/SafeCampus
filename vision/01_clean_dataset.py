"""تنضيف الداتا: إزالة صور valid/test اللي مصدرها الأصلي موجود في train (تسرب Roboflow augmentation).
الاستخدام: python 01_clean_dataset.py <مسار safecampus_merged_v2> <مسار الخرج>"""
import os, re, shutil, sys, yaml
src, dst = sys.argv[1], sys.argv[2]
base = lambda f: re.sub(r'\.rf\.[0-9a-f]+\.\w+$', '', f)
train_src = {base(f) for f in os.listdir(f'{src}/train/images')}
for s in ['train', 'valid', 'test']:
    os.makedirs(f'{dst}/{s}/images', exist_ok=True); os.makedirs(f'{dst}/{s}/labels', exist_ok=True)
    kept = dropped = 0
    for f in os.listdir(f'{src}/{s}/images'):
        if s != 'train' and base(f) in train_src: dropped += 1; continue
        shutil.copy(f'{src}/{s}/images/{f}', f'{dst}/{s}/images/{f}')
        lb = os.path.splitext(f)[0] + '.txt'
        if os.path.exists(f'{src}/{s}/labels/{lb}'): shutil.copy(f'{src}/{s}/labels/{lb}', f'{dst}/{s}/labels/{lb}')
        kept += 1
    print(f'{s}: kept={kept} dropped(leak)={dropped}')
names = yaml.safe_load(open(f'{src}/data.yaml'))['names']
yaml.safe_dump({'train': 'train/images', 'val': 'valid/images',
                'test': 'test/images', 'nc': len(names), 'names': names}, open(f'{dst}/data.yaml', 'w'), sort_keys=False)
