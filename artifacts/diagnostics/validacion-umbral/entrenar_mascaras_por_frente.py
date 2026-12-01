"""Adapta U-Net usando niveles rectificados. Reserva por escena antes de ajustar."""

import argparse
import hashlib
import importlib
import json
import random
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, ImageOps
from torch.utils.data import DataLoader

from backend.gap_model import GapUNet, SIZE, image_tensor
from backend.train_gaps import GapDataset, evaluate, loss_function, pairs
from backend.validate_stock_annotations import measure_shelf, validate_dataset, verify_test_reservation


BASE = Path(__file__).resolve().parent
REGISTRY = BASE / "registro-fotos-y-etiquetas-exploratorias-v1.json"
OUTPUT = Path("artifacts/candidates/gap-frentes-v1")
TESTS = ("lote-publico-seis-fotos", "lote-publico-reserva-ventanas")
SEED = 42
oracle = importlib.import_module("artifacts.diagnostics.validacion-umbral.evaluar_mascaras_frente_conocido")
grocery_audit = importlib.import_module("artifacts.diagnostics.validacion-umbral.auditar_grocery_products")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def level_annotations(reference):
    return [
        {**shelf, "occupancy": measure_shelf(shelf, reference["width"], reference["height"])["occupancy_percent"]}
        for shelf in reference["shelves"] if shelf["visibility"] == "clear"
    ]


def read_records():
    records = []
    for entry in json.loads(REGISTRY.read_text(encoding="utf-8"))["images"]:
        photo, annotation = Path(entry["image"]), Path(entry["annotation"])
        if (digest(photo), digest(annotation)) != (entry["image_sha256"], entry["annotation_sha256"]):
            raise ValueError(f"Cambiaron las referencias de {photo}")
        ref = json.loads(annotation.read_text(encoding="utf-8"))
        levels = level_annotations(ref)
        if levels:
            records.append({**entry, "levels": levels})
    return records


def partition(records, pretrained_photos):
    groups = defaultdict(list)
    for row in records:
        groups[row["scene_id"]].append(row)
    strata = defaultdict(list)
    for scene, images in groups.items():
        if any(row["image_sha256"] in pretrained_photos for row in images):
            continue
        levels = [level for row in images for level in row["levels"]]
        mostly_low = sum(level["occupancy"] < 30 for level in levels) * 2 >= len(levels)
        strata[(images[0]["cohort"], mostly_low)].append(scene)
    validation = {
        scene for scenes in strata.values()
        for scene in sorted(scenes, key=lambda name: hashlib.sha256(f"{SEED}/{name}".encode()).digest())[:round(.30 * len(scenes))]
    }
    return ([row for row in records if row["scene_id"] not in validation],
            [row for row in records if row["scene_id"] in validation])


def test_reservations():
    reserved = {}
    for name in TESTS:
        root = BASE / name
        entries = validate_dataset(root, require_reviewed=False, fingerprint=True)
        reserved[name] = {
            "reservation_sha256": verify_test_reservation(root / "reserva.json", entries),
            "images": [row["fingerprint"]["image_sha256"] for row in entries],
        }
    return reserved


def front_samples(records):
    samples = []
    for entry in records:
        with Image.open(entry["image"]) as source:
            image = np.asarray(ImageOps.exif_transpose(source).convert("RGB"))
        for level in entry["levels"]:
            crop, matrix, width, height, margin = oracle.rectify_reference(image, level["roi"])
            target = np.zeros((crop.height, crop.width), dtype=np.uint8)
            target[margin:margin + height] = oracle.fronts.polygon(level["gaps"], width, height, margin, matrix)
            valid = np.zeros_like(target)
            valid[margin:margin + height] = 1
            label, valid_mask = [
                torch.from_numpy(cv2.resize(array, (SIZE, SIZE), interpolation=cv2.INTER_NEAREST)).float()[None]
                for array in (target, valid)
            ]
            samples.append((image_tensor(crop), label, valid_mask, level["occupancy"]))
    return samples


def frontage_loss(logits, target, valid):
    probability = logits.sigmoid()
    bce = F.binary_cross_entropy_with_logits(logits, target, reduction="none")
    bce = (bce * valid).sum() / valid.sum().clamp_min(1)
    dims = (1, 2, 3)
    intersection = (probability * target * valid).sum(dim=dims)
    total = ((probability + target) * valid).sum(dim=dims)
    dice = 1 - ((2 * intersection + 1) / (total + 1)).mean()
    rows = valid[:, :, :, :1].sum(dim=2, keepdim=True)
    distance = valid.cumsum(dim=2)
    core = valid * ((distance >= rows * .25) & (distance <= rows * .75))
    count = core.sum(dim=2).clamp_min(1)
    width_error = F.l1_loss((probability * core).sum(dim=2) / count, (target * core).sum(dim=2) / count)
    return bce + dice + .5 * width_error


def evaluate_fronts(model, loader, levels=None):
    model.eval()
    errors = []
    tp = fp = fn = low = high = found = false_proposals = 0
    memory_format = (torch.channels_last if next(model.parameters()).is_contiguous(memory_format=torch.channels_last)
                     else torch.contiguous_format)
    with torch.inference_mode():
        for image, target, valid, occupancy in loader:
            probability = model(image.contiguous(memory_format=memory_format)).sigmoid()
            region, truth, predicted = valid.bool(), target.bool(), probability >= .60
            tp += int((predicted & truth & region).sum())
            fp += int((predicted & ~truth & region).sum())
            fn += int((~predicted & truth & region).sum())
            for index, percent in enumerate(occupancy):
                inside = valid[index, 0, :, 0].bool()
                _, upper = oracle.fronts.frontage(probability[index, 0, inside].numpy(), [], .60)
                _, reference = oracle.fronts.frontage(target[index, 0, inside].numpy(), [], 1)
                errors.append(abs(upper - reference))
                positive = float(percent) < 30
                low += int(positive)
                high += int(not positive)
                found += int(positive and upper < 30)
                false_proposals += int(not positive and upper < 30)
                if levels is not None:
                    levels.append({"reference_percent": float(percent), "known_front_mask_bound": upper,
                                   "annotated_mask_bound": reference})
    return {
        "iou": tp / max(1, tp + fp + fn), "pixel_precision": tp / max(1, tp + fp),
        "pixel_recall": tp / max(1, tp + fn), "projected_width_mae_pp": float(np.mean(errors)),
        "below_30": low, "reported_below_30": found, "at_or_above_30": high, "false_proposals": false_proposals,
    }


def write_json(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def grocery_pairs(protected_paths=()):
    root = grocery_audit.ROOT
    source = json.loads((root / "fuente.json").read_text(encoding="utf-8"))
    verified = [grocery_audit.read_pair(row) for row in source["pairs"]]
    train_entries = [row for row in verified if row["split"] == "Train"]
    test_entries = [row for row in verified if row["split"] == "Test"]
    if len(train_entries) != 184 or len(test_entries) != 121:
        raise ValueError("Grocery Products no tiene los 184 y 121 pares esperados")
    protected = {row["signature"] for row in test_entries}
    for path in protected_paths:
        with Image.open(path) as photo:
            protected.add(grocery_audit.signature(ImageOps.exif_transpose(photo)))
    excluded = [row["id"] for row in train_entries
                if any((row["signature"] ^ other).bit_count() <= 4 for other in protected)]

    def pair(row):
        folder = root / row["split"]
        return folder / "Images" / f"{row['id']}.jpg", folder / "Masks" / f"{row['id']}.tiff", "Grocery Products"

    train = [pair(row) for row in train_entries if row["id"] not in excluded]
    test = [pair(row) for row in test_entries]
    reservation = {"source_sha256": digest(root / "fuente.json"), "revision": source["revision"],
                   "training_ids": [row["id"] for row in train_entries if row["id"] not in excluded],
                   "excluded_training_ids": excluded,
                   "test_sha256": [row["image_sha256"] for row in test_entries]}
    return train, test, reservation


def training_batches(public_loader, train_loader, expanded):
    def augmented(front):
        image, target, valid, _ = front
        if random.random() < .5:
            image, target, valid = image.flip(-1), target.flip(-1), valid.flip(-1)
        image = (image * random.uniform(.84, 1.16) + random.uniform(-.06, .06)).clamp(0, 1)
        return image, target, valid

    if expanded:
        # Each source is traversed exactly once. Interleave rectified levels
        # evenly while the remaining steps train only on the full-photo masks.
        fronts = iter(train_loader)
        stages, local_count = len(public_loader), len(train_loader)
        for index, full in enumerate(public_loader):
            with_front = ((index + 1) * local_count // stages) > (index * local_count // stages)
            yield full, augmented(next(fronts)) if with_front else None
        return
    public = iter(public_loader)
    for front in train_loader:
        front = augmented(front)
        full = next(public, None)
        if full is None:
            public = iter(public_loader)
            full = next(public)
        yield full, front


def train(args):
    random.seed(SEED)
    torch.manual_seed(SEED)
    torch.set_num_threads(args.threads)
    public = pairs("Train")
    random.Random(SEED).shuffle(public)
    cut = round(.20 * len(public))
    public_val, public_train = public[:cut], public[cut:]
    reserved = test_reservations()
    reserved_hashes = {sha for entry in reserved.values() for sha in entry["images"]}
    public_hashes = {digest(photo) for photo, _, _ in public_train}
    records = read_records()
    training, validation = partition(records, public_hashes)
    grocery = None
    protected_paths = [photo for photo, _, _ in public_val + pairs("Test")]
    protected_paths.extend(Path(row["image"]) for row in records)
    for name in TESTS:
        path = BASE / name
        reserved_files = json.loads((path / "reserva.json").read_text(encoding="utf-8"))
        protected_paths.extend(path / "images" / row["image"] for row in reserved_files["images"])
    if args.grocery_products:
        additions, _, grocery = grocery_pairs(protected_paths)
        public_train.extend(additions)
        public_hashes.update(digest(photo) for photo, _, _ in additions)
    if reserved_hashes & (public_hashes | {row["image_sha256"] for row in records}):
        raise ValueError("Una foto reservada aparece en los datos de ajuste")
    public_loader = DataLoader(GapDataset(public_train, augment=True), batch_size=args.batch, shuffle=True)
    public_validation = DataLoader(GapDataset(public_val), batch_size=args.batch)
    train_loader = DataLoader(front_samples(training), batch_size=args.batch, shuffle=True)
    val_loader = DataLoader(front_samples(validation), batch_size=args.batch)
    use_channels_last = args.congelar_normalizacion or args.grocery_products
    memory_format = torch.channels_last if use_channels_last else torch.contiguous_format
    model = GapUNet().to(memory_format=memory_format)
    model.load_state_dict(torch.load(args.initial, map_location="cpu", weights_only=True))
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=.0001)
    baseline = evaluate_fronts(model, val_loader)
    public_baseline = evaluate(model, public_validation)
    args.output.mkdir(parents=True, exist_ok=True)
    weights = args.output / "gap-unet.pt"
    if weights.resolve() == args.initial.resolve():
        raise ValueError("Guarda el candidato en una carpeta diferente de los pesos iniciales")
    split = {
        name: [{"scene_id": row["scene_id"], "image": row["image"], "image_sha256": row["image_sha256"],
                "annotation_sha256": row["annotation_sha256"], "levels": len(row["levels"])} for row in subset]
        for name, subset in (("train", training), ("validation", validation))
    }
    report = {"initial_sha256": digest(args.initial), "seed": SEED, "size": SIZE, "lr": args.lr,
              "frozen_batch_statistics": args.congelar_normalizacion,
              "cpu_memory_layout": "channels_last" if use_channels_last else "contiguous",
              "public_train": len(public_train), "public_validation": len(public_val), "reserved": reserved,
              "grocery_products": grocery,
              "baseline_validation": baseline, "baseline_public_validation": public_baseline, "epochs": []}
    write_json(args.output / "particiones.json", split)
    print(f"Frentes de entrenamiento: {len(train_loader.dataset)}. Validación: {len(val_loader.dataset)}. Base: {baseline}", flush=True)
    best_score = float("-inf")
    for epoch in range(1, args.epochs + 1):
        model.train()
        if args.congelar_normalizacion:
            for layer in model.modules():
                if isinstance(layer, torch.nn.BatchNorm2d):
                    layer.eval()
        losses = []
        for (original, original_target), front in training_batches(public_loader, train_loader, args.grocery_products):
            optimizer.zero_grad(set_to_none=True)
            if front is not None:
                image, target, valid = front
                local_loss = frontage_loss(model(image.contiguous(memory_format=memory_format)), target, valid)
            else:
                local_loss = None
            public_loss = loss_function(model(original.contiguous(memory_format=memory_format)), original_target)
            total = .5 * public_loss if local_loss is None else local_loss + .5 * public_loss
            total.backward()
            optimizer.step()
            losses.append(float(total.detach()))
        metrics = evaluate_fronts(model, val_loader)
        public_metrics = evaluate(model, public_validation)
        score = (metrics["iou"] - .005 * metrics["projected_width_mae_pp"]
                 - .25 * metrics["false_proposals"] / max(1, metrics["at_or_above_30"])
                 - max(0, public_baseline["iou"] - public_metrics["iou"]))
        row = {"epoch": epoch, "loss": float(np.mean(losses)), "validation": metrics,
               "public_validation": public_metrics, "selection_score": score}
        report["epochs"].append(row)
        if score > best_score:
            best_score = score
            report["selected_epoch"] = epoch
            torch.save(model.state_dict(), weights)
        report["candidate_sha256"] = digest(weights)
        write_json(args.output / "entrenamiento.json", report)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    if test_reservations() != reserved:
        raise ValueError("Cambiaron las reservas durante el entrenamiento")
    if grocery and grocery_pairs(protected_paths)[2] != grocery:
        raise ValueError("Cambió la reserva de Grocery Products durante el entrenamiento")


def evaluate_reserved(args):
    torch.set_num_threads(args.threads)
    report = json.loads((args.output / "entrenamiento.json").read_text(encoding="utf-8"))
    tuned = args.output / "gap-unet.pt"
    reserved = test_reservations()
    if report["reserved"] != reserved or report["candidate_sha256"] != digest(tuned):
        raise ValueError("Cambiaron las reservas o el checkpoint seleccionado")
    configs = {"original": oracle.fronts.segmenters["original"], "adaptado": oracle.fronts.segmenters["adaptado"],
               "ajustado_frentes": tuned}
    summaries = {}
    for name in TESTS:
        root = BASE / name
        records = []
        for annotation in sorted((root / "annotations").glob("*.json")):
            ref = json.loads(annotation.read_text(encoding="utf-8"))
            if ref["split"] == "test":
                records.append({"image": root / "images" / ref["image"], "scene_id": ref["scene_id"],
                                "levels": level_annotations(ref)})
        loader = DataLoader(front_samples(records), batch_size=args.batch)
        identities = [{"scene_id": record["scene_id"], "image": record["image"].name, "level": shelf["id"]}
                      for record in records for shelf in record["levels"]]
        suite = {}
        for variant, path in configs.items():
            model = GapUNet().to(memory_format=torch.channels_last)
            model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
            levels = []
            summary = evaluate_fronts(model, loader, levels)
            suite[variant] = {"sha256": digest(path), "summary": summary,
                              "levels": [{**identity, **level} for identity, level in zip(identities, levels, strict=True)]}
            print(name, variant, json.dumps(summary), flush=True)
        summaries[name] = suite
    write_json(args.output / "comparacion-frentes-conocidos.json", {"reserved": reserved, "cohorts": summaries})
    if report.get("grocery_products"):
        _, examples, source = grocery_pairs()
        if any(source[field] != report["grocery_products"][field] for field in ("source_sha256", "test_sha256")):
            raise ValueError("Cambió el test de Grocery Products")
        loader = DataLoader(GapDataset(examples), batch_size=args.batch)
        results = {}
        for variant, path in configs.items():
            model = GapUNet().to(memory_format=torch.channels_last)
            model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
            results[variant] = {"sha256": digest(path), "summary": evaluate(model, loader)}
            print("Grocery Products", variant, results[variant]["summary"], flush=True)
        write_json(args.output / "comparacion-grocery-products.json", {"test": len(examples), "weights": results})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initial", type=Path, default=oracle.fronts.segmenters["original"])
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--batch", type=int, default=4)
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--lr", type=float, default=.00015)
    parser.add_argument("--solo-evaluar", action="store_true")
    parser.add_argument("--congelar-normalizacion", action="store_true",
                        help="Conserva las medias y varianzas del checkpoint original")
    parser.add_argument("--grocery-products", action="store_true",
                        help="Añade las máscaras de entrenamiento de Grocery Products, sin tocar su test")
    args = parser.parse_args()
    if min(args.epochs, args.batch, args.threads) < 1 or args.lr <= 0:
        parser.error("Los tamaños, épocas, hilos y tasa de aprendizaje deben ser positivos")
    if args.grocery_products and not args.solo_evaluar and args.output.resolve() == OUTPUT.resolve():
        parser.error("--grocery-products requiere un directorio de salida separado")
    if args.solo_evaluar:
        evaluate_reserved(args)
    else:
        train(args)


if __name__ == "__main__":
    main()
