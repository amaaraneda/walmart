"""Compara el checkpoint actual con un candidato en fotos con borradores locales."""

import argparse
import hashlib
import importlib
import json
import mimetypes
import time
from pathlib import Path

import numpy as np
import torch
from fastapi.testclient import TestClient

from backend.evaluate_stock_threshold import THRESHOLD, compare_shelves, summarize_labeled
from backend.model import Detector
from backend.validate_stock_annotations import validate_dataset, validate_record


ROOT = Path.cwd()
BASE = ROOT / 'artifacts/diagnostics/validacion-umbral'
TRAINING = ROOT / 'artifacts/candidates/productos-ampliado-v1'
COHORTS = {
    'lote-nuevo-reservado': 'Fotos públicas seleccionadas, referencias preliminares por tramo.',
    'lote-bajo-stock': 'Regresión de escenas públicas utilizadas antes en el diagnóstico.',
    'lote-reservado': 'Regresión de referencias públicas y del conjunto de huecos.',
    'prueba-escenas-locales': 'Dos vistas del mismo estante de Roboflow, de la validación del detector de huecos.',
}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_references(name):
    root = BASE / name
    records = validate_dataset(root, require_reviewed=False)
    if name == 'lote-reservado':
        correction = next((BASE / 'segunda-revision').glob('*WA0298*-corrigido.json'))
        corrected = validate_record(json.loads(correction.read_text(encoding='utf8')), root, require_reviewed=False)
        records = [corrected if r['scene_id'] == corrected['scene_id'] else r for r in records]
    return records


def run_cohort(client, root, records):
    cases = []
    for record in records:
        photo = root / 'images' / record['image']
        started = time.perf_counter()
        with photo.open('rb') as source:
            response = client.post('/api/analyze', files={'image': (photo.name, source, mimetypes.guess_type(photo.name)[0])},
                                   data={'model_id': 'companero', 'threshold': THRESHOLD})
        response.raise_for_status()
        elapsed = time.perf_counter() - started
        result = response.json()
        if result['low_stock_alert'] is not None:
            raise RuntimeError('Se detectó un aviso operativo activo durante el ensayo')
        levels, unmatched = compare_shelves(record['shelves'], result['shelves'])
        cases.append({'image': photo.name, 'scene_id': record['scene_id'], 'seconds': round(elapsed, 3),
                      'sha256': sha256(photo), 'review_status': record['review_status'],
                      'reference_levels': levels, 'unmatched_predictions': unmatched,
                      'excluded_levels': [level for level in record['shelves'] if 'excluded' in level]})
    return {'summary': summarize_labeled(cases), 'cases': cases}


def compare(reviewed_root=None, target=None):
    module = importlib.import_module('backend.app')
    live = module.companion_detector
    candidate = Detector(TRAINING / 'best.pt', imgsz=live.imgsz)
    if reviewed_root:
        records = [r for r in validate_dataset(reviewed_root, require_reviewed=False) if r['split'] == 'test']
        if not records or any(r['review_status'] != 'reviewed' for r in records):
            raise ValueError('El conjunto test debe contener referencias revisadas y ningún borrador')
        if not any('excluded' not in level for r in records for level in r['shelves']):
            raise ValueError('Test no contiene niveles evaluables')
        train_manifest = ROOT / 'artifacts/datasets/productos-ampliado-v1/manifest.json'
        train_images = {row['sha256'] for row in json.loads(train_manifest.read_text(encoding='utf8'))['images']
                        if row['split'] == 'train'}
        for record in records:
            if sha256(reviewed_root / 'images' / record['image']) in train_images:
                raise ValueError(f"Imagen repetida del entrenamiento del candidato: {record['image']}")
        dataset_info = {'test-revisado': 'Referencias revisadas suministradas para la comparación.'}
        datasets = {'test-revisado': (reviewed_root, records)}
        status = 'comparacion_con_referencias_revisadas'
    else:
        dataset_info = COHORTS
        datasets = {name: (BASE / name, read_references(name)) for name in COHORTS}
        status = 'diagnostico_con_anotaciones_en_borrador'
    results = {'status': status, 'threshold_percent': THRESHOLD, 'cohorts': dataset_info, 'models': {}}

    # La sustitución del peso queda confinada a este proceso y conserva el detector
    # corroborador, el detector de huecos y la ruta de análisis de la aplicación.
    try:
        for label, model in [('actual', live), ('candidato', candidate)]:
            module.companion_detector = model
            model_results = {'checkpoint': model.weights.relative_to(ROOT).as_posix(),
                             'weights_sha256': sha256(model.weights), 'cohorts': {}}
            with TestClient(module.app) as client:
                for name, (directory, records) in datasets.items():
                    run = run_cohort(client, directory, records)
                    model_results['cohorts'][name] = run
                    print(label, name, json.dumps(run['summary']['outcomes']), flush=True)
            all_cases = [case for run in model_results['cohorts'].values() for case in run['cases']]
            model_results['summary'] = summarize_labeled(all_cases)
            warm = [case['seconds'] for case in all_cases[1:]]
            model_results['summary'].update(
                images=len(all_cases), first_request_seconds=all_cases[0]['seconds'],
                warm_p95_seconds=float(np.percentile(warm, 95)) if warm else None,
            )
            results['models'][label] = model_results
    finally:
        module.companion_detector = live

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(results, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(target, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reviewed-root', type=Path, help='Conjunto con images/ y annotations/ revisadas')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.reviewed_root and not args.output:
        parser.error('--output es necesario para comparar un lote revisado')
    torch.set_num_threads(6)
    try:
        compare(args.reviewed_root, args.output or BASE / 'comparacion-productos-ampliado-v1.json')
    except ValueError as exc:
        parser.exit(1, f'ERROR: {exc}\n')
