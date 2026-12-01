"""Ensaya máscaras sobre frentes automáticos, sin enviar avisos operativos."""

import argparse
import importlib
import json
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import numpy as np
import torch
from PIL import Image, ImageDraw

from backend.coverage import Box
from backend.gap_model import GapSegmenter
from backend.shelf_perspective import perspective_bands
from backend.shelf_rails import Rail, RailBand
from backend.tiled_detection import overlap as box_overlap
from backend.validate_stock_annotations import validate_dataset, verify_test_reservation


modules = importlib.import_module("artifacts.diagnostics.validacion-umbral.probar_limites_de_modulo")
floor_geometry = importlib.import_module("artifacts.diagnostics.validacion-umbral.continuidad_piso")
local_fronts = importlib.import_module("artifacts.diagnostics.validacion-umbral.frentes_por_ventanas")
agreement = modules.agreement
masks = modules.masks
diag = modules.diag
KNOWN = diag.BASE / "comparacion-limites-combinados-v1.json"
MASK_CONFIDENCE = .60


def stable_rectification(outline):
    top_left, top_right, bottom_right, bottom_left = outline
    vertical_spans = (bottom_left[1] - top_left[1], bottom_right[1] - top_right[1])
    return min(vertical_spans) >= .50 * max(vertical_spans)


def corroborated_crop_products(crop, primary, secondary):
    if secondary is None:
        return primary
    strong = [box for box in primary if box.confidence >= .50]
    weaker = [box for box in primary if box.confidence < .50]
    if not weaker:
        return strong
    witnesses = secondary(crop)
    return [*strong, *(box for box in weaker if any(box_overlap(box, witness) >= .30 for witness in witnesses))]


def segment_bounds(source, bands, products, current, segmenter, threshold, observations, *,
                   crop_detector=None, exclude_floor=False, corroborator=None, crop_verifier=None, local_bands=(),
                   confirm_lower_lip=False, anchored_modules=(), geometry_first=False):
    accepted = []
    seen = list(current)
    pixels = np.asarray(source)
    scene = None
    for band in bands:
        outline = band.outline()
        if band.edge_fallback or any(masks.same_band(row, {"outline": outline}) for row in seen):
            continue
        blocking_module = local_fronts.contained_fragment(band, anchored_modules, modules.vertical_overlap)
        if blocking_module is not None:
            observations.append({"outline": outline, "rejected_before_inference": "partial_module",
                                 "complete_module_outline": blocking_module.outline()})
            continue
        sides = agreement.neighbor_sides(band, bands)
        if geometry_first and len(sides) < (1 if corroborator is not None else 2):
            observations.append({"outline": outline, "rejected_before_inference": "missing_neighbor_rail"})
            continue
        frame = masks.rectified.rectify(pixels, band)
        if frame is None:
            continue
        crop, matrix, width, height, margin = frame
        lip_support = None
        floor_crossings = []
        if geometry_first:
            if exclude_floor:
                if scene is None:
                    scene = floor_geometry.scene_lines(source)
                floor_crossings = floor_geometry.crossings(scene, outline)
                if floor_crossings:
                    observations.append({"outline": outline, "rejected_before_inference": "floor",
                                         "floor_crossings_px": floor_crossings})
                    continue
            if confirm_lower_lip:
                lip_support = local_fronts.lower_lip_support(crop, height, margin)
                if lip_support < .20:
                    observations.append({"outline": outline, "rejected_before_inference": "missing_lower_lip",
                                         "lower_lip_support": lip_support})
                    continue
        nearby = [box for box in products if band.contains((box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2)]
        projected = masks.rectified.projected_boxes(nearby, matrix)
        probability = segmenter.predict(crop)[margin:margin + height]
        intervals, mask_only = masks.frontage(probability, [], MASK_CONFIDENCE)
        supported_intervals, after_products = masks.frontage(probability, projected, MASK_CONFIDENCE)
        both_sides = len(sides) == 2
        relaxed = corroborator is not None and len(sides) == 1 and after_products < threshold
        if relaxed:
            agreement_mask = corroborator.predict(crop)[margin:margin + height] >= .50
            probability = ((probability >= MASK_CONFIDENCE) & agreement_mask).astype(np.float32)
            supported_intervals, corroborated = masks.frontage(probability, projected, MASK_CONFIDENCE)
        else:
            corroborated = after_products
        structural_support = both_sides or relaxed
        local_products = []
        crop_examined = crop_detector is not None and corroborated < threshold and structural_support and stable_rectification(outline)
        if crop_examined:
            local_products = [box for box in crop_detector(crop) if margin <= (box.y1 + box.y2) / 2 < margin + height]
            if corroborator is not None and (relaxed or band in local_bands):
                local_products = corroborated_crop_products(crop, local_products, crop_verifier)
            supported_intervals, corroborated = masks.frontage(probability, [*projected, *local_products], MASK_CONFIDENCE)
        result = masks.proposal(band, nearby, corroborated)
        result["method"] = "experimental_mask_on_structural_front"
        eligible = corroborated < threshold and structural_support
        if eligible and exclude_floor and not geometry_first:
            if scene is None:
                scene = floor_geometry.scene_lines(source)
            floor_crossings = floor_geometry.crossings(scene, outline)
        if eligible and confirm_lower_lip and not geometry_first:
            lip_support = local_fronts.lower_lip_support(crop, height, margin)
        passed = eligible and not floor_crossings and (lip_support is None or lip_support >= .20)
        observations.append({
            "outline": outline, "width_px": width, "height_px": height,
            "apparent_empty_intervals_px": intervals, "empty_intervals_after_products_px": supported_intervals,
            "bound_mask_only": mask_only, "bound_after_products": after_products,
            "bound_after_crop_veto": corroborated, "crop_examined": crop_examined,
            "product_boxes": len(nearby), "crop_product_boxes": len(local_products), "adjacent_levels_supported": both_sides,
            "neighbor_sides": sorted(sides), "used_edge_mask_agreement": relaxed,
            "floor_crossings_px": floor_crossings,
            "lower_lip_support": lip_support,
            "accepted_before_reconciliation": passed,
        })
        # Count closely overlapping geometries even if the first one fails;
        # the trace measures whether alternate geometry drives a result.
        if passed:
            accepted.append(result)
            seen.append(result)
    return accepted


def controlled():
    def band(y, end):
        return RailBand(Rail(0, 500, y, 0), Rail(0, 500, end, 0), 250)

    source = Image.new("RGB", (600, 320), "#909090")
    target = band(100, 200)
    family = [band(0, 100), target, band(200, 300)]

    class KnownMask:
        def __init__(self, percent):
            self.percent = percent

        def predict(self, crop):
            probability = np.zeros((crop.height, crop.width), dtype=np.float32)
            probability[:, 25:25 + 5 * (100 - self.percent)] = 1
            return probability

    checks = []
    for occupancy in (25, 29, 30, 31, 35):
        evidence = []
        predictions = segment_bounds(source, family, [], [], KnownMask(occupancy), 30, evidence)
        center = next(row for row in evidence if row["outline"] == target.outline())
        assert center["bound_after_products"] == occupancy
        assert len(predictions) == int(occupancy < 30)
        checks.append({"known_percent": occupancy, "proposed": bool(predictions)})
    assert not segment_bounds(source, family[:2], [], [], KnownMask(29), 30, [])
    box = Box(80, 110, 120, 180, .75)
    assert not segment_bounds(source, family, [box], [], KnownMask(29), 30, [])
    crop_box = Box(80, 60, 120, 115, .75)
    assert not segment_bounds(source, family, [], [], KnownMask(29), 30, [],
                              crop_detector=lambda image: [crop_box])
    assert not stable_rectification(((0, 0), (500, 0), (500, 40), (0, 90)))
    ground = source.copy()
    ImageDraw.Draw(ground).line((180, 145, 260, 285), fill="#252525", width=3)
    assert not segment_bounds(ground, family, [], [], KnownMask(29), 30, [], exclude_floor=True)
    shelf_only = source.copy()
    ImageDraw.Draw(shelf_only).line((180, 125, 220, 195), fill="#252525", width=3)
    assert len(segment_bounds(shelf_only, family, [], [], KnownMask(29), 30, [], exclude_floor=True)) == 1
    assert len(segment_bounds(source, family[:2], [], [], KnownMask(29), 30, [],
                              exclude_floor=True, corroborator=KnownMask(29))) == 2
    assert not segment_bounds(source, family[:2], [], [], KnownMask(29), 30, [],
                              exclude_floor=True, corroborator=KnownMask(30))
    weak_box = Box(80, 60, 120, 115, .27)
    assert not corroborated_crop_products(source, [weak_box], lambda _: [])
    assert corroborated_crop_products(source, [weak_box], lambda _: [crop_box]) == [weak_box]
    narrower = RailBand(Rail(0, 200, 100, 0), Rail(0, 200, 200, 0), 250, local_module=True)
    assert local_fronts.contained_fragment(narrower, [target], modules.vertical_overlap) == target
    assert local_fronts.contained_fragment(narrower, [target, narrower], modules.vertical_overlap) is None
    for occupancy in (25, 30, 35):
        accelerated = segment_bounds(source, family, [], [], KnownMask(occupancy), 30, [],
                                     exclude_floor=True, geometry_first=True)
        assert len(accelerated) == int(occupancy < 30)
    return {"threshold": checks, "blocks_bands_without_two_neighbors": True, "subtracts_products": True,
            "crop_veto_blocks_visible_product": True, "crop_veto_skips_strong_perspective": True,
            "floor_veto_requires_crossing_lower_rail": True, "anchored_module_precedes_partial_crop": True,
            "fast_path_preserves_exact_threshold": True}


@contextmanager
def candidate_configuration(*, inspect_crop=False, exclude_floor=False, window_fronts=False, corroborate_edges=False,
                            confirm_lower_lip=False, confirm_module=False, geometry_first=False,
                            shared_lines=False, mask_weights=None):
    candidate = GapSegmenter(mask_weights or masks.segmenters["original"])
    original_confirmations = agreement.confirmations
    cached_photo = None
    evidence = None
    whole = None

    def scene_evidence(photo):
        nonlocal cached_photo, evidence, whole
        if cached_photo is not photo:
            cached_photo = photo
            evidence = local_fronts.SceneShelfEvidence(photo)
            whole = evidence.full_bands()
        return evidence

    def full_structure(photo):
        scene_evidence(photo)
        return whole

    def full_perspective(photo):
        return scene_evidence(photo).full_bands(perspective_bands)

    def with_segment(source, bands, products, gaps, baseline, adapted, threshold, observations, *, interior=False):
        consensus = original_confirmations(source, bands, products, gaps, baseline, adapted, threshold, observations,
                                           interior=interior)
        mask_observations = []
        crop_detector = masks.api.companion_detector.predict if inspect_crop else None
        started = perf_counter()
        shared = scene_evidence(source) if shared_lines else None
        extra = local_fronts.find_window_fronts(source, bands, shared=shared) if window_fronts else []
        after_windows = perf_counter()
        anchored = {band for pairs in modules.supported_dividers(bands, source.size).values()
                    for pair in pairs for band in pair} if confirm_module else ()
        supplemental = segment_bounds(source, [*bands, *extra], products, [*baseline, *consensus], candidate, threshold,
                                      mask_observations, crop_detector=crop_detector, exclude_floor=exclude_floor,
                                      corroborator=adapted if corroborate_edges else None,
                                      crop_verifier=masks.api.detector.predict if corroborate_edges else None,
                                      local_bands=extra, confirm_lower_lip=confirm_lower_lip,
                                      anchored_modules=anchored, geometry_first=geometry_first)
        observations.append({"segmentacion_directa": mask_observations, "frentes_por_ventanas": [band.outline() for band in extra],
                             "window_search_seconds": after_windows - started, "segment_seconds": perf_counter() - after_windows})
        return [*consensus, *supplemental]

    with (patch.object(agreement, "confirmations", with_segment),
          patch.object(masks, "original_bands", modules.geometry),
          patch.object(modules, "find_shelf_structure", full_structure if shared_lines else modules.find_shelf_structure),
          patch.object(agreement, "find_shelf_structure", full_structure if shared_lines else agreement.find_shelf_structure),
          patch.object(agreement, "find_perspective_bands", full_perspective if shared_lines else agreement.find_perspective_bands)):
        yield candidate


def compare(records, **settings):
    with candidate_configuration(**settings) as candidate:
        outcome = agreement.compare(records, models=("adaptado",), interior=True)["adaptado"]
    outcome["original_segmenter_sha256"] = diag.COMPARISON.sha256(candidate.weights)
    if settings.get("inspect_crop"):
        outcome["crop_product_weights_sha256"] = diag.COMPARISON.sha256(masks.api.companion_detector.weights)
    if settings.get("corroborate_edges"):
        outcome["crop_verifier_weights_sha256"] = diag.COMPARISON.sha256(masks.api.detector.weights)
    return outcome


def build_summary_by_gate(outcome, records):
    per_level = []
    all_traces = []
    pruned = Counter()
    for case, (_, _, record) in zip(outcome["cases"], records, strict=True):
        traces = [region for packet in case["union_evidence"] for region in packet.get("segmentacion_directa", [])]
        pruned.update(trace["rejected_before_inference"] for trace in traces if "rejected_before_inference" in trace)
        traces = [trace for trace in traces if "rejected_before_inference" not in trace]
        all_traces.extend(traces)
        for reference in record["shelves"]:
            if "excluded" in reference:
                continue
            comparable = [trace for trace in traces if diag.polygon_iou(reference["roi"], trace["outline"]) >= .30]
            per_level.append({
                "image": case["image"], "shelf_id": reference["shelf_id"],
                "reference_percent": reference["occupancy_percent"], "matched_trial_fronts": len(comparable),
                "mask_below_30": any(trace["bound_mask_only"] < 30 for trace in comparable),
                "after_products_below_30": any(trace["bound_after_products"] < 30 for trace in comparable),
                "after_neighbors_below_30": any(trace["accepted_before_reconciliation"] for trace in comparable),
            })
    return {"traced_fronts": len(all_traces), "rejected_before_inference": dict(pruned),
            "below_30_mask_only": sum(trace["bound_mask_only"] < 30 for trace in all_traces),
            "below_30_after_products": sum(trace["bound_after_products"] < 30 for trace in all_traces),
            "below_30_after_neighbors": sum(trace["bound_after_products"] < 30 and trace["adjacent_levels_supported"]
                                           for trace in all_traces),
            "below_30_after_all_checks": sum(trace["accepted_before_reconciliation"] for trace in all_traces),
            "floor_vetoed": sum(bool(trace["floor_crossings_px"]) for trace in all_traces),
            "per_level": per_level}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--regresion", action="store_true")
    inputs.add_argument("--revisado", type=Path)
    inputs.add_argument("--borradores", type=Path, help="Lote exploratorio separado, con reserva de fotos y anotaciones")
    parser.add_argument("--reserva", type=Path)
    parser.add_argument("--salida", type=Path)
    parser.add_argument("--veto-recorte", action="store_true")
    parser.add_argument("--continuidad-piso", action="store_true")
    parser.add_argument("--frentes-por-ventanas", action="store_true")
    parser.add_argument("--corroborar-bordes", action="store_true")
    parser.add_argument("--confirmar-canto", action="store_true")
    parser.add_argument("--confirmar-modulo", action="store_true")
    parser.add_argument("--geometria-primero", action="store_true")
    parser.add_argument("--lineas-compartidas", action="store_true")
    parser.add_argument("--pesos-mascara", type=Path, help="Usa un checkpoint alternativo sólo en el ensayo")
    args = parser.parse_args()
    if args.pesos_mascara and (not args.pesos_mascara.is_file() or not args.salida):
        parser.error("--pesos-mascara requiere un checkpoint existente y --salida")
    dataset = args.revisado or args.borradores
    if args.reserva and not dataset:
        parser.error("--reserva requiere --revisado o --borradores")
    if args.borradores and not args.reserva:
        parser.error("--borradores requiere --reserva")
    if dataset and not args.salida:
        parser.error("el lote externo requiere --salida")
    torch.set_num_threads(6)
    verification = controlled()
    if args.frentes_por_ventanas or args.confirmar_canto:
        verification.update(local_fronts.controls())
    reference = None
    reservation_fingerprint = None
    draft_manifest = None
    if dataset:
        reviews = validate_dataset(dataset, require_reviewed=bool(args.revisado), fingerprint=bool(args.reserva))
        if args.reserva:
            reservation_fingerprint = verify_test_reservation(args.reserva, reviews)
        status = "test_revisado" if args.revisado else "test_exploratorio_borradores"
        records = [(status, dataset / "images" / entry["image"], entry)
                   for entry in reviews if entry["split"] == "test"]
        if not records or not any("excluded" not in shelf for _, _, entry in records for shelf in entry["shelves"]):
            parser.error("el test revisado debe contener al menos un nivel evaluable")
        baseline = modules.combined_variants(records, labeled=True)
    else:
        filename = "comparacion-limites-combinados-regresion-v1.json" if args.regresion else KNOWN.name
        reference = diag.BASE / filename
        baseline_report = json.loads(reference.read_text(encoding="utf-8"))
        records = agreement.regression_records() if args.regresion else modules.perspective.fascias.inputs()
        hashes = {photo.as_posix(): diag.COMPARISON.sha256(photo) for _, photo, _ in records}
        if hashes != baseline_report["photo_hashes"]:
            parser.error("se modificaron las fotos del comparativo")
        if not args.regresion:
            manifest = diag.BASE / "registro-fotos-y-etiquetas-exploratorias-v1.json"
            entries = json.loads(manifest.read_text(encoding="utf-8"))["images"]
            if hashes != {row["image"]: row["image_sha256"] for row in entries}:
                parser.error("el registro de las fotos de borrador no coincide")
            if any(diag.COMPARISON.sha256(Path(row["annotation"])) != row["annotation_sha256"] for row in entries):
                parser.error("cambió una anotación de borrador")
            draft_manifest = diag.COMPARISON.sha256(manifest)
        baseline = {name: {"summary": variant["summary"]} for name, variant in baseline_report["variants"].items()}
        status = "regresion_sin_etiquetas" if args.regresion else "exploratorio_borradores"
    outcome = compare(records, inspect_crop=args.veto_recorte, exclude_floor=args.continuidad_piso,
                      window_fronts=args.frentes_por_ventanas, corroborate_edges=args.corroborar_bordes,
                      confirm_lower_lip=args.confirmar_canto, confirm_module=args.confirmar_modulo,
                      geometry_first=args.geometria_primero, shared_lines=args.lineas_compartidas,
                      mask_weights=args.pesos_mascara)
    if args.reserva:
        current = validate_dataset(dataset, require_reviewed=bool(args.revisado), fingerprint=True)
        if verify_test_reservation(args.reserva, current) != reservation_fingerprint:
            parser.exit(1, "Cambió la reserva durante el ensayo\n")
    report = {
        "status": status, "matching_geometry": "outlines", "requires_adjacent_levels": True,
        "sources": {"cached_baseline": reference.name if reference else None,
                    "cached_baseline_sha256": diag.COMPARISON.sha256(reference) if reference else None,
                    "draft_manifest_sha256": draft_manifest},
        "mask_confidence": MASK_CONFIDENCE, "crop_product_veto": args.veto_recorte, "floor_continuity_veto": args.continuidad_piso,
        "extra_window_geometry": args.frentes_por_ventanas,
        "edge_mask_agreement": args.corroborar_bordes,
        "lower_lip_confirmation": args.confirmar_canto,
        "module_width_confirmation": args.confirmar_modulo, "geometry_before_inference": args.geometria_primero,
        "shared_line_evidence": args.lineas_compartidas,
        "mask_weights": args.pesos_mascara.as_posix() if args.pesos_mascara else None,
        "controls": verification, "reservation_sha256": reservation_fingerprint,
        "photo_hashes": {photo.as_posix(): diag.COMPARISON.sha256(photo) for _, photo, _ in records},
        "variants": {**baseline, "limites_acuerdo_y_segmentacion_directa": outcome},
        "diagnosis_by_gate": build_summary_by_gate(outcome, records),
    }
    suffix = "-".join(option for option in ("lineas" if args.lineas_compartidas else None,
                                            "rapido" if args.geometria_primero else None,
                                            "modulo" if args.confirmar_modulo else None,
                                            "canto" if args.confirmar_canto else None,
                                            "bordes" if args.corroborar_bordes else None,
                                            "ventanas" if args.frentes_por_ventanas else None,
                                            "piso" if args.continuidad_piso else None,
                                            "veto-recorte" if args.veto_recorte else None,
                                            "regresion" if args.regresion else None, "v1") if option)
    output = args.salida or diag.BASE / f"comparacion-segmentacion-automatica-{suffix}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(output, flush=True)


if __name__ == "__main__":
    main()
