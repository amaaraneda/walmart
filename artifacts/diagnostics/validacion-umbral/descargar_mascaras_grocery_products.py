"""Descarga pares de Grocery Products, verifica su origen y los reduce sin recortar."""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from time import sleep
from urllib.parse import quote

import requests
from PIL import Image, ImageOps


REPOSITORY = "gapDetection/gapDetectionDatasets"
REVISION = "d3ca21cebd0c6adfd5d4a04f027b4105e3e066d5"
ROOT = Path("data/gap_detection_public/Grocery Products")
EDGE = 768


def get(url):
    for attempt in range(3):
        try:
            reply = requests.get(url, timeout=45)
            reply.raise_for_status()
            return reply
        except requests.RequestException:
            if attempt == 2:
                raise
            sleep(1 + attempt)


def load_blob(blob):
    url = f"https://raw.githubusercontent.com/{REPOSITORY}/{REVISION}/{quote(blob['path'])}"
    content = get(url).content
    header = f"blob {len(content)}\0".encode()
    if hashlib.sha1(header + content).hexdigest() != blob["sha"]:
        raise ValueError(f"HASH incorrecto: {blob['path']}")
    return content


def pairs():
    response = get(f"https://api.github.com/repos/{REPOSITORY}/git/trees/{REVISION}?recursive=1").json()
    for split in ("Train", "Test"):
        folders = {}
        for kind, pattern in (("Images", r"(\d+)(?:jpg)?\.jpg"), ("Masks", r"(\d+)\.tiff")):
            prefix = f"Grocery Products/{split}/{kind}/"
            files = [(re.fullmatch(pattern, entry["path"][len(prefix):]), entry) for entry in response["tree"]
                     if entry["type"] == "blob" and entry["path"].startswith(prefix)]
            folders[kind] = {int(match[1]): entry for match, entry in files if match}
        images, masks = folders["Images"], folders["Masks"]
        if images.keys() != masks.keys():
            raise ValueError(f"Los identificadores de fotos y máscaras difieren en {split}")
        for index in sorted(images):
            yield split, index, images[index], masks[index]


def download(entry):
    split, index, photo_blob, mask_blob = entry
    photo_file = ROOT / split / "Images" / f"{index}.jpg"
    mask_file = ROOT / split / "Masks" / f"{index}.tiff"
    try:
        photo_source = load_blob(photo_blob)
        mask_source = load_blob(mask_blob)
        with Image.open(BytesIO(photo_source)) as photo, Image.open(BytesIO(mask_source)) as mask:
            original_size = photo.size
            orientation = photo.getexif().get(274, 1)
            if photo.size != mask.size and orientation != 1:
                photo = ImageOps.exif_transpose(photo)
            if photo.size != mask.size:
                raise ValueError(f"dimensiones distintas {photo.size} y {mask.size}")
            preview = photo.convert("RGB")
            preview.thumbnail((EDGE, EDGE), Image.Resampling.LANCZOS)
            reduced = mask.convert("L").resize(preview.size, Image.Resampling.NEAREST)
            binary = reduced.point(lambda level: 255 if level > 127 else 0)
            preview.save(photo_file, quality=93, optimize=True)
            binary.save(mask_file, compression="tiff_lzw")
        return {"split": split, "id": index, "raw_image_path": photo_blob["path"], "raw_mask_path": mask_blob["path"],
                "image_blob": photo_blob["sha"], "mask_blob": mask_blob["sha"], "original_size": original_size,
                "reduced_size": preview.size, "image_sha256": hashlib.sha256(photo_file.read_bytes()).hexdigest(),
                "mask_sha256": hashlib.sha256(mask_file.read_bytes()).hexdigest()}
    except (ValueError, OSError, requests.RequestException) as exc:
        return {"split": split, "id": index, "error": str(exc), "raw_image_path": photo_blob["path"]}


def main():
    inputs = list(pairs())
    if [sum(row[0] == split for row in inputs) for split in ("Train", "Test")] != [184, 121]:
        raise ValueError("La revisión fuente no contiene los 305 pares esperados")
    for split in ("Train", "Test"):
        for kind in ("Images", "Masks"):
            (ROOT / split / kind).mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        output = []
        for index, record in enumerate(pool.map(download, inputs), 1):
            output.append(record)
            if "error" in record:
                print(record, flush=True)
            if index % 30 == 0 or index == len(inputs):
                print(f"{index}/{len(inputs)} pares procesados", flush=True)
    report = {"source": f"https://github.com/{REPOSITORY}", "revision": REVISION, "max_edge": EDGE,
              "masks": "binarias; reducción por vecino más cercano; se conserva el encuadre",
              "split": "publicado por los autores", "pairs": output}
    (ROOT / "fuente.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if any("error" in record for record in output):
        raise SystemExit("Hay pares excluidos. Revisar fuente.json antes de usarlos.")


if __name__ == "__main__":
    main()
