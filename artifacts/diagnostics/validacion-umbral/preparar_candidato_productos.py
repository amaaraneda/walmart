"""Prepara una copia de trabajo y ajusta el checkpoint principal para el piloto."""

import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from shutil import copy2

from backend.train import preflight


ROOT = Path.cwd()
DATASET = ROOT / "artifacts/datasets/productos-ampliado-v1"
CANDIDATE = ROOT / "artifacts/candidates/productos-ampliado-v1"
INITIAL = ROOT / "artifacts/models/companero-yolo.pt"
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
SHELF_V2 = ROOT / "data/shelf_products_v2"
PILOT = ROOT / "data/standardized_yolo_v1"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def materialize(source, destination):
    if destination.exists():
        if sha256(source) != sha256(destination):
            raise ValueError(f"El archivo de trabajo difiere de su fuente: {destination}")
        return
    try:
        os.link(source, destination)
    except OSError:
        copy2(source, destination)


def collect(dataset, tag, splits):
    for split in splits:
        for source in sorted((dataset / "images" / split).iterdir()):
            if source.suffix.lower() not in IMAGES:
                continue
            label = dataset / "labels" / split / (source.stem + ".txt")
            if not label.is_file():
                raise ValueError(f"Etiqueta ausente: {label}")
            yield tag, split, source, label


def prepare():
    original = list(collect(SHELF_V2, "shelfv2", ("train", "val", "test")))
    supplemental = list(collect(PILOT, "piloto", ("train",)))
    reserved = {sha256(image) for _, split, image, _ in original if split != "train"}
    diagnostics = ROOT / "artifacts/diagnostics/validacion-umbral"
    for name in ("lote-nuevo-reservado", "lote-bajo-stock", "lote-reservado"):
        reserved.update(sha256(photo) for photo in (diagnostics / name / "images").iterdir()
                        if photo.suffix.lower() in IMAGES)
    DATASET.mkdir(parents=True, exist_ok=True)
    rows = []
    skipped = []
    train_seen = set()
    for tag, split, image, label in original + supplemental:
        digest = sha256(image)
        if split == "train" and digest in reserved | train_seen:
            skipped.append({"file": image.relative_to(ROOT).as_posix(), "reason": "exact_duplicate"})
            continue
        if split == "train":
            train_seen.add(digest)
        for folder, asset in (("images", image), ("labels", label)):
            destination = DATASET / folder / split / f"{tag}_{asset.name}"
            destination.parent.mkdir(parents=True, exist_ok=True)
            materialize(asset, destination)
        rows.append({"source": image.relative_to(ROOT).as_posix(), "split": split, "dataset": tag,
                     "sha256": digest, "image": f"{tag}_{image.name}"})
    config = DATASET / "dataset.yaml"
    config.write_text(f'path: "{DATASET.as_posix()}"\ntrain: images/train\nval: images/val\n'
                      "test: images/test\nnames:\n  0: product\n", encoding="utf-8")
    preflight(DATASET)
    counts = Counter((row["dataset"], row["split"]) for row in rows)
    manifest = {"counts": {f"{tag}/{split}": count for (tag, split), count in counts.items()},
                "excluded": skipped, "images": rows,
                "limitations": "La preparación excluye duplicados exactos. No se conoce la partición original del checkpoint principal."}
    (DATASET / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(manifest["counts"], ensure_ascii=False), flush=True)
    return config


def train(config):
    import torch
    from ultralytics import YOLO

    torch.set_num_threads(6)
    model = YOLO(str(INITIAL))
    model.train(
        data=str(config), epochs=3, imgsz=416, batch=8, workers=0, device="cpu",
        optimizer="AdamW", lr0=0.00015, freeze=10, mosaic=0.25, close_mosaic=0,
        max_det=1000, seed=20260912, plots=False, project=str(ROOT / "artifacts/runs"),
        name="productos-ampliado-v1",
    )
    run = Path(model.trainer.save_dir)
    best = run / "weights/best.pt"
    if not best.is_file():
        raise FileNotFoundError(f"No se generó {best}")
    CANDIDATE.mkdir(parents=True, exist_ok=True)
    target = CANDIDATE / "best.pt"
    copy2(best, target)
    metadata = {"initial_weights_sha256": sha256(INITIAL), "candidate_sha256": sha256(target),
                "training_dataset": config.relative_to(ROOT).as_posix(),
                "training_run": run.relative_to(ROOT).as_posix(), "epochs": 3,
                "training_imgsz": 416, "train_device": "cpu",
                "status": "candidate_pending_separate_comparison"}
    (CANDIDATE / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(f"Candidato guardado en {target}", flush=True)


if __name__ == "__main__":
    train(prepare())
