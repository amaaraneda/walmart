"""Ajuste aislado del detector de huecos con cajas de la colección y máscaras públicas de Train."""

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image
from ultralytics import YOLO


ROOT = Path.cwd()
SOURCE = ROOT / 'data/processed/void_detection_v1'
PUBLIC = ROOT / 'data/gap_detection_public'
DATA = ROOT / 'artifacts/datasets/huecos-con-mascaras-v1'
TARGET = ROOT / 'artifacts/candidates/huecos-con-mascaras-v1'
START = ROOT / 'artifacts/models/void-yolo26n-candidate.pt'
PHOTOS = {'.jpg', '.jpeg', '.png'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mask_label(mask_path):
    with Image.open(mask_path) as source:
        mask = (np.asarray(source.convert('L')) > 127).astype(np.uint8)
    height, width = mask.shape
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    rows = []
    for x, y, w, h, area in stats[1:]:
        if area < .0025 * width * height or area < .55 * w * h or w < .04 * width:
            continue
        if w * h > .70 * width * height:
            continue
        rows.append(f'0 {(x+w/2)/width:.7f} {(y+h/2)/height:.7f} {w/width:.7f} {h/height:.7f}')
    return '\n'.join(rows)


def prepare():
    from shutil import copy2

    eval_roots = [SOURCE / 'images' / split for split in ('val', 'test')]
    eval_roots.extend(PUBLIC / kind / 'Test' / 'Images' for kind in ('WebMarket', 'GroZi-120'))
    reference_root = ROOT / 'artifacts/diagnostics/validacion-umbral'
    eval_roots.extend(reference_root / name / 'images' for name in (
        'lote-nuevo-reservado', 'lote-bajo-stock', 'lote-reservado', 'prueba-escenas-locales',
    ))
    reserved = {digest(photo) for folder in eval_roots for photo in folder.iterdir() if photo.suffix.lower() in PHOTOS}
    manifest = []
    seen = set()

    def add(photo, label, split, tag):
        identity = digest(photo)
        if split == 'train' and (identity in reserved or identity in seen):
            return
        if split == 'train':
            seen.add(identity)
        image_dir, label_dir = (DATA / kind / split for kind in ('images', 'labels'))
        image_dir.mkdir(parents=True, exist_ok=True)
        label_dir.mkdir(parents=True, exist_ok=True)
        copy2(photo, image_dir / f'{tag}_{photo.name}')
        (label_dir / f'{tag}_{photo.stem}.txt').write_text(label, encoding='utf8')
        manifest.append({'image': photo.relative_to(ROOT).as_posix(), 'split': split,
                         'dataset': tag, 'sha256': identity})

    for split in ('train', 'val', 'test'):
        for photo in sorted((SOURCE / 'images' / split).iterdir()):
            if photo.suffix.lower() in PHOTOS:
                label = SOURCE / 'labels' / split / f'{photo.stem}.txt'
                add(photo, label.read_text(encoding='utf8'), split, 'roboflow')
    for kind in ('WebMarket', 'GroZi-120'):
        folder = PUBLIC / kind / 'Train'
        for photo in sorted((folder / 'Images').glob('*.jpg')):
            mask = folder / 'Masks' / f'{photo.stem}.tiff'
            if mask.is_file() and (label := mask_label(mask)):
                add(photo, label, 'train', kind)
    config = DATA / 'dataset.yaml'
    config.write_text(f'path: "{DATA.as_posix()}"\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n  0: void\n', encoding='utf8')
    (DATA / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')
    return config, manifest


def main():
    from collections import Counter
    from shutil import copy2

    config, manifest = prepare()
    counts = Counter(f'{row["dataset"]}/{row["split"]}' for row in manifest)
    print(dict(counts), flush=True)
    torch.set_num_threads(6)
    model = YOLO(str(START))
    model.train(data=str(config), imgsz=416, epochs=3, device='cpu', batch=8, workers=0,
                optimizer='AdamW', lr0=.00015, seed=20260912, freeze=8, mosaic=.20, close_mosaic=0,
                plots=False, project=str(ROOT / 'artifacts/runs'), name='huecos-con-mascaras-v1')
    TARGET.mkdir(parents=True, exist_ok=True)
    candidate = TARGET / 'best.pt'
    copy2(Path(model.trainer.save_dir) / 'weights' / 'best.pt', candidate)
    payload = {'weights_sha256': digest(candidate), 'initial_weights_sha256': digest(START),
               'sources': dict(counts), 'epochs': 3, 'imgsz': 416, 'status': 'experimental'}
    (TARGET / 'metadata.json').write_text(json.dumps(payload, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
