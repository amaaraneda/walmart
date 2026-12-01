"""Validate human shelf-front and empty-space polygons before model evaluation."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from itertools import product
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

STOCK_THRESHOLD_PERCENT = 30


def _polygon(value, width: int, height: int, label: str):
    if not isinstance(value, list) or len(value) < 3:
        raise ValueError(f"{label}: se requieren al menos tres puntos")
    points = []
    for point in value:
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError(f"{label}: punto inválido")
        x, y = point
        if (isinstance(x, bool) or isinstance(y, bool) or
                not isinstance(x, (int, float)) or not isinstance(y, (int, float)) or
                not math.isfinite(x) or not math.isfinite(y) or
                not 0 <= x < width or not 0 <= y < height):
            raise ValueError(f"{label}: coordenada fuera de imagen")
        points.append((x, y))
    return points


def _mask(size, polygons):
    mask = Image.new("1", size, 0)
    draw = ImageDraw.Draw(mask)
    for polygon in polygons:
        draw.polygon(polygon, fill=1)
    return mask


def measure_shelf(shelf: dict, width: int, height: int):
    """Return reference occupancy and alert for a clear, fully reviewed level."""
    roi = _polygon(shelf.get("roi"), width, height, "roi")
    gaps = shelf.get("gaps")
    if not isinstance(gaps, list):
        raise ValueError("gaps debe ser una lista; [] significa lleno y revisado")
    gap_polygons = [_polygon(g, width, height, f"gap {i}") for i, g in enumerate(gaps)]
    roi_mask = _mask((width, height), [roi])
    gap_mask = _mask((width, height), gap_polygons)
    roi_array = np.asarray(roi_mask, dtype=bool)
    gap_array = np.asarray(gap_mask, dtype=bool)
    roi_area = int(roi_array.sum())
    gap_area = int(gap_array.sum())
    if roi_area == 0:
        raise ValueError("roi tiene área cero")
    outside_area = int(np.logical_and(gap_array, ~roi_array).sum())
    if outside_area:
        raise ValueError(f"{outside_area} píxeles de huecos fuera de roi")
    roi_columns = int(roi_array.any(axis=0).sum())
    gap_columns = int(gap_array.any(axis=0).sum())
    occupied_columns = roi_columns - gap_columns
    result = {
        "occupancy_percent": 100 * occupied_columns / roi_columns,
        "area_occupancy_percent": 100 * (roi_area - gap_area) / roi_area,
        "low_stock_alert": 100 * occupied_columns < STOCK_THRESHOLD_PERCENT * roi_columns,
    }
    if "measured_frontage" in shelf:
        measured = shelf["measured_frontage"]
        if not isinstance(measured, dict):
            raise ValueError("measured_frontage debe indicar usable_mm y occupied_mm")
        usable = measured.get("usable_mm")
        occupied = measured.get("occupied_mm")
        if type(usable) is not int or type(occupied) is not int or not 0 <= occupied <= usable or usable == 0:
            raise ValueError("medición en milímetros inválida: 0 <= occupied_mm <= usable_mm, con usable_mm > 0")
        result.update(
            reference_source="measured_frontage",
            measured_frontage={"usable_mm": usable, "occupied_mm": occupied},
            image_occupancy_percent=result["occupancy_percent"],
            occupancy_percent=100 * occupied / usable,
            low_stock_alert=100 * occupied < STOCK_THRESHOLD_PERCENT * usable,
        )
    return result


def validate_record(record: dict, root: Path, *, require_reviewed: bool = True):
    if not isinstance(record, dict) or record.get("version") != 1:
        raise ValueError("version debe ser 1")
    image_name = record.get("image")
    if not isinstance(image_name, str) or Path(image_name).name != image_name or image_name in ("", ".", ".."):
        raise ValueError("image debe ser un nombre de archivo simple")
    image_path = root / "images" / image_name
    if not image_path.is_file():
        raise ValueError(f"no existe la imagen {image_path}")
    with Image.open(image_path) as image:
        width, height = ImageOps.exif_transpose(image).size
    if record.get("width") != width or record.get("height") != height:
        raise ValueError(f"dimensiones JSON distintas de imagen ({width}×{height})")
    scene_id = record.get("scene_id")
    if not isinstance(scene_id, str) or not scene_id.strip():
        raise ValueError("scene_id obligatorio")
    split = record.get("split")
    if split not in ("train", "val", "test"):
        raise ValueError("split debe ser train, val o test")
    status = record.get("review_status")
    if status not in ("draft", "reviewed") or (require_reviewed and status != "reviewed"):
        raise ValueError("la anotación debe estar revisada")
    shelves = record.get("shelves")
    if not isinstance(shelves, list) or not shelves:
        raise ValueError("shelves debe incluir al menos un nivel")
    ids = set()
    results = []
    for shelf in shelves:
        if not isinstance(shelf, dict):
            raise ValueError("nivel inválido")
        shelf_id = shelf.get("id")
        if not isinstance(shelf_id, str) or not shelf_id or shelf_id in ids:
            raise ValueError("id de nivel ausente o duplicado")
        ids.add(shelf_id)
        visibility = shelf.get("visibility")
        if visibility not in ("clear", "occluded", "unusable"):
            raise ValueError(f"{shelf_id}: visibility inválida")
        if visibility == "clear":
            metric = measure_shelf(shelf, width, height)
            results.append({"shelf_id": shelf_id, "roi": shelf["roi"], **metric})
        else:
            if "measured_frontage" in shelf:
                raise ValueError(f"{shelf_id}: la medición física sólo se admite con visibilidad clara")
            results.append({"shelf_id": shelf_id, "excluded": visibility})
    return {"image": image_name, "scene_id": scene_id, "split": split,
            "review_status": status, "shelves": results}


def validate_dataset(root: Path, *, require_reviewed: bool = True, fingerprint=False):
    annotation_paths = sorted((root / "annotations").glob("*.json"))
    if not annotation_paths:
        raise ValueError("no hay anotaciones reales en annotations/")
    records = []
    scenes = {}
    images = set()
    image_hashes = {}
    for path in annotation_paths:
        try:
            annotation = path.read_bytes()
            result = validate_record(json.loads(annotation.decode("utf-8")), root, require_reviewed=require_reviewed)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
        if result["image"] in images:
            raise ValueError(f"imagen duplicada: {result['image']}")
        images.add(result["image"])
        digest = hashlib.sha256((root / "images" / result["image"]).read_bytes()).hexdigest()
        if digest in image_hashes:
            raise ValueError(f"imágenes idénticas: {image_hashes[digest]} y {result['image']}")
        image_hashes[digest] = result["image"]
        scene = result["scene_id"]
        if scene in scenes and scenes[scene] != result["split"]:
            raise ValueError(f"fuga de escena {scene}: {scenes[scene]} / {result['split']}")
        scenes[scene] = result["split"]
        if fingerprint:
            result["fingerprint"] = {"image_sha256": digest, "annotation": path.name,
                                     "annotation_sha256": hashlib.sha256(annotation).hexdigest()}
        records.append(result)
    return records


def build_test_reservation(records):
    images = [{
        "scene_id": record["scene_id"], "image": record["image"],
        "review_status": record["review_status"], **record["fingerprint"],
    } for record in records if record["split"] == "test"]
    if not images:
        raise ValueError("no hay imágenes en la partición test para reservar")
    images.sort(key=lambda image: (image["scene_id"], image["image"]))
    return {"version": 1, "split": "test",
            "review_status": "reviewed" if all(image["review_status"] == "reviewed" for image in images) else "draft",
            "images": images}


def verify_test_reservation(path: Path, records):
    raw = path.read_bytes()
    if json.loads(raw.decode("utf-8")) != build_test_reservation(records):
        raise ValueError("la reserva de test no coincide con las fotos, etiquetas o escenas actuales")
    return hashlib.sha256(raw).hexdigest()


def validate_controlled_threshold(records):
    """Find reviewed physical trials on both sides of 30% and at the exact limit."""
    trials_by_front = {}
    for record in records:
        if record["split"] != "test" or record["review_status"] != "reviewed":
            continue
        scene = record["scene_id"]
        for shelf in record["shelves"]:
            measured = shelf.get("measured_frontage")
            if measured is None:
                continue
            usable = measured["usable_mm"]
            occupied = measured["occupied_mm"]
            difference = 100 * occupied - STOCK_THRESHOLD_PERCENT * usable
            side = "below" if difference < 0 else "above" if difference > 0 else "exact"
            trial = {"image": record["image"], "frontage": measured, "percent": shelf["occupancy_percent"]}
            front = scene, shelf["shelf_id"], usable
            trials_by_front.setdefault(front, {}).setdefault(side, []).append(trial)

    complete = {}
    for (scene, shelf_id, _), sides in trials_by_front.items():
        if scene in complete or len(sides) != 3:
            continue
        # Each position around the threshold needs its own capture.
        for trials in product(sides["below"], sides["exact"], sides["above"]):
            if len({trial["image"] for trial in trials}) == 3:
                complete[scene] = {"shelf_id": shelf_id, "trials": list(trials)}
                break
    if len(complete) < 2:
        raise ValueError(f"control incompleto: {len(complete)} de 2 escenas con tres capturas físicas revisadas "
                         "del mismo nivel, bajo el 30 %, al 30 % exacto y sobre el 30 %")
    return complete


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="directorio con images/ y annotations/")
    parser.add_argument("--allow-drafts", action="store_true")
    parser.add_argument("--controlled-threshold", action="store_true",
                        help="verifica dos escenas de prueba con mediciones físicas a ambos lados del 30 %% y al límite")
    reservation = parser.add_mutually_exclusive_group()
    reservation.add_argument("--reservar-test", type=Path, help="guarda las huellas de la partición test por escena")
    reservation.add_argument("--verificar-reserva", type=Path, help="coteja fotos y etiquetas con una reserva existente")
    args = parser.parse_args()
    try:
        records = validate_dataset(args.root, require_reviewed=not args.allow_drafts,
                                   fingerprint=bool(args.reservar_test or args.verificar_reserva))
        controlled = validate_controlled_threshold(records) if args.controlled_threshold else None
        if args.reservar_test:
            manifest = build_test_reservation(records)
            args.reservar_test.parent.mkdir(parents=True, exist_ok=True)
            with args.reservar_test.open("x", encoding="utf-8") as output:
                output.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            print(f"Reserva de test ({manifest['review_status']}): {args.reservar_test}")
        if args.verificar_reserva:
            verified = verify_test_reservation(args.verificar_reserva, records)
            print(f"Reserva verificada: SHA-256 {verified}")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"ERROR: {exc}\n")
    counts = Counter(record["split"] for record in records)
    print(f"Válido: {len(records)} imágenes; escenas: {len(set(r['scene_id'] for r in records))}; splits: {dict(counts)}")
    if controlled:
        for scene, result in controlled.items():
            trials = ", ".join(f"{trial['image']} ({trial['percent']:.3f} %)" for trial in result["trials"])
            print(f"Escena {scene}, nivel {result['shelf_id']}: {trials}")
    for record in records:
        for shelf in record["shelves"]:
            if "excluded" in shelf:
                print(f"{record['image']} / {shelf['shelf_id']}: excluido ({shelf['excluded']})")
            else:
                print(f"{record['image']} / {shelf['shelf_id']}: {shelf['occupancy_percent']:.2f}% ; alerta={shelf['low_stock_alert']}")


if __name__ == "__main__":
    main()
