"""Evalúa por nivel la ocupación y los candidatos de bajo stock de la API."""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import time
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import mean

import numpy as np

from .validate_stock_annotations import STOCK_THRESHOLD_PERCENT, _mask, validate_dataset, verify_test_reservation

THRESHOLD = STOCK_THRESHOLD_PERCENT
MIN_IOU = 0.30


def _iou(roi, region):
    xs, ys = zip(*roi)
    left, right, top, bottom = min(xs), max(xs) + 1, min(ys), max(ys) + 1
    overlap_width = max(0, min(right, region["right"]) - max(left, region["left"]))
    overlap_height = max(0, min(bottom, region["bottom"]) - max(top, region["top"]))
    intersection = overlap_width * overlap_height
    reference_area = (right - left) * (bottom - top)
    prediction_area = (region["right"] - region["left"]) * (region["bottom"] - region["top"])
    return intersection / (reference_area + prediction_area - intersection)


def _prediction_polygon(prediction):
    outline = prediction.get("outline")
    if outline and len(outline) >= 3:
        return outline
    region = prediction["region"]
    left, top = region["left"], region["top"]
    right, bottom = region["right"] - 1, region["bottom"] - 1
    return [(left, top), (right, top), (right, bottom), (left, bottom)]


def _outline_overlaps(references, predictions):
    if not references or not predictions:
        return []
    polygons = [ref["roi"] for ref in references] + [_prediction_polygon(pred) for pred in predictions]
    xs, ys = zip(*(point for polygon in polygons for point in polygon))
    left, top = min(xs), min(ys)
    width, height = max(xs) - left + 1, max(ys) - top + 1
    scale = min(1, 1024 / max(width, height))
    size = ceil(width * scale), ceil(height * scale)
    masks = []
    for polygon in polygons:
        points = [((x - left) * scale, (y - top) * scale) for x, y in polygon]
        raster = np.asarray(_mask(size, [points]), dtype=bool)
        masks.append((raster, int(raster.sum())))
    split = len(references)
    overlaps = []
    for i, (reference, reference_area) in enumerate(masks[:split]):
        for j, (prediction, prediction_area) in enumerate(masks[split:]):
            intersection = int(np.count_nonzero(reference & prediction))
            union = reference_area + prediction_area - intersection
            overlaps.append((intersection / union if union else 0, i, j))
    return overlaps


def compare_shelves(references, predictions, *, geometry="rectangles"):
    clear = [shelf for shelf in references if "excluded" not in shelf]
    if geometry == "outlines":
        overlaps = _outline_overlaps(clear, predictions)
    else:
        overlaps = [(_iou(reference["roi"], prediction["region"]), i, j)
                    for i, reference in enumerate(clear) for j, prediction in enumerate(predictions)]
    pairs = sorted(overlaps, key=lambda pair: (-pair[0], pair[1], pair[2]))
    matches, used = {}, set()
    for overlap, i, j in pairs:
        if overlap < MIN_IOU:
            break
        if i not in matches and j not in used:
            matches[i] = (predictions[j], overlap)
            used.add(j)

    levels = []
    for i, reference in enumerate(clear):
        expected = reference["occupancy_percent"]
        prediction, overlap = matches.get(i, ({}, None))
        measured = prediction.get("occupancy_percent")
        actual = prediction.get("low_stock_candidate")
        is_low = reference["low_stock_alert"]
        if actual is None:
            outcome = "omitted_positive" if is_low else "omitted_negative"
        else:
            outcome = {(True, True): "tp", (False, True): "fp",
                       (True, False): "fn", (False, False): "tn"}[is_low, actual]
        level = {
            "shelf_id": reference["shelf_id"], "reference_percent": expected,
            "predicted_shelf_id": prediction.get("id"), "predicted_percent": measured,
            "predicted_upper_bound_percent": prediction.get("occupancy_upper_bound_percent"),
            "match_iou": overlap, "outcome": outcome,
            "absolute_error_pp": abs(expected - measured) if measured is not None else None,
        }
        if reference.get("reference_source") == "measured_frontage":
            level.update(reference_source="measured_frontage",
                         image_reference_percent=reference["image_occupancy_percent"])
        levels.append(level)
    unmatched = [prediction for j, prediction in enumerate(predictions) if j not in used]
    return levels, unmatched


def summarize_labeled(cases):
    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None

    levels = [level for case in cases for level in case["reference_levels"]]
    counts = Counter(level["outcome"] for level in levels)
    errors = [level["absolute_error_pp"] for level in levels if level["absolute_error_pp"] is not None]
    full = [level for level in levels if level["reference_percent"] == 100]
    tp, fp, fn, tn = (counts[key] for key in ("tp", "fp", "fn", "tn"))
    matched = sum(level["predicted_shelf_id"] is not None for level in levels)
    return {
        "clear_levels": len(levels), "matched_levels": matched,
        "pairing_coverage": ratio(matched, len(levels)),
        "decision_coverage": ratio(tp + fp + fn + tn, len(levels)),
        "matched_point_estimates": len(errors),
        "excluded_levels": sum(len(case["excluded_levels"]) for case in cases),
        "outcomes": {key: counts[key] for key in (
            "tp", "fp", "fn", "tn", "omitted_positive", "omitted_negative")},
        "mae_matched_pp": mean(errors) if errors else None,
        "precision_paired_candidates": ratio(tp, tp + fp),
        "recall_all_reference_positives": ratio(tp, tp + fn + counts["omitted_positive"]),
        "false_candidate_rate_matched_full": ratio(
            sum(level["outcome"] == "fp" for level in full),
            sum(level["outcome"] in {"fp", "tn"} for level in full)),
        "unmatched_candidates": sum(prediction["low_stock_candidate"] is True for case in cases
                                    for prediction in case["unmatched_predictions"]),
    }


def _pilot_images(root):
    unique = {}
    for path in sorted((root / "images").glob("supermarket_*.jpg")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        unique.setdefault(digest, path)
    return list(unique.values())


def run(args):
    reservation = getattr(args, "reservation", None)
    reservation_hash = None
    if args.pilot:
        if reservation:
            raise ValueError("una reserva de test requiere etiquetas, no se aplica a --pilot")
        images = [(path, None) for path in _pilot_images(args.root)]
    else:
        records = validate_dataset(args.root, require_reviewed=False, fingerprint=bool(reservation))
        images = [(args.root / "images" / record["image"], record) for record in records
                  if record["split"] == "test"]
        for path, record in images:
            if record["review_status"] != "reviewed":
                raise ValueError(f"{path.name} necesita revisión humana antes de la evaluación")
        if reservation:
            reservation_hash = verify_test_reservation(reservation, records)
    if not images:
        raise ValueError("No se encontraron imágenes para la evaluación")
    if not args.pilot and not any("excluded" not in level for _, record in images
                                  for level in record["shelves"]):
        raise ValueError("No hay niveles evaluables en test")

    from fastapi.testclient import TestClient
    from .app import app, companion_detector, detector

    selected = companion_detector if args.model == "companero" else detector
    if not selected.ready:
        raise ValueError(f"Faltan pesos para {args.model}")
    cases = []
    with TestClient(app) as client:
        for path, reference in images:
            mime = mimetypes.guess_type(path.name)[0]
            start = time.perf_counter()
            with path.open("rb") as stream:
                response = client.post("/api/analyze", files={"image": (path.name, stream, mime)},
                                       data={"model_id": args.model, "threshold": THRESHOLD})
            case = {"image": path.name, "http_status": response.status_code,
                    "seconds": round(time.perf_counter() - start, 3), "shelves": []}
            if response.is_success:
                result = response.json()
                case.update({key: result[key] for key in (
                    "occupancy_percent", "shelves", "low_stock_candidate", "low_stock_alert", "method")})
            else:
                case["error"] = response.json()["detail"]
            if reference is not None:
                levels, unmatched = compare_shelves(reference["shelves"], case["shelves"], geometry=args.geometry)
                case.update(scene_id=reference["scene_id"], reference_levels=levels,
                            unmatched_predictions=unmatched, excluded_levels=[
                                level for level in reference["shelves"] if "excluded" in level])
            cases.append(case)
            print(f"{len(cases)}/{len(images)} {path.name}: {case['seconds']} s", flush=True)

    successful = [case for case in cases if case["http_status"] == 200]
    warm = [case["seconds"] for case in cases[1:] if case["http_status"] == 200]
    summary = {
        "images": len(cases), "successful": len(successful),
        "images_with_estimate": sum(case["occupancy_percent"] is not None for case in successful),
        "levels_predicted": sum(len(case["shelves"]) for case in successful),
        "levels_with_upper_bound": sum(shelf.get("occupancy_upper_bound_percent") is not None
                                       for case in successful for shelf in case["shelves"]),
        "levels_without_decision": sum(shelf["low_stock_candidate"] is None
                                       for case in successful for shelf in case["shelves"]),
        "images_with_candidate": sum(case["low_stock_candidate"] for case in successful),
        "images_with_operational_alert": sum(case["low_stock_alert"] is True for case in successful),
        "first_request_seconds": cases[0]["seconds"],
        "warm_successful_requests": len(warm),
        "warm_p50_seconds": round(float(np.percentile(warm, 50)), 3) if warm else None,
        "warm_p95_seconds": round(float(np.percentile(warm, 95)), 3) if warm else None,
    }
    if not args.pilot:
        summary.update(independent_scenes=len({case["scene_id"] for case in cases}),
                       **summarize_labeled(cases))
    report = {"mode": "unlabeled_pilot" if args.pilot else "reviewed_test",
              "model_id": args.model, "threshold_percent": THRESHOLD, "min_pair_iou": MIN_IOU,
              "matching_geometry": args.geometry, "summary": summary, "cases": cases}
    if reservation:
        current = validate_dataset(args.root, require_reviewed=False, fingerprint=True)
        if verify_test_reservation(reservation, current) != reservation_hash:
            raise ValueError("la reserva de test cambió durante la evaluación")
        report["reservation_sha256"] = reservation_hash
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Directorio con images/ y annotations/")
    parser.add_argument("--model", choices=("companero", "principal"), default="companero")
    parser.add_argument("--geometry", choices=("rectangles", "outlines"), default="rectangles",
                        help="Usa contornos reales para la comparación en escenas oblicuas")
    parser.add_argument("--pilot", action="store_true", help="Prueba del piloto sin verdad de referencia")
    parser.add_argument("--reservation", type=Path, help="verifica una reserva de test antes y después del análisis")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = run(args)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"ERROR: {exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
