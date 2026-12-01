"""Valida los pares importados y busca escenas que no deben cruzar particiones."""

import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


ROOT = Path("data/gap_detection_public/Grocery Products")
BASE = Path("artifacts/diagnostics/validacion-umbral")


def signature(image):
    small = cv2.resize(np.asarray(image.convert("L")), (32, 32), interpolation=cv2.INTER_AREA)
    coefficients = cv2.dct(small.astype(np.float32))[:8, :8].flatten()[1:]
    median = np.median(coefficients)
    bits = "".join("1" if value > median else "0" for value in coefficients)
    return int(bits, 2)


def read_pair(record):
    folder = ROOT / record["split"]
    photo_path = folder / "Images" / f"{record['id']}.jpg"
    mask_path = folder / "Masks" / f"{record['id']}.tiff"
    for path, key in ((photo_path, "image_sha256"), (mask_path, "mask_sha256")):
        if hashlib.sha256(path.read_bytes()).hexdigest() != record[key]:
            raise ValueError(f"Cambió el archivo {path}")
    with Image.open(photo_path) as photo, Image.open(mask_path) as mask:
        labels = np.asarray(mask)
        if photo.size != mask.size or list(photo.size) != record["reduced_size"]:
            raise ValueError(f"El tamaño no coincide en {photo_path}")
        if np.any((labels != 0) & (labels != 255)):
            raise ValueError(f"La máscara no es binaria: {mask_path}")
        return {**record, "signature": signature(photo), "gap_fraction": float((labels == 255).mean())}


def compare_segmenters(test, revision):
    import torch
    from torch.utils.data import DataLoader
    from backend.gap_model import GapUNet
    from backend.train_gaps import GapDataset, evaluate

    torch.set_num_threads(6)
    root = Path("artifacts/candidates")
    configs = {"original": root / "gap-unet/gap-unet.pt", "adaptado": root / "gap-adapted/gap-unet.pt",
               "frentes": root / "gap-frentes-v1/gap-unet.pt"}
    images = [(ROOT / "Test/Images" / f"{row['id']}.jpg", ROOT / "Test/Masks" / f"{row['id']}.tiff", "Grocery Products")
              for row in test]
    samples = DataLoader(GapDataset(images), batch_size=6)
    outcomes = {}
    for variant, weights in configs.items():
        model = GapUNet().to(memory_format=torch.channels_last)
        model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
        outcomes[variant] = {"sha256": hashlib.sha256(weights.read_bytes()).hexdigest(), "metrics": evaluate(model, samples)}
        print(variant, outcomes[variant]["metrics"], flush=True)
    report = {"test": len(test), "source_revision": revision, "weights": outcomes}
    file = BASE / "comparacion-grocery-products-sin-ajuste-v1.json"
    file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluar-segmentadores", action="store_true")
    args = parser.parse_args()
    source = json.loads((ROOT / "fuente.json").read_text(encoding="utf-8"))
    errors = [row for row in source["pairs"] if "error" in row]
    rows = [read_pair(row) for row in source["pairs"] if "error" not in row]
    training = [row for row in rows if row["split"] == "Train"]
    test = [row for row in rows if row["split"] == "Test"]
    suspects = []
    for left, right in product(training, test):
        distance = (left["signature"] ^ right["signature"]).bit_count()
        if distance <= 4:
            suspects.append({"train_id": left["id"], "test_id": right["id"], "phash_distance": distance,
                             "same_original_blob": left["image_blob"] == right["image_blob"]})
    summary = {
        "revision": source["revision"], "train": len(training), "test": len(test),
        "source_errors": errors,
        "empty_masks": {split: sum(row["gap_fraction"] == 0 for row in scope)
                        for split, scope in (("train", training), ("test", test))},
        "cross_split_candidates": suspects,
        "quarantined_train_ids": sorted({row["train_id"] for row in suspects}),
        "perceptual_check": "Candidatos con distancia <= 4 en los 63 coeficientes DCT; requieren inspección.",
    }
    path = BASE / "auditoria-grocery-products-v1.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.evaluar_segmentadores:
        compare_segmenters(test, source["revision"])


if __name__ == "__main__":
    main()
