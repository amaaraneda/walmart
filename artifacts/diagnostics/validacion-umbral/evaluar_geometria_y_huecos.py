"""Compara por separado la geometría suplementaria y los pesos de huecos."""

import importlib
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import torch
from fastapi.testclient import TestClient

from backend.model import Detector
from backend.shelf_structure import find_shelf_structure


base = Path('artifacts/diagnostics/validacion-umbral')
comparison = importlib.import_module('artifacts.diagnostics.validacion-umbral.comparar_candidato_stock')
api = importlib.import_module('backend.app')
candidate_path = Path('artifacts/candidates/huecos-con-mascaras-v1/best.pt')


def supplement(image):
    primary = original_bands(image)
    return [*primary, *find_shelf_structure(image)]


original_bands = api.find_rail_bands


def run():
    if not candidate_path.is_file():
        raise FileNotFoundError(candidate_path)
    references = {cohort: comparison.read_references(cohort) for cohort in comparison.COHORTS}
    variants = (
        ('actual', original_bands, api.void_candidate_detector),
        ('geometria_suplementaria', supplement, api.void_candidate_detector),
        ('huecos_con_mascaras', original_bands, Detector(candidate_path, class_name='void', imgsz=512)),
        ('geometria_y_huecos_con_mascaras', supplement, Detector(candidate_path, class_name='void', imgsz=512)),
    )
    outputs = {}
    for name, find_bands, gap_detector in variants:
        with patch.object(api, 'find_rail_bands', find_bands), patch.object(api, 'void_candidate_detector', gap_detector):
            with TestClient(api.app) as client:
                cohorts = {cohort: comparison.run_cohort(client, base / cohort, records)
                           for cohort, records in references.items()}
        cases = [case for cohort in cohorts.values() for case in cohort['cases']]
        summary = comparison.summarize_labeled(cases)
        warm = [case['seconds'] for case in cases[1:]]
        summary.update(first_request_seconds=cases[0]['seconds'], warm_p95_seconds=float(np.percentile(warm, 95)),
                       requests_over_5s=sum(t > 5 for t in warm))
        outputs[name] = {'summary': summary, 'cohorts': cohorts,
                         'gap_checkpoint': gap_detector.weights.as_posix(),
                         'gap_weights_sha256': comparison.sha256(gap_detector.weights)}
        print(name, summary['outcomes'], 'p95', round(summary['warm_p95_seconds'], 3), flush=True)
    target = base / 'comparacion-geometria-huecos-v1.json'
    target.write_text(json.dumps({'status': 'exploratorio_borradores', 'variants': outputs},
                                 ensure_ascii=False, indent=2), encoding='utf8')


if __name__ == '__main__':
    torch.set_num_threads(6)
    run()
