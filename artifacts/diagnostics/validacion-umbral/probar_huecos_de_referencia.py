"""Aísla la confirmación sustituyendo predicciones por huecos de borrador."""

import importlib
import json
from collections import Counter
from pathlib import Path

from PIL import Image, ImageOps

from backend.coverage import Box
from backend.shelf_rails import low_stock_bounds
from backend.shelf_structure import find_shelf_structure


DIAG = importlib.import_module('artifacts.diagnostics.validacion-umbral.diagnosticar_omisiones')


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def evaluate():
    report = []
    for row in read(DIAG.OUTPUT / 'informe.json')['levels']:
        photo = Path(row['image'])
        data = read(photo.parent.parent / 'annotations' / f'{photo.stem}.json')
        reference = next(level for level in data['shelves'] if level['id'] == row['level'])
        selected = row.get('independent_structure_match')
        if selected is None:
            reason = 'sin_geometria_independiente'
        else:
            with Image.open(photo) as source:
                bands = find_shelf_structure(ImageOps.exif_transpose(source).convert('RGB'))
            geometry = next(item for item in row['independent_structure'] if item['band_index'] == selected)
            band = bands[selected]
            if band.outline() != list(map(tuple, geometry['outline'])):
                raise ValueError(f'La geometría cambió para {photo.name}')
            products = [Box(item['left'], item['top'], item['right'], item['bottom'], item['confidence'])
                        for item in read(Path(row['api_output']))['product_detections']]
            gaps = []
            for polygon in reference['gaps']:
                x, y = zip(*polygon)
                gaps.append(Box(min(x), min(y), max(x), max(y), 1.0))
            if low_stock_bounds([band], products, gaps, DIAG.THRESHOLD):
                reason = 'confirmable_con_hueco_de_referencia'
            elif low_stock_bounds([band], [], gaps, DIAG.THRESHOLD):
                reason = 'bloqueado_por_productos'
            else:
                reason = 'geometria_y_hueco_fuera_de_regla'
        report.append({'image': row['image'], 'level': row['level'], 'outcome': reason})
    return {'purpose': 'Contrafactual con cajas tomadas de los polígonos de borrador. No es una predicción ni estima rendimiento.',
            'summary': dict(Counter(item['outcome'] for item in report)), 'levels': report}


if __name__ == '__main__':
    result = evaluate()
    target = DIAG.OUTPUT / 'huecos-de-referencia.json'
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    print(result['summary'], flush=True)
