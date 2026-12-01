"""Construye chips de estante para entrenar con evidencia del frente rectificado."""

import importlib
import json
from collections import Counter
from itertools import groupby
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from backend.coverage import Box
from backend.prepare_void_dataset import scene_id
from backend.shelf_structure import find_shelf_structure


ROOT = Path.cwd()
SOURCE = ROOT / 'data/processed/void_detection_v1'
DATA = ROOT / 'artifacts/datasets/huecos-rectificados-v1'
SCRIPT = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_huecos_rectificados')


def annotations(photo, width, height):
    path = SOURCE / 'labels' / photo.parent.name / f'{photo.stem}.txt'
    boxes = []
    for row in path.read_text(encoding='utf8').splitlines():
        if not row.strip():
            continue
        cls, x, y, w, h = map(float, row.split())
        if cls != 0:
            raise ValueError(f'Clase de huecos desconocida en {path}')
        boxes.append(Box((x - w/2) * width, (y - h/2) * height,
                         (x + w/2) * width, (y + h/2) * height, 1.0))
    return boxes


def rectified_labels(band, boxes, matrix, width, height, margin):
    selected = [box for box in boxes if band.contains((box.x1+box.x2)/2, (box.y1+box.y2)/2)]
    rows = []
    size_y = height + 2 * margin
    for box in SCRIPT.projected_boxes(selected, matrix):
        a, b = max(0, box.x1), min(width, box.x2)
        c, d = max(margin, box.y1), min(margin + height, box.y2)
        if b-a < .10 * width or d-c < .25 * height:
            continue
        rows.append(f'0 {(a+b)/(2*width):.7f} {(c+d)/(2*size_y):.7f} '
                    f'{(b-a)/width:.7f} {(d-c)/size_y:.7f}')
    return rows


def prepare():
    groups = {}
    manifest = []
    for split in ('train', 'val', 'test'):
        photos = sorted((SOURCE / 'images' / split).glob('*.jpg'), key=lambda p: (scene_id(p), p.name))
        img_dest = DATA / 'images' / split
        lbl_dest = DATA / 'labels' / split
        img_dest.mkdir(parents=True, exist_ok=True)
        lbl_dest.mkdir(parents=True, exist_ok=True)
        for source_id, entries in groupby(photos, key=scene_id):
            old_split = groups.setdefault(source_id, split)
            if old_split != split:
                raise ValueError(f'La escena {source_id} aparece en {split} y {old_split}')
            if split == 'test':
                continue  # La prueba se ejecuta sobre fotos completas reservadas.
            for photo in entries:
                with Image.open(photo) as src:
                    image = ImageOps.exif_transpose(src).convert('RGB')
                boxes = annotations(photo, *image.size)
                pixels = np.asarray(image)
                chips = []
                for band in find_shelf_structure(image):
                    frame = SCRIPT.rectify(pixels, band)
                    if frame is None:
                        continue
                    crop, matrix, width, height, margin = frame
                    labels = rectified_labels(band, boxes, matrix, width, height, margin)
                    if labels:
                        chips.append((crop, labels, band.outline()))
                if not chips:
                    continue
                for idx, (crop, labels, outline) in enumerate(chips, start=1):
                    output_id = f'{photo.stem}-nivel{idx}'
                    crop.save(img_dest / f'{output_id}.jpg', quality=93)
                    (lbl_dest / f'{output_id}.txt').write_text('\n'.join(labels), encoding='utf8')
                    manifest.append(dict(scene_id=source_id, split=split, photo=photo.relative_to(ROOT).as_posix(),
                                         image=f'{output_id}.jpg', labels=len(labels), original_outline=outline))
                break  # Una variante apta por foto base.
    counts = Counter(item['split'] for item in manifest)
    scenes = Counter(groups[source] for source in {item['scene_id'] for item in manifest})
    DATA.mkdir(exist_ok=True)
    report = dict(images=dict(counts), scenes=dict(scenes), manifest=manifest,
                  purpose='Chips positivos procedentes de las cajas originales, con escenas test reservadas.')
    (DATA / 'manifest.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf8')
    print('Chips', dict(counts), 'escenas', dict(scenes), flush=True)


if __name__ == '__main__':
    prepare()
