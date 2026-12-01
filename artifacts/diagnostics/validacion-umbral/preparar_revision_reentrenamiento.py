"""Prioriza borradores para revisar la regla de ocupación antes de reentrenar."""

import hashlib
import json
from pathlib import Path

from backend.validate_stock_annotations import validate_dataset


ROOT = Path.cwd()
BASE = ROOT / 'artifacts/diagnostics/validacion-umbral'
THRESHOLD = 30
NEAR_RANGE = (25, 35)
DIFFICULT_CASES = {
    ('lote-bajo-stock', 'walmart'): 'Perspectiva oblicua y estantes casi vacíos.',
    ('lote-reservado', 'WA0298'): 'Módulo angosto. Revisar los límites útiles de la sección derecha.',
}


def build_review_queue():
    images = []
    image_digests = set()
    for collection in ('lote-bajo-stock', 'lote-reservado'):
        directory = BASE / collection
        for record in validate_dataset(directory, require_reviewed=False):
            image_path = directory / 'images' / record['image']
            annotation_path = directory / 'annotations' / Path(record['image']).with_suffix('.json').name
            if not annotation_path.is_file():
                raise ValueError(f'No se encontró el borrador de {image_path.name}')
            digest = hashlib.sha256(image_path.read_bytes()).hexdigest()
            if digest in image_digests:
                raise ValueError(f'Imagen duplicada entre lotes: {image_path.name}')
            image_digests.add(digest)

            levels = [level for level in record['shelves'] if 'excluded' not in level]
            near = [level for level in levels if NEAR_RANGE[0] <= level['occupancy_percent'] <= NEAR_RANGE[1]]
            key = (collection, record['scene_id'])
            reason = 'Revisar todos los niveles y comprobar el frente útil cerca del 30 %.' if near else DIFFICULT_CASES.get(key)
            images.append({
                'collection': collection,
                'scene_id': record['scene_id'],
                'image': image_path.relative_to(ROOT).as_posix(),
                'draft_annotation': annotation_path.relative_to(ROOT).as_posix(),
                'review_status': record['review_status'],
                'image_sha256': digest,
                'level_count': len(levels),
                'levels_below_threshold': sum(level['occupancy_percent'] < THRESHOLD for level in levels),
                'levels_near_threshold': len(near),
                'priority_reason': reason,
            })

    queue = sorted(
        (image for image in images if image['priority_reason']),
        key=lambda image: (-image['levels_near_threshold'], image['scene_id']),
    )
    local_annotations = ROOT / 'data/stock_ground_truth_v1/annotations'
    return {
        'purpose': 'Revisión de borradores y regresión. Estas imágenes ya se usaron para diagnosticar la demo.',
        'review_method': 'Abrir la foto original en tools/stock_annotator/index.html sin cargar propuestas del modelo. Dibujar los niveles y huecos; comparar luego con el borrador original. Conservar ambos registros.',
        'threshold_percent': THRESHOLD,
        'near_threshold_range_percent': list(NEAR_RANGE),
        'local_annotation_files': len(list(local_annotations.glob('*.json'))),
        'reference_images': len(images),
        'reference_levels': sum(image['level_count'] for image in images),
        'levels_below_threshold': sum(image['levels_below_threshold'] for image in images),
        'levels_near_threshold': sum(image['levels_near_threshold'] for image in images),
        'priority_images': queue,
    }


if __name__ == '__main__':
    report = build_review_queue()
    destination = BASE / 'cola-revision-reentrenamiento.json'
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f"{report['reference_images']} imágenes / {report['reference_levels']} niveles / {report['levels_near_threshold']} cerca del umbral")
    print(f"{len(report['priority_images'])} imágenes priorizadas: {destination.relative_to(ROOT)}")
