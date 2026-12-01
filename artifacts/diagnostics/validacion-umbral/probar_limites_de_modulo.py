"""Prueba límites laterales corroborados por los rieles y divisores de una góndola."""

import argparse
import importlib
import json
from pathlib import Path
from unittest.mock import patch

import torch

from backend.shelf_rails import Rail, RailBand, find_rail_bands
from backend.shelf_structure import find_shelf_structure
from backend.validate_stock_annotations import validate_dataset, verify_test_reservation
from backend.validation_app import app as validation_app


multiscale = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_huecos_multiescala')
masks = multiscale.masks
diag = multiscale.diag
perspective = multiscale.agreement.unions.perspective
agreement = multiscale.agreement


def rail_y(rail, band, x):
    return rail.y + rail.slope * (x - band.center_x)


def supported_dividers(bands, size):
    width, height = size
    dividers = {}
    for left in bands:
        divider = left.span[1]
        for right in bands:
            if not 0 <= right.span[0] - divider <= .015 * width:
                continue
            if max(abs(rail_y(a, left, divider) - rail_y(b, right, divider))
                   for a, b in ((left.upper, right.upper), (left.lower, right.lower))) > .018 * height:
                continue
            previous = next((position for position in dividers if abs(position - divider) <= .015 * width), divider)
            dividers.setdefault(previous, []).append((left, right))

    supported = {}
    for position, siblings in dividers.items():
        levels = []
        for left, _ in sorted(siblings, key=lambda pair: pair[0].middle(position)):
            level = left.middle(position)
            if not levels or level - levels[-1] > .035 * height:
                levels.append(level)
        if len(levels) >= 3:
            supported[position] = siblings
    return supported


def vertical_overlap(original, module):
    left = max(original.span[0], module.span[0])
    right = min(original.span[1], module.span[1])
    if right - left < .10 * (original.span[1] - original.span[0]):
        return 0
    x = (left + right) / 2
    top1, bottom1 = [rail_y(rail, original, x) for rail in (original.upper, original.lower)]
    top2, bottom2 = [rail_y(rail, module, x) for rail in (module.upper, module.lower)]
    intersection = min(bottom1, bottom2) - max(top1, top2)
    extent = max(bottom1, bottom2) - min(top1, top2)
    return max(0, intersection) / extent if extent > 0 else 0


def align(legacy, structure, size, observations=None):
    dividers = supported_dividers(structure, size)
    corrected = []
    replacements = []
    for band in legacy:
        left, right = band.span
        margin = .10 * (right - left)
        if band.edge_fallback or band.local_module:
            corrected.append(band)
            continue
        compatible = [(min(vertical_overlap(band, a), vertical_overlap(band, b)), a, b)
                      for x, siblings in dividers.items() if left + margin < x < right - margin
                      for a, b in siblings]
        eligible = [(score, a, b) for score, a, b in compatible if score >= .55]
        if not eligible:
            corrected.append(band)
            continue
        modules = sorted(set(module for _, a, b in eligible for module in (a, b)), key=lambda front: front.span[0])
        replacements.extend(modules)
        if observations is not None:
            observations.append({'original': band.outline(), 'modules': [module.outline() for module in modules],
                                 'min_vertical_iou': min(score for score, _, _ in eligible)})
    for front in replacements:
        if not any(diag.polygon_iou(old.outline(), front.outline()) >= .60 for old in corrected):
            corrected.append(front)
    return corrected


def controlled():
    def shelf(a, b, top, bottom, *, narrow=False):
        return RailBand(Rail(a, b, top, 0), Rail(a, b, bottom, 0), 500, local_module=narrow)

    rooms = [shelf(a, b, y, y + 100) for y in (80, 180, 280) for a, b in ((20, 470), (470, 935))]
    truncated = shelf(210, 740, 186, 275)
    assert align([truncated], rooms, (1000, 600)) == rooms[2:4]
    assert align([truncated], rooms[:4], (1000, 600)) == [truncated]
    assert align([shelf(20, 430, 186, 275)], rooms, (1000, 600)) == [shelf(20, 430, 186, 275)]
    narrow = shelf(22, 465, 183, 280, narrow=True)
    assert align([truncated, narrow], rooms, (1000, 600)) == [narrow, rooms[3]]
    three = [shelf(a, b, y, y + 100) for y in (80, 180, 280)
             for a, b in ((20, 320), (320, 640), (640, 935))]
    assert align([shelf(180, 800, 186, 275)], three, (1000, 600)) == three[3:6]
    return {'cuts_only_with_three_supported_levels': True, 'does_not_extend_a_single_module': True,
            'keeps_all_supported_modules': True, 'does_not_duplicate_an_existing_front': True}


def geometry(photo, observations=None):
    legacy = find_rail_bands(photo)
    if not legacy:
        return legacy
    return align(legacy, find_shelf_structure(photo), photo.size, observations)


def isolated_variants(records):
    observations = []
    variants = {'perspectiva': masks.run_variant(records, application=validation_app)}

    original_request = masks.request

    def request(client, path):
        observations.clear()
        seconds, payload = original_request(client, path)
        payload['union_evidence'] = list(observations)
        return seconds, payload

    with (patch.object(masks, 'original_bands', lambda photo: geometry(photo, observations)),
          patch.object(masks, 'request', request)):
        variants['limites'] = masks.run_variant(records, application=validation_app)

    with patch.object(masks, 'original_bands', geometry):
        variants['limites_y_resolucion'] = multiscale.variant(records, 'resolucion')

    return perspective.outline_comparison(records, variants)


def combined_variants(records, *, labeled):
    baseline = {'actual': masks.run_variant(records),
                'perspectiva': masks.run_variant(records, application=validation_app)} if labeled else {}
    outcomes = perspective.outline_comparison(records, baseline)
    with patch.object(masks, 'original_bands', geometry):
        combined = agreement.compare(records, models=('adaptado',), interior=True)
    outcomes['limites_y_acuerdo'] = combined['adaptado']
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--salida', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--combinado', action='store_true')
    mode.add_argument('--regresion', action='store_true')
    mode.add_argument('--revisado', type=Path)
    parser.add_argument('--reserva', type=Path)
    args = parser.parse_args()
    if args.reserva and not args.revisado:
        parser.error('--reserva requiere --revisado')
    torch.set_num_threads(6)
    controls = controlled()
    reservation_sha = None
    if args.revisado:
        if not args.salida:
            parser.error('--revisado requiere --salida')
        try:
            records = validate_dataset(args.revisado, fingerprint=bool(args.reserva))
            samples = [('test_revisado', args.revisado / 'images' / ref['image'], ref)
                       for ref in records if ref['split'] == 'test']
            if not samples or not any('excluded' not in shelf for _, _, ref in samples for shelf in ref['shelves']):
                raise ValueError('el test revisado no contiene niveles evaluables')
            if args.reserva:
                reservation_sha = verify_test_reservation(args.reserva, records)
        except (ValueError, OSError) as exc:
            parser.exit(1, f'ERROR: {exc}\n')
        status = 'test_revisado'
    elif args.regresion:
        samples = agreement.regression_records()
        status = 'regresion_sin_etiquetas'
    else:
        samples = perspective.fascias.inputs()
        status = 'exploratorio_borradores'
    if args.combinado or args.regresion or args.revisado:
        variants = combined_variants(samples, labeled=not args.regresion)
        filename = 'comparacion-limites-combinados-regresion-v1.json' if args.regresion else 'comparacion-limites-combinados-v1.json'
    else:
        variants = isolated_variants(samples)
        filename = 'comparacion-limites-modulo-v2.json'
    if args.reserva:
        try:
            current = validate_dataset(args.revisado, fingerprint=True)
            if verify_test_reservation(args.reserva, current) != reservation_sha:
                raise ValueError('la reserva de test cambió durante la evaluación')
        except (ValueError, OSError) as exc:
            parser.exit(1, f'ERROR: {exc}\n')
    report = {'status': status, 'matching_geometry': 'outlines',
              'controls': controls, 'reservation_sha256': reservation_sha,
              'photo_hashes': {photo.as_posix(): diag.COMPARISON.sha256(photo) for _, photo, _ in samples},
              'variants': variants}
    output = args.salida or diag.BASE / filename
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(output, flush=True)


if __name__ == '__main__':
    main()
