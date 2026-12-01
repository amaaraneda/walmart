"""Perfiles comparables de arranque y de análisis para el runtime portable."""

import argparse
import importlib
import json
import mimetypes
import os
import time
from pathlib import Path

import cv2
from fastapi.testclient import TestClient
from PIL import Image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', nargs='+', type=Path)
    parser.add_argument('--opencv', type=int)
    parser.add_argument('--prepare', choices=('none', 'primary', 'all'), default='none')
    parser.add_argument('--candidate', action='store_true')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.opencv is not None:
        cv2.setNumThreads(args.opencv)
    timing = {}
    started = time.perf_counter()
    module = importlib.import_module('backend.app')
    server = importlib.import_module('backend.validation_app').app if args.candidate else module.app
    imported = time.perf_counter()
    timing['api_import_seconds'] = imported - started
    models = {'none': (), 'primary': (module.companion_detector,),
              'all': (module.companion_detector, module.void_candidate_detector, module.detector)}
    for detector in models[args.prepare]:
        detector.predict(Image.new('RGB', (detector.imgsz, detector.imgsz), '#727272'))
    prepared = time.perf_counter()
    timing['model_preparation_seconds'] = prepared - imported
    cases = []
    with TestClient(server) as client:
        for path in args.images:
            before = time.perf_counter()
            with path.open('rb') as photo:
                response = client.post('/api/analyze', files={'image': (path.name, photo, mimetypes.guess_type(path.name)[0])})
            seconds = time.perf_counter() - before
            response.raise_for_status()
            result = response.json()
            assert result['low_stock_alert'] is None and result['threshold_applied'] is False
            cases.append({'image': path.name, 'seconds': seconds, 'shelves': result['shelves'],
                          'candidate': result['low_stock_candidate'], 'geometric_mode': result['frontage_mode']})
    timing['import_preparation_first_seconds'] = sum(timing.values()) + cases[0]['seconds']
    report = {'omp_threads': os.environ.get('OMP_NUM_THREADS'), 'opencv_threads': cv2.getNumThreads(),
              'preparation': args.prepare, 'timing': timing, 'cases': cases}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(args.output.name, report['timing'], [round(case['seconds'], 3) for case in cases], flush=True)


if __name__ == '__main__':
    main()
