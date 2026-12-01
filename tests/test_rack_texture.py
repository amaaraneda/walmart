from PIL import Image, ImageDraw

from backend.coverage import Box
from backend.rack_texture import verify_rack_detections


def test_repetitive_wire_boxes_require_corroboration_before_removal():
    image = Image.new("RGB", (1000, 600), "#999")
    draw = ImageDraw.Draw(image)
    for y in (126, 134, 141):
        draw.line((0, y, 999, y), fill="#444", width=2)
    ambiguous = [Box(x, 122, x + 55, 146, .4) for x in (20, 90, 160, 230, 660, 740, 820, 900)]
    products = [Box(x, 75, x + 59, 146, .7) for x in (410, 487)]
    for box in products:
        draw.rectangle((box.x1, box.y1, box.x2, box.y2), fill="#ed3500")
    assert verify_rack_detections(image, ambiguous + products, lambda _: products) == products
    assert verify_rack_detections(image, ambiguous + products, lambda _: []) == ambiguous + products

    # Stock spread across the shelf can sit next to repetitive shelf edges.
    far_product = Box(972, 72, 997, 146, .85)
    draw.rectangle((far_product.x1, far_product.y1, far_product.x2, far_product.y2), fill="#06b446")
    wide_front = ambiguous + products + [far_product]
    assert verify_rack_detections(image, wide_front, lambda _: products) == wide_front
