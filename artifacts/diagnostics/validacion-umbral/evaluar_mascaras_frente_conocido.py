"""Separa la calidad de las máscaras de la detección automática de los frentes."""

import argparse
import hashlib
import importlib
import json
import random
from collections import Counter
from math import ceil, floor
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import torch
from PIL import Image, ImageOps

from backend.gap_model import SIZE, GapSegmenter
from backend.train_gaps import ROOT, pairs
from backend.validate_stock_annotations import measure_shelf


BASE = Path(__file__).resolve().parent
fronts = importlib.import_module("artifacts.diagnostics.validacion-umbral.probar_mascaras_por_nivel")
METHODS = ("foto_completa", "ventanas_solapadas", "recorte_rectificado")
PRODUCT_THRESHOLDS = (.25, .50)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pixel_counts(prediction, reference):
    intersection = (prediction & reference).sum()
    return [int(intersection), int(prediction.sum() - intersection), int(reference.sum() - intersection)]


def scores(counts):
    tp, fp, fn = counts
    return {
        "iou": round(tp / (tp + fp + fn), 4) if tp + fp + fn else None,
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall": round(tp / (tp + fn), 4) if tp + fn else None,
    }


def aggregate(rows, variant):
    counts = np.asarray([row["predictions"][variant]["pixel_counts"] for row in rows]).sum(axis=0)
    return {"entries": len(rows), **scores(counts)}


def windows(model, image):
    width, height = image.size
    tile_width, tile_height = (max(1, round(side * .67)) for side in image.size)
    blended = np.zeros((height, width), dtype=np.float32)
    total_weight = np.zeros_like(blended)
    # Desvanece los bordes interiores. Los bordes originales conservan todo su peso.
    for left in (0, width - tile_width):
        for top in (0, height - tile_height):
            right, bottom = left + tile_width, top + tile_height
            x_weight = np.ones(tile_width, dtype=np.float32)
            y_weight = np.ones(tile_height, dtype=np.float32)
            for weights, start, end, limit in ((x_weight, left, right, width), (y_weight, top, bottom, height)):
                edge = max(1, round(len(weights) * .18))
                ramp = np.linspace(.10, 1, edge, dtype=np.float32)
                if start > 0:
                    weights[:edge] = ramp
                if end < limit:
                    weights[-edge:] = ramp[::-1]
            weight = y_weight[:, None] * x_weight
            probability = model.predict(image.crop((left, top, right, bottom)))
            blended[top:bottom, left:right] += probability * weight
            total_weight[top:bottom, left:right] += weight
    return blended / total_weight


def timed(inference, *args):
    start = perf_counter()
    result = inference(*args)
    return result, round(1000 * (perf_counter() - start), 2)


def public_evaluation(models):
    rows = []
    for path, mask_path, source in pairs("Test"):
        with Image.open(path) as source_image, Image.open(mask_path) as mask:
            image = source_image.convert("RGB").resize((SIZE, SIZE), Image.Resampling.BILINEAR)
            reference = np.asarray(mask.resize(image.size, Image.Resampling.NEAREST)) > 127
        components, labels, stats, _ = cv2.connectedComponentsWithStats(reference.astype(np.uint8))
        large_components = [labels == i for i in range(1, components) if stats[i, cv2.CC_STAT_AREA] >= SIZE ** 2 * .01]
        row = {"source": source, "image": path.as_posix(), "image_sha256": digest(path),
               "mask_sha256": digest(mask_path), "predictions": {}}
        for name, model in models.items():
            for method in METHODS[:2]:
                inference = model.predict if method == "foto_completa" else lambda photo: windows(model, photo)
                probability, elapsed = timed(inference, image)
                prediction = probability >= .50
                counts = pixel_counts(prediction, reference)
                row["predictions"][f"{name}/{method}"] = {
                    "pixel_counts": counts, **scores(counts), "inference_ms": elapsed,
                    "large_component_recall": [round(float(prediction[component].mean()), 4) for component in large_components],
                }
        rows.append(row)
    if len(rows) != 59:
        raise ValueError(f"Se esperaban 59 pares del Test público y se encontraron {len(rows)}")
    groups = {"total": rows, **{source: [row for row in rows if row["source"] == source]
                               for source in sorted({row["source"] for row in rows})}}
    summary = {}
    for source, group in groups.items():
        summary[source] = {}
        for variant in group[0]["predictions"]:
            entries = [row["predictions"][variant] for row in group]
            component_recall = [value for row in entries for value in row["large_component_recall"]]
            summary[source][variant] = {**aggregate(group, variant),
                                        "components_covering_half": sum(value >= .50 for value in component_recall),
                                        "large_components": len(component_recall),
                                        "inference_median_ms": round(float(np.median([row["inference_ms"] for row in entries])), 2)}
    return {"summary": summary, "images": rows}


def rectify_reference(pixels, roi):
    corners = np.asarray(roi, dtype=np.float32)
    tl, tr, br, bl = corners
    if not cv2.isContourConvex(corners) or tl[0] >= tr[0] or bl[0] >= br[0] or tl[1] >= bl[1] or tr[1] >= br[1]:
        raise ValueError("Se esperaba un frente convexo ordenado desde la esquina superior izquierda")
    width = min(720, max(2, round((np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2)))
    height = min(360, max(2, round((np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2)))
    margin = round(.42 * height)
    target = np.array([[0, margin], [width - 1, margin],
                       [width - 1, margin + height - 1], [0, margin + height - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(corners, target)
    if not np.isfinite(matrix).all() or abs(np.linalg.det(matrix)) < 1e-8:
        raise ValueError("No se pudo rectificar el cuadrilátero")
    widened = cv2.warpPerspective(pixels, matrix, (width, height + 2 * margin), borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(widened), matrix, width, height, margin


def column_mask(intervals, width):
    columns = np.zeros(width, dtype=bool)
    for left, right in intervals:
        columns[left:right] = True
    return columns


def subtract_products(boxes, roi, matrix, predicted_columns, reference_columns):
    points = np.asarray(roi, dtype=np.float32)
    inside = [box for box in boxes if cv2.pointPolygonTest(
        points, ((box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2), False
    ) >= 0]
    projected = fronts.rectified.projected_boxes(inside, matrix)
    width = len(predicted_columns)
    results = {}
    for threshold in PRODUCT_THRESHOLDS:
        products = [(max(0, floor(box.x1)), min(width, ceil(box.x2)))
                    for box in projected if box.confidence >= threshold]
        covered = column_mask([(left, right) for left, right in products if left < right], width)
        remaining = predicted_columns & ~covered
        results[str(threshold)] = {
            "upper_percent": fronts.upper_bound(int(remaining.sum()), width),
            "upper_percent_supported_by_reference": fronts.upper_bound(int((remaining & reference_columns).sum()), width),
            "products_inside": len(products),
        }
    return results


def oracle_evaluation(models):
    manifest = json.loads((BASE / "registro-fotos-y-etiquetas-exploratorias-v1.json").read_text(encoding="utf8"))
    combined = json.loads((BASE / "comparacion-limites-combinados-v1.json").read_text(encoding="utf8"))
    previous = {(case["image"], level["shelf_id"]): level["outcome"]
                for case in combined["variants"]["limites_y_acuerdo"]["cases"] for level in case["reference_levels"]}
    diagnosis = json.loads((BASE / "diagnostico-31-omisiones/informe.json").read_text(encoding="utf8"))
    previous_geometry = {(Path(row["image"]).name, row["level"]): row.get("independent_structure_match") is not None
                         for row in diagnosis["levels"]}
    detector = fronts.api.companion_detector
    rows = []
    for entry in manifest["images"]:
        path, annotation = Path(entry["image"]), Path(entry["annotation"])
        if digest(path) != entry["image_sha256"] or digest(annotation) != entry["annotation_sha256"]:
            raise ValueError(f"Cambió la foto o su referencia: {path}")
        raw = json.loads(annotation.read_text(encoding="utf8"))
        with Image.open(path) as photo:
            image = ImageOps.exif_transpose(photo).convert("RGB")
        # Se proyectan las probabilidades predichas antes de conocer los contornos.
        scaled_size = tuple(max(1, round(side * min(1, 960 / max(image.size)))) for side in image.size)
        scaled = image.resize(scaled_size, Image.Resampling.BILINEAR)
        outputs = {name: (model.predict(scaled), windows(model, scaled)) for name, model in models.items()}
        inverse_input_scale = np.diag(np.array([image.width / scaled.width, image.height / scaled.height, 1]))
        products = None
        for shelf in raw["shelves"]:
            if shelf["visibility"] != "clear":
                continue
            measured = measure_shelf(shelf, *image.size)
            crop, matrix, width, height, margin = rectify_reference(np.asarray(image), shelf["roi"])
            reference = fronts.polygon(shelf["gaps"], width, height, margin, matrix).astype(bool)
            true_runs, true_bound = fronts.frontage(reference, [], 1)
            true_columns = column_mask(true_runs, width)
            row = {"image": entry["image"], "cohort": entry["cohort"], "scene_id": entry["scene_id"],
                   "review_status": entry["review_status"], "level": shelf["id"],
                   "reference_percent": measured["occupancy_percent"], "reference_low_stock": measured["low_stock_alert"],
                   "candidate_outcome": previous[(entry["image"], shelf["id"])], "width_px": width,
                   "previous_independent_front_matched": previous_geometry.get((path.name, shelf["id"])),
                   "mask_reference_intervals_px": true_runs, "mask_reference_upper_percent": true_bound,
                   "predictions": {}}
            for name, model in models.items():
                full, tiled = outputs[name]
                candidates = {
                    "foto_completa": cv2.warpPerspective(full, matrix @ inverse_input_scale, crop.size),
                    "ventanas_solapadas": cv2.warpPerspective(tiled, matrix @ inverse_input_scale, crop.size),
                    "recorte_rectificado": model.predict(crop),
                }
                for method, probability in candidates.items():
                    core = probability[margin:margin + height]
                    counts = pixel_counts(core >= .50, reference)
                    runs, upper = fronts.frontage(core, [], .60)
                    predicted_columns = column_mask(runs, width)
                    supported_bound = fronts.upper_bound(int((predicted_columns & true_columns).sum()), width)
                    row["predictions"][f"{name}/{method}"] = {
                        "pixel_counts": counts, **scores(counts), "empty_intervals_px": runs,
                        "upper_percent": upper, "upper_percent_supported_by_reference": supported_bound,
                    }
                    if name == "original" and method == "recorte_rectificado" and upper < 30:
                        if products is None:
                            products = detector.predict(image)
                        row["original_rectified_product_veto"] = subtract_products(
                            products, shelf["roi"], matrix, predicted_columns, true_columns
                        )
            rows.append(row)
    positives = [row for row in rows if row["reference_low_stock"]]
    negatives = [row for row in rows if not row["reference_low_stock"]]
    missed = [row for row in positives if row["candidate_outcome"] != "tp"]
    groups = {"total": rows, "referencia_bajo_30": positives, "referencia_desde_30": negatives,
              "faltantes_omitidos_por_candidato_combinado": missed}
    summary = {}
    for name, group in groups.items():
        summary[name] = {}
        for variant in group[0]["predictions"]:
            entries = [row["predictions"][variant] for row in group]
            summary[name][variant] = {**aggregate(group, variant),
                                       "bound_below_30": sum(row["upper_percent"] < 30 for row in entries),
                                       "bound_below_30_on_reference_columns": sum(row["upper_percent_supported_by_reference"] < 30 for row in entries)}
    supported_misses = [row for row in missed
                        if row["predictions"]["original/recorte_rectificado"]["upper_percent_supported_by_reference"] < 30]
    veto = {}
    for threshold in map(str, PRODUCT_THRESHOLDS):
        veto[threshold] = {
            "supported_below_30": sum(row["original_rectified_product_veto"][threshold]["upper_percent_supported_by_reference"] < 30
                                      for row in positives if "original_rectified_product_veto" in row),
            "false_candidates": sum(row["original_rectified_product_veto"][threshold]["upper_percent"] < 30
                                    for row in negatives if "original_rectified_product_veto" in row),
        }
    return {"summary": summary, "reference_counts": {name: len(group) for name, group in groups.items()},
            "reference_frontage_can_pass": {name: sum(row["mask_reference_upper_percent"] < 30 for row in group)
                                           for name, group in groups.items()},
            "original_rectified_supported_misses_by_previous_geometry": {
                "matched": sum(row["previous_independent_front_matched"] is True for row in supported_misses),
                "unmatched": sum(row["previous_independent_front_matched"] is False for row in supported_misses),
                "unavailable": sum(row["previous_independent_front_matched"] is None for row in supported_misses),
            },
            "original_rectified_product_veto": {"sha256": digest(detector.weights), "results": veto},
            "previous_outcomes": Counter(row["candidate_outcome"] for row in rows), "levels": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--salida", type=Path, default=BASE / "diagnostico-mascaras-frente-conocido-v1.json")
    args = parser.parse_args()
    torch.set_num_threads(4)
    models = {name: GapSegmenter(weights) for name, weights in fronts.segmenters.items()}
    for model in models.values():
        model.predict(Image.new("RGB", (SIZE, SIZE)))
    public = public_evaluation(models)
    oracle = oracle_evaluation(models)
    public_trainval = pairs("Train")
    random.Random(42).shuffle(public_trainval)
    val_size = round(len(public_trainval) * .2)
    public_hashes = {digest(path): {"file": path.relative_to(ROOT).as_posix(),
                                   "partition": "validation" if index < val_size else "training"}
                     for index, (path, _, _) in enumerate(public_trainval)}
    public_hashes.update({row["image_sha256"]: {"file": Path(row["image"]).relative_to(ROOT).as_posix(), "partition": "test"}
                          for row in public["images"]})
    manifest = json.loads((BASE / "registro-fotos-y-etiquetas-exploratorias-v1.json").read_text(encoding="utf8"))
    overlap = [{"image": entry["image"], **public_hashes[entry["image_sha256"]]}
               for entry in manifest["images"] if entry["image_sha256"] in public_hashes]
    report = {
        "scope": "Diagnóstico de máscaras. Referencias de góndola en borrador y contornos conocidos solo en este ensayo.",
        "settings": {"pixel_threshold": .50, "width_threshold": .60, "tile_side_fraction": .67,
                     "products_removed_in_main_comparison": False, "physical_validation": False},
        "weights": {name: {"path": model.weights.as_posix(), "sha256": digest(model.weights)} for name, model in models.items()},
        "exact_public_partition_overlap": overlap, "public_test": public, "annotated_fronts": oracle,
    }
    args.salida.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps({"public_test": public["summary"], "annotated_fronts": oracle["summary"],
                      "reference_frontage_can_pass": oracle["reference_frontage_can_pass"],
                      "product_veto": oracle["original_rectified_product_veto"], "overlap": overlap},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
