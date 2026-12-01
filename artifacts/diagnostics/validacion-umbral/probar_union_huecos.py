"""Prueba si varias cajas de huecos respaldan el 30 % en el mismo estante."""

import argparse
import importlib
import json
from math import ceil
from pathlib import Path
from unittest.mock import patch

import torch

from backend.coverage import Box, union_length
from backend.shelf_perspective import find_perspective_bands
from backend.shelf_rails import Rail, RailBand, _gap_interval, _product_intervals, low_stock_bounds
from backend.shelf_structure import find_shelf_structure
from backend.validation_app import app as validation_app


perspective = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_perspectiva_estantes')
masks = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_mascaras_por_nivel')
diag = perspective.diag


def evidence(band, gaps, products, *, confidence, rectify):
    left, right = band.span
    intervals = []
    for gap in gaps:
        if gap.confidence < confidence:
            continue
        interval = _gap_interval(band, gap, rectify=rectify)
        if interval is not None:
            intervals.append(interval)
    if not intervals:
        return {'parts': 0, 'maximum_percent': None, 'covered_fraction': 0.0}

    # Keep disjoint intervals. Overlapping copies must not manufacture new evidence.
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    occupied = _product_intervals(band, products, rectify=rectify)
    proven = []
    for start, end in merged:
        contradicted = union_length([(max(start, a), min(end, b)) for a, b in occupied if a < end and b > start])
        residual = (end - start) - contradicted
        if residual >= .05 * (right - left):
            proven.append(residual)
    uncovered = sum(proven)
    maximum = ceil(1000 * (right - left - uncovered) / (right - left) - 1e-9) / 10
    return {'parts': len(proven), 'maximum_percent': maximum, 'covered_fraction': uncovered / (right - left),
            'intervals_before_products': merged}


def merged_bounds(bands, products, gaps, threshold, *, rectify=False, observations):
    results = low_stock_bounds(bands, products, gaps, threshold, rectify=rectify)
    original = {tuple(shelf['outline']) for shelf in results}
    for band in bands:
        if band.edge_fallback:
            continue
        outline = band.outline()
        if tuple(outline) in original:
            continue
        nearby = [product for product in products
                  if band.contains((product.x1 + product.x2) / 2, (product.y1 + product.y2) / 2)]
        confidence = .65 if band.local_module else .50
        strong = evidence(band, gaps, nearby, confidence=confidence, rectify=rectify)
        relaxed = evidence(band, gaps, nearby, confidence=.25, rectify=rectify)
        observations.append({'outline': outline, 'rectified': rectify, 'minimum_confidence': confidence,
                             'strong': strong, 'all_detections': relaxed})
        if strong['parts'] >= 2 and strong['maximum_percent'] < min(threshold, 50):
            proposal = masks.proposal(band, nearby, strong['maximum_percent'])
            proposal['method'] = 'experimental_merged_gap_frontage'
            results.append(proposal)
    return results


def supplement(photo):
    perspective_bands = find_perspective_bands(photo)
    return [*perspective_bands, *(shelf for shelf in find_shelf_structure(photo)
                                 if all(diag.polygon_iou(shelf.outline(), trial.outline()) < .60
                                        for trial in perspective_bands))]


def controlled():
    band = RailBand(Rail(0, 1000, 30, 0), Rail(0, 1000, 130, 0), 500)
    second = Box(600, 55, 950, 105, .90)
    trials = []
    for right, expected in [(390, 31), (400, 30), (410, 29)]:
        first = Box(50, 55, right, 105, .90)
        result = evidence(band, [first, first, second], [], confidence=.50, rectify=False)
        assert result['maximum_percent'] == expected and result['parts'] == 2
        assert not low_stock_bounds([band], [], [first, second], 30)
        detected = merged_bounds([band], [], [first, first, second], 30, observations=[])
        assert bool(detected) == (expected < 30)
        trials.append({'known_percent': expected, 'upper_bound_percent': result['maximum_percent'],
                       'candidate': bool(detected), 'duplicate_gap_counted_once': True})
    first = Box(50, 55, 410, 105, .90)
    product = Box(600, 51, 650, 111, .9)
    assert not merged_bounds([band], [product, product], [first, second], 30, observations=[])
    return trials


def compare(records):
    torch.set_num_threads(6)
    reports = {'actual': masks.run_variant(records),
               'candidato_perspectiva': masks.run_variant(records, application=validation_app)}
    for label, application in [('union_perspectiva', validation_app),
                               ('union_y_contornos', diag.API.create_app(experimental_frontage=supplement))]:
        observed = []

        def with_union(bands, products, gaps, threshold, *, rectify=False):
            return merged_bounds(bands, products, gaps, threshold, rectify=rectify, observations=observed)

        def reset_observations(client, path):
            observed.clear()
            seconds, payload = original_request(client, path)
            payload['union_evidence'] = list(observed)
            return seconds, payload

        original_request = masks.request
        # Keep trace data with the photo even when the endpoint abstains.
        with patch.object(masks, 'low_stock_bounds', with_union), patch.object(masks, 'request', reset_observations):
            reports[label] = masks.run_variant(records, application=application)
    return perspective.outline_comparison(records, reports)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--salida', type=Path, default=diag.BASE / 'comparacion-union-huecos-v1.json')
    args = parser.parse_args()
    records = perspective.fascias.inputs()
    report = {'status': 'exploratorio_borradores', 'matching_geometry': 'outlines', 'threshold_percent': 30,
              'synthetic_controls': controlled(),
              'photo_hashes': {photo.as_posix(): diag.COMPARISON.sha256(photo) for _, photo, _ in records},
              'variants': compare(records)}
    args.salida.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(args.salida, flush=True)


if __name__ == '__main__':
    main()
