"""Busca caras de repisa antes de proponer el frente útil entre dos repisas."""

import argparse
import importlib
import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageOps

from backend import shelf_structure
from backend.shelf_rails import Rail, RailBand


diag = importlib.import_module('artifacts.diagnostics.validacion-umbral.diagnosticar_omisiones')
at = shelf_structure._height_at
original_stacks = shelf_structure._repeated_bands


@dataclass(frozen=True)
class Fascia:
    upper: Rail
    lower: Rail
    left: float
    right: float
    contrast: float


def fascia_candidates(rails, pixels):
    height, width = pixels.shape
    center = width / 2
    candidates = []
    for index, upper in enumerate(rails):
        for lower in rails[index + 1:]:
            left, right = max(upper.left, lower.left), min(upper.right, lower.right)
            if right - left < .31 * width or right - left < .70 * min(
                    upper.right - upper.left, lower.right - lower.left):
                continue
            x = np.linspace(left + 2, right - 2, 72).round().astype(int)
            top, bottom = at(upper, x, center), at(lower, x, center)
            depths = bottom - top
            if min(depths) < 3 or max(depths) > .095 * height or min(depths) < .4 * max(depths):
                continue
            sampled = np.rint(np.stack((top - 3, top + .3 * depths, top + .7 * depths, bottom + 3))).astype(int)
            inside = (sampled[0] >= 0) & (sampled[-1] < height)
            if inside.mean() < .90:
                continue
            black_top, face_top, face_bottom, black_bottom = pixels[sampled[:, inside], x[inside]].astype(float)
            contrast = np.minimum(face_top - black_top, face_bottom - black_bottom)
            supported = float(np.mean(contrast >= 10))
            if supported >= .50:
                candidates.append(Fascia(upper, lower, left, right, supported))

    distinct = []
    for fascia in sorted(candidates, key=lambda f: f.contrast * (f.right - f.left), reverse=True):
        if any((fascia.upper in (old.upper, old.lower) or fascia.lower in (old.upper, old.lower))
               and min(fascia.right, old.right) - max(fascia.left, old.left) > .6 * min(
                   fascia.right - fascia.left, old.right - old.left) for old in distinct):
            continue
        distinct.append(fascia)
    return sorted(distinct, key=lambda rim: rim.upper.y)


def fascia_bands(rails, posts, pixels):
    height, width = pixels.shape
    center = width / 2
    rims = fascia_candidates(rails, pixels)
    bands = []
    for index, upper in enumerate(rims):
        for lower in rims[index + 1:]:
            left, right = max(upper.left, lower.left), min(upper.right, lower.right)
            span = right - left
            if span < .40 * width:
                continue
            x = (left + right) / 2
            separation = [at(lower.upper, at_x, center) - at(upper.lower, at_x, center)
                          for at_x in (left, right)]
            upper_height = at(upper.lower, x, center) - at(upper.upper, x, center)
            lower_height = at(lower.lower, x, center) - at(lower.upper, x, center)
            if (min(separation) < .055 * height or max(separation) > .72 * height
                    or sum(separation) / 2 < 1.7 * max(upper_height, lower_height)):
                continue
            intermediate = any(
                min(right, middle.right) - max(left, middle.left) >= .60 * span
                and at(upper.lower, x, center) < at(middle.upper, x, center) < at(lower.upper, x, center)
                for middle in rims)
            if intermediate:
                continue
            for start, end in shelf_structure._split_stack(
                    [upper.upper, upper.lower, lower.upper, lower.lower], left, right, posts, width, height):
                bands.append(RailBand(Rail(start, end, upper.lower.y, upper.lower.slope),
                                      Rail(start, end, lower.upper.y, lower.upper.slope), center))
    return bands


def extract(image, mode):
    gray = image.convert('L')
    gray.thumbnail((768, 768))
    pixels = np.asarray(gray)

    def substitute(rails, quality, posts, width, height):
        supported = fascia_bands(rails, posts, pixels)
        if mode == 'faldones':
            return supported
        regular = original_stacks(rails, quality, posts, width, height)
        return [*supported, *(band for band in regular
                             if not any(diag.polygon_iou(band.outline(), new.outline()) >= .50
                                        for new in supported))]

    if mode != 'actual':
        with patch.object(shelf_structure, '_repeated_bands', substitute):
            return shelf_structure.find_shelf_structure(image)
    return shelf_structure.find_shelf_structure(image)


def compare(references, bands):
    pairs = sorted(((diag.polygon_iou(reference['roi'], band.outline()), index, band_index)
                    for index, reference in enumerate(references) for band_index, band in enumerate(bands)),
                   reverse=True)
    matched, used = {}, set()
    for iou, index, band_index in pairs:
        if iou < .30:
            break
        if index in matched or band_index in used:
            continue
        matched[index] = (iou, band_index)
        used.add(band_index)
    return [{'level': reference['shelf_id'], 'true_occupancy': reference['occupancy_percent'],
             'iou': round(matched[index][0], 4) if index in matched else None,
             'matched_index': matched[index][1] if index in matched else None}
            for index, reference in enumerate(references)], [i for i in range(len(bands)) if i not in used]


def inputs():
    records = []
    for cohort in diag.COMPARISON.COHORTS:
        for reference in diag.COMPARISON.read_references(cohort):
            photo = diag.BASE / cohort / 'images' / reference['image']
            records.append((cohort, photo, reference))
    return records


def compare_geometry(records):
    omissions = {(Path(row['image']).resolve(), row['level']) for row in
                 json.loads((diag.OUTPUT / 'informe.json').read_text(encoding='utf8'))['levels']}
    experiments = {}
    for mode in ('actual', 'faldones', 'combinado'):
        cases = []
        counters = Counter()
        for cohort, photo, reference in records:
            with Image.open(photo) as source:
                image = ImageOps.exif_transpose(source).convert('RGB')
            started = time.perf_counter()
            shelves = extract(image, mode)
            seconds = time.perf_counter() - started
            levels, unmatched = compare([r for r in reference['shelves'] if 'excluded' not in r], shelves)
            cases.append({'image': photo.as_posix(), 'cohort': cohort, 'scene_id': reference['scene_id'],
                          'review_status': reference['review_status'], 'seconds_geometry': seconds,
                          'outline': [band.outline() for band in shelves], 'levels': levels, 'unmatched': unmatched})
            counters.update({'proposals': len(shelves), 'unmatched': len(unmatched)})
            for level in levels:
                level['previously_omitted_by_api'] = (photo.resolve(), level['level']) in omissions
                if level['iou'] is not None:
                    counters['matched'] += 1
                    counters['matched_when_low'] += level['true_occupancy'] < 30
                    counters['matched_of_31'] += level['previously_omitted_by_api']
        experiments[mode] = {'totals': dict(counters), 'cases': cases,
                             'geometry_p95_seconds': float(np.percentile([c['seconds_geometry'] for c in cases], 95))}
        print(mode, counters, flush=True)
    target = diag.BASE / 'comparacion-faldones-v1.json'
    target.write_text(json.dumps(experiments, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def compare_api(records):
    import torch
    from fastapi.testclient import TestClient

    from backend.gap_model import GapSegmenter

    masks = importlib.import_module('artifacts.diagnostics.validacion-umbral.probar_mascaras_por_nivel')
    api = diag.API
    original_bands = api.find_rail_bands
    torch.set_num_threads(6)
    all_results = {}

    all_results['actual'] = masks.run_variant(records)
    print('actual', all_results['actual']['summary'], flush=True)
    with patch.object(masks, 'find_shelf_structure', lambda image: extract(image, 'faldones')):
        path = masks.segmenters['adaptado']
        all_results['faldones_y_mascaras'] = masks.run_variant(records, GapSegmenter(path), 'crop', .50)
        all_results['faldones_y_mascaras']['segmenter_sha256'] = diag.COMPARISON.sha256(path)
    print('faldones_y_mascaras', all_results['faldones_y_mascaras']['summary'], flush=True)

    def with_fascias(image):
        return [*original_bands(image), *extract(image, 'faldones')]

    suites = []
    with patch.object(api, 'find_rail_bands', with_fascias), TestClient(api.app) as client:
        masks.request(client, records[0][1])
        for cohort in diag.COMPARISON.COHORTS:
            refs = [reference for name, _, reference in records if name == cohort]
            result = diag.COMPARISON.run_cohort(client, diag.BASE / cohort, refs)
            for case in result['cases']:
                case['cohort'] = cohort
            suites.extend(result['cases'])
    summary = diag.COMPARISON.summarize_labeled(suites)
    summary['warm_p95_seconds'] = float(np.percentile([case['seconds'] for case in suites], 95))
    all_results['faldones_y_cajas'] = {'summary': summary, 'cases': suites}
    print('faldones_y_cajas', summary, flush=True)
    output = diag.BASE / 'comparacion-faldones-api-v1.json'
    output.write_text(json.dumps({'status': 'exploratorio_borradores', 'variants': all_results},
                                 ensure_ascii=False, indent=2) + '\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', action='store_true', help='Compara también el impacto en la API experimental')
    args = parser.parse_args()
    records = inputs()
    compare_geometry(records)
    if args.api:
        compare_api(records)
