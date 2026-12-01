"""Compara el ancho en píxeles y el ancho rectificado de los frentes oblicuos."""

import argparse
import importlib
import json
import os
import platform
from math import ceil
from pathlib import Path
from unittest.mock import patch

import torch

from backend.coverage import Box
from backend.shelf_rails import Rail, RailBand, _visible_gap_width, low_stock_bounds
from backend.validate_stock_annotations import validate_dataset, verify_test_reservation
from backend.validation_app import app as validation_app


perspective = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_perspectiva_estantes')
masks = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_mascaras_por_nivel')
diag = perspective.diag


def controls():
    rows = []
    left, right, y = 100, 900, 100
    width = right - left
    for label, height_left, height_right, start in (
            ('lejos_a_cerca', 80, 240, .10), ('cerca_a_lejos', 240, 80, .05)):
        lower = Rail(left, right, y + (height_left + height_right) / 2,
                     (height_right - height_left) / width)
        band = RailBand(Rail(left, right, y, 0), lower, 500)

        def image_x(fraction):
            part = fraction / height_right
            return left + width * part / ((1 - fraction) / height_left + part)

        for occupancy in (25, 30, 35):
            end = start + (100 - occupancy) / 100
            gap = Box(image_x(start), 107, image_x(end), 247, .9)
            trials = {}
            for mode, rectify in [('pixeles', False), ('rectificado', True)]:
                gap_width = _visible_gap_width(band, gap, [], rectify=rectify)
                percent = ceil(1000 * (width - gap_width) / width - 1e-9) / 10
                trials[mode] = {'maximum_occupancy_percent': percent, 'candidate': bool(
                    low_stock_bounds([band], [], [gap], 30, rectify=rectify))}
            assert trials['rectificado']['maximum_occupancy_percent'] == occupancy
            assert trials['rectificado']['candidate'] == (occupancy < 30)
            rows.append({'direction': label, 'known_occupancy_percent': occupancy, **trials})
    return rows


def compare(records):
    torch.set_num_threads(6)
    outcomes = perspective.api_comparison(records, include_masks=False)
    actual_bands = diag.API.find_rail_bands

    def add_oblique(photo):
        return [*actual_bands(photo), *perspective.extract(photo, 'perspectiva')]

    def rectify_all(bands, products, gaps, threshold):
        return low_stock_bounds(bands, products, gaps, threshold, rectify=True)

    outcomes['rectificar_nuevos'] = masks.run_variant(records, application=validation_app)
    with patch.object(masks, 'original_bands', add_oblique), patch.object(masks, 'low_stock_bounds', rectify_all):
        outcomes['rectificar_todos'] = masks.run_variant(records)
    return perspective.outline_comparison(records, outcomes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revisado', type=Path, help='Directorio reservado con images/ y annotations/')
    parser.add_argument('--reserva', type=Path, help='Reserva para cotejar fotos y etiquetas de test')
    parser.add_argument('--salida', type=Path, help='Informe JSON de destino')
    args = parser.parse_args()
    reservation_sha = None
    if args.reserva and not args.revisado:
        parser.error('--reserva requiere --revisado')
    if args.revisado:
        if not args.salida:
            parser.error('--revisado requiere --salida')
        try:
            validated = validate_dataset(args.revisado, fingerprint=bool(args.reserva))
            records = [('test_revisado', args.revisado / 'images' / record['image'], record)
                       for record in validated if record['split'] == 'test']
            if not records or not any('excluded' not in level for _, _, ref in records for level in ref['shelves']):
                raise ValueError('El test revisado debe incluir niveles evaluables')
            if args.reserva:
                reservation_sha = verify_test_reservation(args.reserva, validated)
        except (ValueError, OSError) as exc:
            parser.exit(1, f'ERROR: {exc}\n')
        status = 'test_revisado'
    else:
        records = perspective.fascias.inputs()
        status = 'exploratorio_borradores'
    synthetic = controls()
    report = {'status': status, 'matching_geometry': 'outlines', 'threshold_percent': 30,
              'controls': {'scope': 'Geometría proyectiva sintética y cajas de hueco conocidas', 'cases': synthetic},
              'hardware': {'cpu': os.getenv('PROCESSOR_IDENTIFIER'), 'os': platform.platform(),
                           'torch_threads': 6, 'latency': 'FastAPI TestClient en CPU y en caliente'},
              'weight_hashes': {name: diag.COMPARISON.sha256(detector.weights) for name, detector in (
                  ('productos', diag.API.companion_detector), ('huecos', diag.API.void_candidate_detector))},
              'photo_hashes': {photo.as_posix(): diag.COMPARISON.sha256(photo) for _, photo, _ in records},
              'variants': compare(records)}
    if args.reserva:
        try:
            current = validate_dataset(args.revisado, fingerprint=True)
            if verify_test_reservation(args.reserva, current) != reservation_sha:
                raise ValueError('la reserva de test cambió durante la evaluación')
        except (ValueError, OSError) as exc:
            parser.exit(1, f'ERROR: {exc}\n')
        report['reservation_sha256'] = reservation_sha
    output = args.salida or diag.BASE / 'comparacion-ancho-rectificado-v1.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(output, flush=True)


if __name__ == '__main__':
    main()
