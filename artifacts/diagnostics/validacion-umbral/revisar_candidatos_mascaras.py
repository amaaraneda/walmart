"""Prepara láminas con los candidatos nuevos para distinguir fondo y producto."""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


BASE = Path('artifacts/diagnostics/validacion-umbral')
METHOD = 'experimental_rectified_gap_masks'
OUTPUT = BASE / 'revision-mascaras-por-nivel'


def proposals(report):
    by_front = {}
    for variant, results in report['variants'].items():
        for case in results['cases']:
            paired = {level['predicted_shelf_id']: level for level in case['reference_levels']}
            for shelf in case['api_shelves']:
                if shelf['method'] != METHOD:
                    continue
                outline = shelf['outline']
                key = case['image'], tuple(map(tuple, outline))
                item = by_front.setdefault(key, {'image': case['image'], 'outline': outline, 'variants': {}})
                match = paired.get(shelf['id'], {})
                item['variants'][variant] = {'level': match.get('shelf_id'), 'iou': match.get('match_iou'),
                                             'outcome': match.get('outcome', 'sin_emparejar'),
                                             'upper_bound_percent': shelf['occupancy_upper_bound_percent']}
    results = sorted(by_front.values(), key=lambda item: (item['image'], item['outline'][0][1], item['outline'][0][0]))
    return [{'id': index, **item} for index, item in enumerate(results, start=1)]


def tile(item, size):
    with Image.open(item['image']) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')
    width, height = size
    thumbnail = ImageOps.contain(image, (width - 16, height - 42), Image.Resampling.LANCZOS)
    x = (width - thumbnail.width) // 2
    y = 30 + (height - 42 - thumbnail.height) // 2
    canvas = Image.new('RGB', size, '#edf1f6')
    canvas.paste(thumbnail, (x, y))
    draw = ImageDraw.Draw(canvas)
    corners = [(round(a * thumbnail.width / image.width + x), round(b * thumbnail.height / image.height + y))
               for a, b in item['outline']]
    draw.line([*corners, corners[0]], fill='#ffef11', width=3)
    matches = {p['level'] for p in item['variants'].values() if p['level']}
    match_text = ', '.join(sorted(matches)) if matches else 'sin pareja'
    font = ImageFont.load_default(size=14)
    draw.text((8, 4), f'{item["id"]:02}  {Path(item["image"]).stem[:35]}  ·  {match_text}', font=font, fill='#182635')
    return canvas


def main():
    report = json.loads((BASE / 'comparacion-mascaras-por-nivel-v1.json').read_text(encoding='utf8'))
    items = proposals(report)
    OUTPUT.mkdir(exist_ok=True)
    (OUTPUT / 'regiones.json').write_text(json.dumps(items, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    size = 390, 300
    for page, start in enumerate(range(0, len(items), 6), start=1):
        sheet = Image.new('RGB', (size[0] * 3, size[1] * 2), '#edf1f6')
        for slot, item in enumerate(items[start:start + 6]):
            sheet.paste(tile(item, size), (slot % 3 * size[0], slot // 3 * size[1]))
        sheet.save(OUTPUT / f'regiones-{page:02}.jpg', quality=93)
    print(f'{len(items)} regiones distintas en {OUTPUT}')


if __name__ == '__main__':
    main()
