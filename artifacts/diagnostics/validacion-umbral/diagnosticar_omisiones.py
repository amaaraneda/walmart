"""Reproduce las omisiones y rastrea las etapas internas de la API local."""

import argparse
import base64
import importlib
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import torch
from fastapi.testclient import TestClient
from PIL import Image, ImageOps

from backend.shelf_rails import Rail, _merge_rails, _visible_gap_width, low_stock_bounds
from backend.shelf_structure import find_shelf_structure


BASE = Path('artifacts/diagnostics/validacion-umbral')
THRESHOLD = 30
COMPARISON = importlib.import_module('artifacts.diagnostics.validacion-umbral.comparar_candidato_stock')
API = importlib.import_module('backend.app')
OUTPUT = BASE / 'diagnostico-31-omisiones'


def polygon_iou(left, right):
    a = cv2.convexHull(np.array(left, dtype=np.float32))
    b = cv2.convexHull(np.array(right, dtype=np.float32))
    intersection, _ = cv2.intersectConvexConvex(a, b)
    union = cv2.contourArea(a) + cv2.contourArea(b) - intersection
    return intersection / union if union > 0 else 0


def geometry_evidence(reference, bands, products, gaps):
    matches = []
    for index, band in enumerate(bands):
        outline = band.outline()
        overlap = polygon_iou(reference, outline)
        if overlap < .30:
            continue
        width = band.span[1] - band.span[0]
        raw = max((_visible_gap_width(band, gap, []) / width for gap in gaps), default=0)
        eligible = low_stock_bounds([band], [], gaps, THRESHOLD)
        observed = low_stock_bounds([band], products, gaps, THRESHOLD)
        matches.append({'band_index': index, 'outline': outline, 'iou': round(overlap, 4),
                        'strongest_gap_fraction_before_product_contradiction': round(raw, 4),
                        'passes_without_products': bool(eligible), 'passes_with_products': bool(observed)})
    return sorted(matches, key=lambda match: match['iou'], reverse=True)


def cause(regular):
    if not regular:
        return 'geometria_sin_emparejar'
    if any(band['passes_with_products'] for band in regular):
        return 'decision_o_emparejamiento_final'
    if any(band['passes_without_products'] for band in regular):
        return 'detecciones_de_producto_contradicen_hueco'
    if any(band['strongest_gap_fraction_before_product_contradiction'] > .70 for band in regular):
        return 'regla_de_evidencia_de_hueco'
    return 'evidencia_de_hueco_insuficiente'


def assign_structure(levels):
    pairs = sorted(((band['iou'], index, level['image'], band['band_index'])
                    for index, level in enumerate(levels) for band in level['independent_structure']), reverse=True)
    associated = set()
    for _, index, image, band_index in pairs:
        if 'independent_structure_match' not in levels[index] and (image, band_index) not in associated:
            levels[index]['independent_structure_match'] = band_index
            associated.add((image, band_index))
    return len(associated)


def previous_posts(pixels, segments):
    height, width = pixels.shape
    posts = []
    if segments is not None:
        for x1, y1, x2, y2 in segments.reshape(-1, 4).tolist():
            if abs(y2-y1) >= .08 * height and abs(x2-x1) <= .21 * abs(y2-y1):
                slope = (x2-x1) / (y2-y1)
                posts.append(Rail(min(y1, y2), max(y1, y2), x1 + slope * (height/2-y1), slope))
    return _merge_rails(posts, height, width, coverage=.29, continuity=.86)


def run(output=OUTPUT):
    output.mkdir(exist_ok=True)
    baseline = json.loads((BASE / 'comparacion-productos-ampliado-v1.json').read_text(encoding='utf8'))
    conclusions = []
    with TestClient(API.app) as client:
        for cohort, info in baseline['models']['actual']['cohorts'].items():
            records = {ref['image']: ref for ref in COMPARISON.read_references(cohort)}
            for case in info['cases']:
                missed = {r['shelf_id'] for r in case['reference_levels']
                          if r['outcome'] in ('omitted_positive', 'fn')}
                if not missed:
                    continue
                path = BASE / cohort / 'images' / case['image']
                if COMPARISON.sha256(path) != case['sha256']:
                    raise ValueError(f'Imagen distinta de la línea base: {path}')
                evidence = {}

                def trace(bands, products, gaps, threshold):
                    evidence.update(bands=bands, products=products, gaps=gaps)
                    return low_stock_bounds(bands, products, gaps, threshold)

                with patch.object(API, 'low_stock_bounds', trace), path.open('rb') as photo:
                    response = client.post('/api/analyze', files={'image': (path.name, photo, 'image/jpeg')},
                                           data={'model_id': 'companero', 'threshold': THRESHOLD})
                response.raise_for_status()
                payload = response.json()
                assert payload['low_stock_alert'] is None
                replay, _ = COMPARISON.compare_shelves(records[path.name]['shelves'], payload['shelves'])
                observed = {item['shelf_id'] for item in replay if item['outcome'] in ('omitted_positive', 'fn')}
                assert observed == missed, (path, observed, missed)
                prefix = f'{cohort}-{path.stem}'
                (output / f'{prefix}.jpg').write_bytes(base64.b64decode(payload.pop('annotated_image').split(',', 1)[1]))
                with Image.open(path) as photo:
                    photo = ImageOps.exif_transpose(photo).convert('RGB')
                    structures = find_shelf_structure(photo)
                    # When there are no legacy bands, the endpoint skips gap inference.
                    exploratory_gaps = evidence['gaps'] if evidence['bands'] else API.void_candidate_detector.predict(photo)
                payload['measured_rail_bands'] = [band.outline() for band in evidence['bands']]
                payload['gap_inference_with_no_legacy_bands'] = not bool(evidence['bands'])
                payload['exploratory_gaps'] = [[gap.x1, gap.y1, gap.x2, gap.y2, gap.confidence] for gap in exploratory_gaps]
                output_file = output / f'{prefix}.json'
                output_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf8')
                for ref in records[path.name]['shelves']:
                    if ref['shelf_id'] not in missed:
                        continue
                    regular = geometry_evidence(ref['roi'], evidence['bands'], evidence['products'], evidence['gaps'])
                    fallback = geometry_evidence(ref['roi'], structures, evidence['products'], exploratory_gaps)
                    conclusions.append({'image': path.as_posix(), 'api_output': output_file.as_posix(),
                                        'reference_status': records[path.name]['review_status'], 'level': ref['shelf_id'],
                                        'ref_percent': ref['occupancy_percent'], 'cause': cause(regular),
                                        'legacy_geometry': regular, 'independent_structure': fallback})
    assert len(conclusions) == 31
    result = {'summary': dict(Counter(level['cause'] for level in conclusions)),
              'independent_structure_locates': assign_structure(conclusions),
              'independent_structure_confirms_with_products': sum(any(band['passes_with_products'] for band in level['independent_structure']) for level in conclusions),
              'levels': conclusions}
    (output / 'informe.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    print({key: value for key, value in result.items() if key != 'levels'}, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous-posts', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(6)
    if args.previous_posts:
        with patch('backend.shelf_structure._vertical_posts', previous_posts):
            run(args.output or BASE / 'diagnostico-31-omisiones-base')
    else:
        run(args.output or OUTPUT)
