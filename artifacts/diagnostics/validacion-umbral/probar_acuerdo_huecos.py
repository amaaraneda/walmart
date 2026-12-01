"""Contrasta cajas débiles de huecos con evidencia de segmentación dentro del estante."""

import argparse
import importlib
import json
from math import ceil
from pathlib import Path
from unittest.mock import patch

import numpy as np
import torch
from PIL import Image

from backend.coverage import Box
from backend.gap_model import GapSegmenter
from backend.shelf_perspective import find_perspective_bands
from backend.shelf_rails import Rail, RailBand, _gap_interval, low_stock_bounds
from backend.shelf_structure import find_shelf_structure


unions = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_union_huecos')
masks = unions.masks
diag = unions.diag


def neighbor_sides(band, bands):
    left, right = band.span
    tolerance = .20 * (right - left)
    support = set()
    for neighbor in bands:
        a, b = neighbor.span
        if neighbor == band or abs(a - left) > tolerance or abs(b - right) > tolerance:
            continue
        shared = max(a, left), min(b, right)
        middle = sum(shared) / 2
        below = neighbor.middle(middle) > band.middle(middle)
        edge = band.lower if below else band.upper
        candidate_edge = neighbor.upper if below else neighbor.lower

        def separation(x):
            actual = edge.y + edge.slope * (x - band.center_x)
            nearby = candidate_edge.y + candidate_edge.slope * (x - neighbor.center_x)
            height = band.lower.y - band.upper.y + (band.lower.slope - band.upper.slope) * (x - band.center_x)
            return abs(actual - nearby), height

        if all(delta <= max(2, .10 * height) for delta, height in map(separation, shared)):
            support.add('below' if below else 'above')
    return support


def supported_neighbors(band, bands):
    return neighbor_sides(band, bands) == {'above', 'below'}


def confirmations(source, bands, products, gaps, baselines, segmenter, threshold, observations, *, interior=False):
    weak = [gap for gap in gaps if .25 <= gap.confidence < .50]
    if not weak:
        return []
    pixels = np.asarray(source)
    confirmed = []
    already = list(baselines)
    for band in bands:
        if band.edge_fallback:
            continue
        outline = band.outline()
        if any(diag.polygon_iou(outline, row['outline']) >= .50 for row in already):
            continue
        left, right = band.span
        width = right - left
        matching = []
        for gap in weak:
            interval = _gap_interval(band, gap, rectify=True)
            if interval and interval[1] - interval[0] > .70 * width:
                matching.append((gap, interval))
        if not matching:
            continue
        frame = masks.rectified.rectify(pixels, band)
        if frame is None:
            continue
        crop, matrix, rectified_width, height, margin = frame
        nearby = [product for product in products
                  if band.contains((product.x1 + product.x2) / 2, (product.y1 + product.y2) / 2)]
        projected = masks.rectified.projected_boxes(nearby, matrix)
        probabilities = segmenter.predict(crop)[margin:margin + height]
        intervals, mask_maximum = masks.frontage(probabilities, projected, .50)
        best_width = 0
        tested = []
        for gap, (start, end) in matching:
            x1, x2 = [(value - left) * rectified_width / width for value in (start, end)]
            overlap = sum(max(0.0, min(end, x2) - max(start, x1)) for start, end in intervals)
            tested.append({'confidence': gap.confidence, 'gap_bounds_rectified': [x1, x2],
                           'shared_empty_fraction': overlap / rectified_width})
            best_width = max(best_width, overlap)
        maximum = ceil(1000 * (rectified_width - best_width) / rectified_width - 1e-9) / 10
        observation = {'outline': outline, 'mask_only_maximum_percent': mask_maximum, 'weak_boxes': tested,
                       'combined_upper_bound_percent': maximum}
        observations.append(observation)
        if maximum < min(threshold, 50):
            result = masks.proposal(band, nearby, maximum)
            result['method'] = 'experimental_gap_model_consensus'
            already.append(result)
            supported = supported_neighbors(band, bands)
            observation['adjacent_levels_supported'] = supported
            if supported or not interior:
                confirmed.append(result)
    return confirmed


def prepare_analysis(segmenter, *, interior):
    state = {}
    observations = []

    def geometry(photo):
        state['photo'] = photo
        perspective = find_perspective_bands(photo)
        state['perspective_count'] = len(perspective)
        return [*perspective, *(band for band in find_shelf_structure(photo)
                                if not any(diag.polygon_iou(band.outline(), known.outline()) >= .60
                                           for known in perspective))]

    def bounds(bands, products, gaps, threshold, *, rectify=False):
        usable = bands[:state['perspective_count']] if rectify else bands
        native = low_stock_bounds(usable, products, gaps, threshold, rectify=rectify)
        if not rectify:
            state.update(native_bounds=native, native_bands=bands)
            return native
        confirmed = confirmations(state['photo'], [*state['native_bands'], *bands], products, gaps,
                                  [*state['native_bounds'], *native], segmenter, threshold, observations,
                                  interior=interior)
        return [*native, *confirmed]

    return diag.API.create_app(experimental_frontage=geometry), bounds, observations


def compare(records, *, previous=None, models=('adaptado', 'original'), interior=False):
    variants = {'candidato_perspectiva': previous} if previous else {}
    for name in models:
        segmenter = GapSegmenter(masks.segmenters[name])
        application, bounds, observations = prepare_analysis(segmenter, interior=interior)

        def request(client, path):
            observations.clear()
            seconds, result = original_request(client, path)
            result['union_evidence'] = list(observations)
            return seconds, result

        original_request = masks.request
        with patch.object(masks, 'low_stock_bounds', bounds), patch.object(masks, 'request', request):
            outcome = masks.run_variant(records, application=application)
        print(name, outcome['summary'], flush=True)
        rematched = unions.perspective.outline_comparison(records, {name: outcome})
        variants.update(rematched)
        variants[name]['segmenter_sha256'] = diag.COMPARISON.sha256(segmenter.weights)
    return variants


def controlled():
    source = Image.new('RGB', (500, 180), '#909090')
    band = RailBand(Rail(0, 500, 30, 0), Rail(0, 500, 130, 0), 250)
    above = RailBand(Rail(0, 500, 0, 0), band.upper, 250)
    below = RailBand(band.lower, Rail(0, 500, 170, 0), 250)
    weak = Box(25, 55, 475, 105, .35)

    class ControlledMask:
        def __init__(self, occupancy):
            self.empty_columns = 5 * (100 - occupancy)

        def predict(self, image):
            result = np.zeros((image.height, image.width), dtype=np.float32)
            result[:, 25:25 + self.empty_columns] = 1
            return result

    checks = []
    for occupancy in (29, 30, 31):
        predictor = ControlledMask(occupancy)
        traced = []
        predictions = confirmations(source, [above, band, below], [], [weak], [], predictor, 30, traced, interior=True)
        assert traced[0]['combined_upper_bound_percent'] == occupancy
        assert bool(predictions) == (occupancy < 30)
        checks.append({'known_percent': occupancy, 'confirmed': bool(predictions)})
    assert not confirmations(source, [above, band], [], [weak], [], ControlledMask(29), 30, [], interior=True)
    return checks


def regression_records():
    root = diag.BASE / 'revision-datasets/ajuste'
    pilot = json.loads((root / 'piloto-final.json').read_text(encoding='utf8'))['cases']
    reserved = json.loads((root / 'barrido-externo-final.json').read_text(encoding='utf8'))
    sets = (('piloto', Path('data/stock_ground_truth_v1/images'), pilot),
            ('huecos_test', Path('data/processed/void_detection_v1/images/test'), reserved))
    return [(name, directory / photo['image'], {'image': photo['image'],
                                              'scene_id': photo.get('scene', photo['image']),
                                              'review_status': 'sin_etiquetas', 'shelves': []})
            for name, directory, photos in sets for photo in photos]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--regresion', action='store_true', help='Prueba el candidato adaptado en fotos sin etiquetas')
    parser.add_argument('--interior', action='store_true', help='Exige rieles vecinos por arriba y por abajo')
    args = parser.parse_args()
    torch.set_num_threads(6)
    base = diag.BASE
    if args.regresion:
        records = regression_records()
        variants = compare(records, models=('adaptado',), interior=args.interior)
        status = 'regresion_sin_etiquetas'
        target = base / 'comparacion-acuerdo-regresion-v1.json'
    else:
        records = unions.perspective.fascias.inputs()
        previous = json.loads((base / 'comparacion-union-huecos-v1.json').read_text(encoding='utf8'))
        variants = compare(records, previous=previous['variants']['candidato_perspectiva'],
                           models=('adaptado',) if args.interior else ('adaptado', 'original'),
                           interior=args.interior)
        status = 'exploratorio_borradores'
        target = base / 'comparacion-acuerdo-huecos-v1.json'
    report = {'status': status, 'matching_geometry': 'outlines', 'threshold_percent': 30,
              'requires_adjacent_levels': args.interior,
              'synthetic_controls': controlled(),
              'photo_hashes': {path.as_posix(): diag.COMPARISON.sha256(path) for _, path, _ in records},
              'variants': variants}
    if args.interior:
        target = target.with_name(target.stem + '-interior' + target.suffix)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(target, flush=True)


if __name__ == '__main__':
    main()
