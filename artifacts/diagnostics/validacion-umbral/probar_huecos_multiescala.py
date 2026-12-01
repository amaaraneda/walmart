"""Compara resolución y recortes de contexto para el detector actual de huecos."""

import argparse
import importlib
import json
from dataclasses import replace
from math import ceil, floor
from pathlib import Path
from unittest.mock import patch

import torch

from backend.coverage import Box
from backend.model import Detector
from backend.shelf_perspective import find_perspective_bands
from backend import shelf_rails
from backend.shelf_rails import Rail, RailBand, low_stock_bounds
from backend.shelf_structure import find_shelf_structure
from backend.validation_app import app as validation_app


agreement = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_acuerdo_huecos')
masks = agreement.masks
diag = agreement.diag


def context_windows(width, height):
    if width >= height:
        return [(0, 0, ceil(.68 * width), height), (floor(.32 * width), 0, width, height)]
    return [(0, 0, width, ceil(.68 * height)), (0, floor(.32 * height), width, height)]


def to_image(box, window, size):
    left, top, right, bottom = window
    width, height = size
    margin_x, margin_y = .025 * (right - left), .025 * (bottom - top)
    if ((left and box.x1 <= margin_x) or (right < width and box.x2 >= right - left - margin_x)
            or (top and box.y1 <= margin_y) or (bottom < height and box.y2 >= bottom - top - margin_y)):
        return None
    return Box(box.x1 + left, box.y1 + top, box.x2 + left, box.y2 + top, box.confidence)


def control_views():
    windows = context_windows(900, 650)
    assert windows[0][2] > windows[1][0]
    x1, y1, x2, y2 = windows[1]
    assert to_image(Box(20, 60, 140, 115, .80), windows[1], (900, 650)) == Box(x1 + 20, 60, x1 + 140, 115, .80)
    assert to_image(Box(1, 60, 140, 115, .80), windows[1], (900, 650)) is None
    assert to_image(Box(20, 60, x2 - x1 - 1, 115, .80), windows[1], (900, 650)) is not None
    windows = context_windows(650, 900)
    assert to_image(Box(20, 1, 140, 115, .8), windows[1], (650, 900)) is None
    return {'artificial_boundary_excluded': True, 'actual_image_boundary_kept': True,
            'coordinates_restored_to_original': True}


def detect_tiles(image, predict):
    translated = []
    for window in context_windows(*image.size):
        for box in predict(image.crop(window)):
            mapped = to_image(box, window, image.size)
            if mapped is not None:
                translated.append(mapped)
    return translated


original_gap_interval = shelf_rails._gap_interval


def clipped_gap_interval(band, gap, *, rectify=False):
    original = original_gap_interval(band, gap, rectify=rectify)
    if original is not None or gap.confidence < .50 or band.edge_fallback:
        return original
    left, right = band.span
    center = (left + right) / 2
    height = ((band.lower.y - band.upper.y)
              + (band.lower.slope - band.upper.slope) * (center - band.center_x))
    if abs(band.middle(right) - band.middle(left)) <= .15 * height:
        return None
    return original_gap_interval(replace(band, edge_fallback=True), gap, rectify=rectify)


def control_clipping():
    band = RailBand(Rail(100, 900, 100, .20), Rail(100, 900, 200, .20), 500)
    trials = []
    for right, expected in [(772, 31), (780, 30), (788, 29)]:
        gap = Box(100, band.middle(220), 900, band.middle(right), .9)
        assert original_gap_interval(band, gap) is None
        assert clipped_gap_interval(band, gap) == (220, right)
        with patch.object(shelf_rails, '_gap_interval', clipped_gap_interval):
            result = low_stock_bounds([band], [], [gap], 30)
        assert bool(result) == (expected < 30)
        trials.append({'occupancy_percent': expected, 'candidate': bool(result)})
    return trials


def variant(records, mode, *, interiors=False):
    api = diag.API
    detector = api.void_candidate_detector
    original_predict = detector.predict
    high_res = Detector(detector.weights, class_name='void', imgsz=896) if mode == 'resolucion' else None
    state = {}
    observations = []

    def geometry(image):
        regular = find_perspective_bands(image)
        state['perspective_count'] = len(regular)
        extra = ([shelf for shelf in find_shelf_structure(image)
                  if all(diag.polygon_iou(shelf.outline(), band.outline()) < .60 for band in regular)]
                 if interiors else [])
        return [*regular, *extra]

    def predict(image):
        original = original_predict(image)
        if mode == 'linea_central':
            extra = original
        elif high_res is not None:
            extra = high_res.predict(image)
        else:
            extra = detect_tiles(image, original_predict)
        state['detailed_boxes'] = [box for box in extra if box.confidence >= .50]
        observations.append({'original_boxes': len(original), 'detailed_boxes': len(extra),
                             'detailed_at_confidence_half': len(state['detailed_boxes'])})
        return original

    def bounds(bands, products, gaps, threshold, *, rectify=False):
        if not rectify:
            state['baseline_levels'] = []
        standard = bands[:state['perspective_count']] if rectify else bands
        existing = low_stock_bounds(standard, products, gaps, threshold, rectify=rectify)
        eligible = standard
        if rectify and interiors:
            eligible = [*standard, *(band for band in bands[len(standard):]
                                     if agreement.supported_neighbors(band, bands))]
        # Gap inference may be skipped on a photo without any plausible geometry.
        detailed = state.get('detailed_boxes', [])
        interval = clipped_gap_interval if mode == 'linea_central' else original_gap_interval
        with patch.object(shelf_rails, '_gap_interval', interval):
            trials = low_stock_bounds(eligible, products, detailed, threshold, rectify=rectify)
        known = [*state['baseline_levels'], *existing]
        supported = []
        for shelf in trials:
            if any(diag.polygon_iou(shelf['outline'], row['outline']) >= .50 for row in known):
                continue
            method = 'experimental_sloping_gap_clip' if mode == 'linea_central' else 'experimental_multiscale_gap_frontage'
            row = {**shelf, 'method': method}
            known.append(row)
            supported.append(row)
        state['baseline_levels'] = known
        return [*existing, *supported]

    original_request = masks.request

    def request(client, path):
        state.clear()
        observations.clear()
        seconds, data = original_request(client, path)
        data['union_evidence'] = list(observations)
        return seconds, data

    app = api.create_app(experimental_frontage=geometry)
    with (patch.object(detector, 'predict', predict),
          patch.object(masks, 'low_stock_bounds', bounds),
          patch.object(masks, 'request', request)):
        result = masks.run_variant(records, application=app)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--salida', type=Path)
    parser.add_argument('--linea-central', action='store_true', help='Prueba el recorte de cajas a la línea central física')
    args = parser.parse_args()
    torch.set_num_threads(6)
    records = agreement.unions.perspective.fascias.inputs()
    variants = {'candidato_perspectiva': masks.run_variant(records, application=validation_app)}
    settings = ([('linea_central', False), ('linea_central', True)] if args.linea_central
                else [('resolucion', False), ('recortes', False), ('recortes', True)])
    for mode, interiors in settings:
        name = f'{mode}_interior' if interiors else mode
        result = variant(records, mode, interiors=interiors)
        variants[name] = result
        print(name, result['summary']['outcomes'], 'sin pareja', result['summary']['unmatched_candidates'], flush=True)
    mapped = agreement.unions.perspective.outline_comparison(records, variants)
    report = {'status': 'exploratorio_borradores', 'matching_geometry': 'outlines', 'threshold_percent': 30,
              'controls': control_clipping() if args.linea_central else control_views(),
              'gap_weights_sha256': diag.COMPARISON.sha256(diag.API.void_candidate_detector.weights),
              'photo_hashes': {photo.as_posix(): diag.COMPARISON.sha256(photo) for _, photo, _ in records},
              'variants': mapped}
    output = args.salida or diag.BASE / (
        'comparacion-huecos-linea-central-v1.json' if args.linea_central else 'comparacion-huecos-multiescala-v1.json')
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(output, flush=True)


if __name__ == '__main__':
    main()
