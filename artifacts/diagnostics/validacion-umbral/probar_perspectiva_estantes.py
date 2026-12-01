"""Ensaya frentes de góndola formados por bordes que comparten perspectiva."""

import argparse
import importlib
import json
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageOps

from backend import shelf_structure
from backend.shelf_perspective import find_perspective_bands, perspective_bands


fascias = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_faldones_estantes')
diag = fascias.diag
original_stacks = shelf_structure._repeated_bands
API_RESULTS = diag.BASE / 'comparacion-perspectiva-api-v1.json'




def extract(image, mode):
    def proposals(rails, quality, posts, width, height):
        new = perspective_bands(rails, quality, posts, width, height)
        baseline = original_stacks(rails, quality, posts, width, height)
        return [*new, *(band for band in baseline
                        if not any(diag.polygon_iou(band.outline(), p.outline()) >= .50 for p in new))]

    if mode == 'actual':
        return shelf_structure.find_shelf_structure(image)
    if mode == 'perspectiva':
        return find_perspective_bands(image)
    return shelf_structure.find_shelf_structure(image, group_bands=proposals)


def geometric_comparison(records):
    omissions = {(Path(row['image']).resolve(), row['level']) for row in
                 json.loads((diag.OUTPUT / 'informe.json').read_text(encoding='utf8'))['levels']}
    experiments = {}
    for mode in ('actual', 'perspectiva', 'combinado'):
        totals = Counter()
        cases = []
        for cohort, photo, ref in records:
            with Image.open(photo) as source:
                image = ImageOps.exif_transpose(source).convert('RGB')
            started = time.perf_counter()
            bands = extract(image, mode)
            seconds = time.perf_counter() - started
            levels, unmatched = fascias.compare([level for level in ref['shelves'] if 'excluded' not in level], bands)
            totals.update(proposals=len(bands), unmatched=len(unmatched))
            for level in levels:
                level['previously_omitted_by_api'] = (photo.resolve(), level['level']) in omissions
                if level['iou'] is not None:
                    totals['matched'] += 1
                    totals['matched_when_low'] += level['true_occupancy'] < 30
                    totals['matched_of_31'] += level['previously_omitted_by_api']
            cases.append({'cohort': cohort, 'image': photo.as_posix(), 'scene_id': ref['scene_id'],
                          'review_status': ref['review_status'], 'seconds_geometry': seconds,
                          'outline': [band.outline() for band in bands], 'unmatched': unmatched, 'levels': levels})
        experiments[mode] = {'totals': totals, 'cases': cases,
                             'geometry_p95_seconds': float(np.percentile([c['seconds_geometry'] for c in cases], 95))}
        print(mode, totals, flush=True)
    target = diag.BASE / 'comparacion-perspectiva-v1.json'
    target.write_text(json.dumps(experiments, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def api_comparison(records, *, include_masks=True):
    import torch

    from backend.gap_model import GapSegmenter

    masks = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_mascaras_por_nivel')
    api = diag.API
    original_bands = api.find_rail_bands
    torch.set_num_threads(6)
    outcomes = {'actual': masks.run_variant(records)}
    settings = [('mascaras_original_foto', masks.segmenters['original'], 'scene'),
                ('mascaras_adaptadas_recorte', masks.segmenters['adaptado'], 'crop')]
    if include_masks:
        with patch.object(masks, 'find_shelf_structure', lambda photo: extract(photo, 'perspectiva')):
            for label, weights, mode in settings:
                result = masks.run_variant(records, GapSegmenter(weights), mode, .50)
                result['segmenter_sha256'] = diag.COMPARISON.sha256(weights)
                outcomes[label] = result
                print(label, result['summary'], flush=True)

    def with_perspective(photo):
        return [*original_bands(photo), *extract(photo, 'perspectiva')]

    with patch.object(masks, 'original_bands', with_perspective):
        outcomes['cajas'] = masks.run_variant(records)
    print('cajas', outcomes['cajas']['summary'], flush=True)
    return outcomes


def outline_comparison(records, outcomes):
    from backend.evaluate_stock_threshold import compare_shelves, summarize_labeled

    references = {(cohort, photo.name): reference for cohort, photo, reference in records}
    variants = {}
    for name, result in outcomes.items():
        cases = []
        for case in result['cases']:
            ref = references[case['cohort'], Path(case['image']).name]
            levels, unmatched = compare_shelves(ref['shelves'], case['api_shelves'], geometry='outlines')
            cases.append({**case, 'reference_levels': levels, 'unmatched_predictions': unmatched})
        summary = summarize_labeled(cases)
        summary.update({key: result['summary'][key] for key in
                        ('warm_p95_seconds', 'warmup_seconds', 'requests_over_5s')})
        variants[name] = {'summary': summary, 'cases': cases}
        print('polígonos', name, summary['outcomes'], 'sin pareja', summary['unmatched_candidates'], flush=True)
    return variants


def regression_pilot():
    import torch
    from fastapi.testclient import TestClient

    masks = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_mascaras_por_nivel')
    root = diag.BASE / 'revision-datasets/ajuste'
    pilot = json.loads((root / 'piloto-final.json').read_text(encoding='utf8'))['cases']
    external = json.loads((root / 'barrido-externo-final.json').read_text(encoding='utf8'))
    suites = [('piloto', Path('data/stock_ground_truth_v1/images'), pilot),
              ('huecos_test', Path('data/processed/void_detection_v1/images/test'), external)]
    rows = []
    for suite, directory, manifest in suites:
        for entry in manifest:
            photo = directory / entry['image']
            with Image.open(photo) as source:
                image = ImageOps.exif_transpose(source).convert('RGB')
            bands = extract(image, 'perspectiva')
            rows.append({'suite': suite, 'image': photo.as_posix(), 'sha256': diag.COMPARISON.sha256(photo),
                         'scene_id': entry.get('scene'), 'proposed_outlines': [band.outline() for band in bands]})

    torch.set_num_threads(6)
    api = diag.API
    original_bands = api.find_rail_bands

    def with_perspective(photo):
        return [*original_bands(photo), *extract(photo, 'perspectiva')]

    with TestClient(api.app) as client:
        for row in rows:
            if not row['proposed_outlines']:
                row['api_change'] = 'sin_propuestas_nuevas'
                continue
            photo = Path(row['image'])
            _, original = masks.request(client, photo)
            with patch.object(api, 'find_rail_bands', with_perspective):
                _, trial = masks.request(client, photo)
            row['api_change'] = 'diferente' if trial['shelves'] != original['shelves'] else 'sin_cambio'
            row['candidate_before'] = [shelf for shelf in original['shelves'] if shelf['low_stock_candidate']]
            row['candidate_after'] = [shelf for shelf in trial['shelves'] if shelf['low_stock_candidate']]
    counts = Counter((row['suite'], row['api_change']) for row in rows)
    target = diag.BASE / 'comparacion-perspectiva-regresion-v1.json'
    target.write_text(json.dumps({'status': 'regresion_sin_etiquetas_revisadas',
                                  'summary': [{'suite': suite, 'change': change, 'count': count}
                                              for (suite, change), count in sorted(counts.items())],
                                  'cases': rows},
                                 ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print('regresión', counts, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', action='store_true')
    parser.add_argument('--poligonos', action='store_true', help='Empareja por contornos las respuestas guardadas')
    parser.add_argument('--regresion', action='store_true', help='Comprueba la vía propuesta en el piloto y el test de huecos')
    parser.add_argument('--revisado', type=Path, help='Directorio del test reservado con images/ y annotations/')
    parser.add_argument('--salida', type=Path, help='Destino para la comparación de referencias revisadas')
    args = parser.parse_args()
    if args.revisado:
        if args.api or args.poligonos or args.regresion or not args.salida:
            parser.error('--revisado requiere --salida y se ejecuta por separado de la evaluación de borradores')
        from backend.validate_stock_annotations import validate_dataset

        try:
            records = [('test_revisado', args.revisado / 'images' / record['image'], record)
                       for record in validate_dataset(args.revisado) if record['split'] == 'test']
            if not records or not any('excluded' not in shelf for _, _, record in records for shelf in record['shelves']):
                raise ValueError('El test revisado no contiene niveles evaluables')
        except ValueError as exc:
            parser.exit(1, f'ERROR: {exc}\n')
        outcomes = outline_comparison(records, api_comparison(records, include_masks=False))
        args.salida.parent.mkdir(parents=True, exist_ok=True)
        args.salida.write_text(json.dumps({'status': 'test_revisado', 'matching_geometry': 'outlines',
                                           'photo_hashes': {path.as_posix(): diag.COMPARISON.sha256(path)
                                                            for _, path, _ in records},
                                           'variants': outcomes}, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
        return

    records = fascias.inputs()
    if args.api or not (args.poligonos or args.regresion):
        geometric_comparison(records)
    if args.api:
        outcomes = api_comparison(records)
        API_RESULTS.write_text(json.dumps({'status': 'exploratorio_borradores', 'variants': outcomes},
                                          ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    if args.poligonos:
        report = json.loads(API_RESULTS.read_text(encoding='utf8'))
        checked = outline_comparison(records, report['variants'])
        target = diag.BASE / 'comparacion-perspectiva-api-poligonos-v1.json'
        target.write_text(json.dumps({'status': report['status'], 'matching_geometry': 'outlines',
                                      'variants': checked}, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    if args.regresion:
        regression_pilot()


if __name__ == '__main__':
    main()
