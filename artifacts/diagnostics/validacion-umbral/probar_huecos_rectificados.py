"""Ensayo de huecos rectificados, con contornos automáticos y modelos existentes."""

import argparse
import importlib
import json
import time
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image, ImageOps

from backend.coverage import Box
from backend.model import Detector
from backend.shelf_rails import Rail, RailBand, low_stock_bounds
from backend.shelf_structure import find_shelf_structure


diagnostics = importlib.import_module('artifacts.diagnostics.validacion-umbral.diagnosticar_omisiones')
BASE = diagnostics.BASE
API = diagnostics.API


def rectify(image, band):
    top_left, top_right, bottom_right, bottom_left = np.array(band.outline(), dtype=np.float32)
    width = min(720, round(top_right[0] - top_left[0]))
    height = min(360, round((bottom_left[1] - top_left[1] + bottom_right[1] - top_right[1]) / 2))
    if width < 64 or height < 23:
        return None
    margin = round(height * .42)
    target = np.array([[0, margin], [width - 1, margin], [width - 1, margin + height - 1],
                       [0, margin + height - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(np.array([top_left, top_right, bottom_right, bottom_left]), target)
    pixels = cv2.warpPerspective(image, matrix, (width, height + 2 * margin), borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(pixels), matrix, width, height, margin


def projected_boxes(boxes, matrix):
    result = []
    for box in boxes:
        corners = np.array([[[box.x1, box.y1], [box.x2, box.y1], [box.x2, box.y2], [box.x1, box.y2]]], dtype=np.float32)
        points = cv2.perspectiveTransform(corners, matrix)[0]
        xs, ys = points.T
        result.append(Box(float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys)), box.confidence))
    return result


def run(detector, target):
    cohorts = {}
    for cohort in diagnostics.COMPARISON.COHORTS:
        cases = []
        for ref in diagnostics.COMPARISON.read_references(cohort):
            started = time.perf_counter()
            source = BASE / cohort / 'images' / ref['image']
            with Image.open(source) as photo:
                image = ImageOps.exif_transpose(photo).convert('RGB')
            pixels = np.asarray(image)
            boxes = API.companion_detector.predict(image)
            bands = find_shelf_structure(image)
            reference_levels = [level for level in ref['shelves'] if 'excluded' not in level]
            observations = []
            for band in bands:
                frame = rectify(pixels, band)
                if frame is None:
                    continue
                crop, matrix, width, height, margin = frame
                gap_boxes = detector.predict(crop)
                products = [box for box in boxes if band.contains((box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2)]
                canonical = RailBand(Rail(0, width - 1, margin, 0), Rail(0, width - 1, margin + height - 1, 0), width / 2)
                bounds = low_stock_bounds([canonical], projected_boxes(products, matrix), gap_boxes, 30)
                if not bounds:
                    continue
                outline = band.outline()
                pairs = [(diagnostics.polygon_iou(outline, level['roi']), level) for level in reference_levels]
                score, closest = max(pairs, default=(0, None), key=lambda pair: pair[0])
                observations.append(dict(outline=outline, bound=bounds[0]['occupancy_upper_bound_percent'],
                                         roi_iou=round(score, 3), level=closest['shelf_id'] if score >= .30 else None,
                                         reference=closest['occupancy_percent'] if score >= .30 else None))
            cases.append(dict(image=ref['image'], candidates=observations,
                              seconds=round(time.perf_counter()-started, 3)))
        cohorts[cohort] = cases
        print(cohort, [(case['image'], [(p['level'], p['reference']) for p in case['candidates']])
                       for case in cases if case['candidates']], flush=True)
    target.write_text(json.dumps(cohorts, indent=2, ensure_ascii=False), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', type=Path)
    parser.add_argument('--output', type=Path, default=BASE / 'rectificacion-exploratoria.json')
    args = parser.parse_args()
    torch.set_num_threads(6)
    detector = Detector(args.weights, class_name='void', imgsz=512) if args.weights else API.void_candidate_detector
    run(detector, args.output)
