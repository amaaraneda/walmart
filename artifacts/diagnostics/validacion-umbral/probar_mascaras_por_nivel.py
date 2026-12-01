"""Mide tramos vacíos rectificados y compara candidatos en la API experimental."""

import importlib
import json
import mimetypes
import os
import platform
import time
from collections import Counter
from math import ceil, floor
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import torch
from fastapi.testclient import TestClient
from PIL import Image, ImageOps

from backend.gap_model import GapSegmenter
from backend.shelf_rails import low_stock_bounds
from backend.shelf_structure import find_shelf_structure


rectified = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_huecos_rectificados')
diag = rectified.diagnostics
comparison = diag.COMPARISON
api = diag.API
base = diag.BASE
original_bands = api.find_rail_bands
segmenters = {
    'original': Path('artifacts/candidates/gap-unet/gap-unet.pt'),
    'adaptado': Path('artifacts/candidates/gap-adapted/gap-unet.pt'),
}


def frontage(probability, products, confidence):
    height, width = probability.shape
    core = probability[height // 4:ceil(.75 * height)]
    empty = np.mean(core >= confidence, axis=0) >= .60
    margin = ceil(.05 * width)
    empty[:margin] = empty[-margin:] = False
    for product in products:
        left = max(0, floor(product.x1))
        right = min(width, ceil(product.x2))
        if left < right:
            empty[left:right] = False

    transitions = np.diff(np.r_[False, empty, False].astype(np.int8))
    runs = [(int(start), int(end)) for start, end
            in zip(np.flatnonzero(transitions == 1), np.flatnonzero(transitions == -1))
            if end - start >= max(2, ceil(.02 * width))]
    return runs, upper_bound(sum(end - start for start, end in runs), width)


def upper_bound(empty_width, width):
    return ceil(1000 * (width - empty_width) / width - 1e-9) / 10


def proposal(band, products, maximum):
    outline = band.outline()
    x, y = zip(*outline)
    return {'region': {'left': min(x), 'top': min(y), 'right': max(x), 'bottom': max(y)},
            'outline': outline, 'detections': len(products), 'occupancy_percent': None,
            'occupancy_upper_bound_percent': maximum, 'empty_percent': None,
            'void_candidate_percent': None, 'low_stock_candidate': True, 'low_stock_alert': None,
            'review_required': True, 'method': 'experimental_rectified_gap_masks'}


def same_band(left, right):
    return diag.polygon_iou(left['outline'], right['outline']) >= .50


def candidate_bounds(image, products, baseline, threshold, segmenter, mode, confidence, observations):
    pixels = np.asarray(image)
    target_size = tuple(max(1, round(side * min(1, 960 / max(image.size)))) for side in image.size)
    scene_probability = segmenter.predict(image.resize(target_size, Image.Resampling.BILINEAR)) if mode == 'scene' else None
    candidates = list(baseline)
    for band in find_shelf_structure(image):
        frame = rectified.rectify(pixels, band)
        if frame is None:
            continue
        crop, matrix, width, height, margin = frame
        if scene_probability is None:
            probability = segmenter.predict(crop)
        else:
            probability = cv2.warpPerspective(
                scene_probability, matrix @ np.diag([image.width / target_size[0],
                                                     image.height / target_size[1], 1]),
                crop.size)
        inside = [item for item in products if band.contains((item.x1 + item.x2) / 2, (item.y1 + item.y2) / 2)]
        projected = rectified.projected_boxes(inside, matrix)
        center = probability[margin:margin + height]
        runs, maximum = frontage(center, projected, confidence)
        raw_runs, raw_maximum = frontage(center, [], confidence)
        result = proposal(band, inside, maximum)
        eligible = maximum < min(threshold, 50)
        added = eligible and not any(same_band(old, result) for old in candidates)
        if added:
            candidates.append(result)
        observations.append({'outline': result['outline'], 'rectified_width_px': width,
                             'empty_intervals_px': runs, 'raw_empty_intervals_px': raw_runs,
                             'bound_percent': maximum, 'raw_bound_percent': raw_maximum,
                             'product_boxes_in_band': len(inside),
                             'passed_before_reconciliation': added})
    return candidates


def polygon(rows, width, height, margin, matrix):
    result = np.zeros((height, width), dtype=np.uint8)
    for points in rows:
        warped = cv2.perspectiveTransform(np.array([points], dtype=np.float32), matrix)[0]
        warped[:, 1] -= margin
        cv2.fillPoly(result, [np.rint(warped).astype(np.int32)], 1)
    return result


def reference_counterfactual():
    results = []
    diagnosis = json.loads((diag.OUTPUT / 'informe.json').read_text(encoding='utf8'))
    for item in diagnosis['levels']:
        record = dict(image=item['image'], level=item['level'], reference_percent=item['ref_percent'],
                      reference_status=item['reference_status'], api_output=item['api_output'])
        selected = item.get('independent_structure_match')
        if selected is None:
            results.append({**record, 'outcome': 'sin_geometria'})
            continue
        photo_path = Path(item['image'])
        ref_path = photo_path.parent.parent / 'annotations' / f'{photo_path.stem}.json'
        if 'WA0298' in photo_path.name:
            ref_path = next((base / 'segunda-revision').glob('*WA0298*-corrigido.json'))
        refs = json.loads(ref_path.read_text(encoding='utf8'))
        ref = next(shelf for shelf in refs['shelves'] if shelf['id'] == item['level'])
        with Image.open(photo_path) as photo:
            image = ImageOps.exif_transpose(photo).convert('RGB')
        cached = next(band for band in item['independent_structure'] if band['band_index'] == selected)
        band = find_shelf_structure(image)[selected]
        if list(map(list, band.outline())) != cached['outline']:
            raise ValueError(f'Cambiaron los contornos de {photo_path}')
        frame = rectified.rectify(np.asarray(image), band)
        if frame is None:
            results.append({**record, 'outcome': 'recorte_demasiado_pequeno'})
            continue
        _, matrix, width, height, margin = frame
        gaps = polygon(ref['gaps'], width, height, margin, matrix)
        roi = polygon([ref['roi']], width, height, margin, matrix)
        runs, maximum = frontage(gaps & roi, [], 1)
        results.append({**record, 'annotation': ref_path.as_posix(), 'iou': cached['iou'],
                        'upper_bound_percent': maximum, 'empty_intervals_px': runs,
                        'outcome': 'pasaria_con_mascara_de_referencia' if maximum < 30 else 'evidencia_insuficiente'})
    return {'scope': 'Polígonos de borrador sin inferencia ni sustracción de productos',
            'outcomes': Counter(row['outcome'] for row in results), 'levels': results}


def request(client, path):
    started = time.perf_counter()
    with path.open('rb') as source:
        response = client.post('/api/analyze', files={'image': (path.name, source, mimetypes.guess_type(path.name)[0])},
                               data={'model_id': 'companero', 'threshold': 30})
    seconds = time.perf_counter() - started
    response.raise_for_status()
    payload = response.json()
    assert payload['low_stock_alert'] is None and payload['threshold_applied'] is False
    return seconds, payload


def run_variant(records, segmenter=None, mode=None, confidence=None, *, application=None):
    trace = {}
    observations = []

    def capture(image):
        trace['image'] = image
        return original_bands(image)

    def with_masks(bands, boxes, gaps, threshold):
        return candidate_bounds(trace['image'], boxes, low_stock_bounds(bands, boxes, gaps, threshold),
                                threshold, segmenter, mode, confidence, observations)

    cases = []
    with (patch.object(api, 'find_rail_bands', capture if segmenter else original_bands),
          patch.object(api, 'low_stock_bounds', with_masks if segmenter else low_stock_bounds),
          TestClient(api.app if application is None else application) as client):
        warmup_time, _ = request(client, records[0][1])
        for cohort, photo, record in records:
            observations.clear()
            seconds, result = request(client, photo)
            levels, unmatched = comparison.compare_shelves(record['shelves'], result['shelves'])
            cases.append({'cohort': cohort, 'image': photo.as_posix(), 'scene_id': record['scene_id'],
                          'seconds': seconds, 'review_status': record['review_status'],
                          'reference_levels': levels, 'unmatched_predictions': unmatched,
                          'excluded_levels': [level for level in record['shelves'] if 'excluded' in level],
                          'mask_fronts': list(observations), 'api_shelves': result['shelves']})
            if 'union_evidence' in result:
                cases[-1]['union_evidence'] = result['union_evidence']
    seconds = [case['seconds'] for case in cases]
    summary = comparison.summarize_labeled(cases)
    summary.update(warmup_seconds=warmup_time, warm_p95_seconds=float(np.percentile(seconds, 95)),
                   requests_over_5s=sum(second > 5 for second in seconds))
    return {'summary': summary, 'cases': cases}


def main():
    torch.set_num_threads(6)
    assert upper_bound(701, 1000) < 30 and upper_bound(700, 1000) == 30 and upper_bound(699, 1000) > 30
    records = [(cohort, base / cohort / 'images' / reference['image'], reference)
               for cohort in comparison.COHORTS for reference in comparison.read_references(cohort)]
    report = {'status': 'exploratorio_con_referencias_en_borrador',
              'hardware': {'cpu': os.getenv('PROCESSOR_IDENTIFIER'), 'logical_cores': os.cpu_count(),
                           'platform': platform.platform(), 'pytorch_threads': torch.get_num_threads(),
                           'accelerator': 'CPU', 'latency': 'FastAPI TestClient, secuencial y en caliente'},
              'threshold_checks': {str(empty): upper_bound(empty, 1000) for empty in (699, 700, 701)},
              'photo_hashes': {photo.as_posix(): comparison.sha256(photo) for _, photo, _ in records},
              'counterfactual': reference_counterfactual(), 'variants': {}}
    settings = [(None, None, None), ('original', 'scene', .50), ('adaptado', 'scene', .50),
                ('adaptado', 'scene', .70), ('adaptado', 'crop', .50)]
    for model, mode, confidence in settings:
        name = f'{model}-{mode}-{confidence:.2f}' if model else 'actual'
        weight = segmenters.get(model)
        result = run_variant(records, GapSegmenter(weight) if weight else None, mode, confidence)
        result['weights_sha256'] = comparison.sha256(weight) if weight else None
        report['variants'][name] = result
        print(name, result['summary'], flush=True)
    target = base / 'comparacion-mascaras-por-nivel-v1.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(report['counterfactual']['outcomes'], target, flush=True)


if __name__ == '__main__':
    main()
