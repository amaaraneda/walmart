"""Reject product boxes caused by repetitive rack textures with a second detector."""

from collections.abc import Callable

import cv2
import numpy as np
from PIL import Image

from .coverage import Box, union_length
from .tiled_detection import overlap
from .visual_occupancy import _fronts


def _crossed_by_wire(patch):
    height, width = patch.shape[:2]
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 28, 95)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=9,
                           minLineLength=max(8, round(.40 * width)), maxLineGap=4)
    return lines is not None and any(
        abs(x2 - x1) >= .53 * width and abs(y2 - y1) <= .22 * abs(x2 - x1)
        and .10 * height < (y1 + y2) / 2 < .90 * height
        for x1, y1, x2, y2 in lines.reshape(-1, 4)
    )


def verify_rack_detections(image: Image.Image, boxes: list[Box],
                           corroborate: Callable[[Image.Image], list[Box]]) -> list[Box]:
    fronts = [front for front in _fronts(boxes, image.height) if len(front.boxes) >= 10]
    if not fronts:
        return boxes
    preview = image.copy()
    preview.thumbnail((1200, 1200))
    pixels = np.asarray(preview)
    sx, sy = preview.width / image.width, preview.height / image.height
    rejected = set()
    other_boxes = None
    for front in fronts:
        flat = {}
        for box in front.boxes:
            left, right = round(box.x1 * sx), round(box.x2 * sx)
            top, bottom = round(box.y1 * sy), round(box.y2 * sy)
            patch = pixels[max(0, top):bottom, max(0, left):right]
            if min(patch.shape[:2]) < 9:
                continue
            chroma = np.ptp(patch[::2, ::2], axis=2)
            low, high = np.percentile(chroma, (25, 90))
            if high <= 82 and high - low <= 34 and box.confidence < .58:
                flat[box] = patch
        foreground = [box for box in front.boxes if box not in flat]
        if not foreground or max(b.x2 for b in foreground) - min(b.x1 for b in foreground) > .45 * image.width:
            continue
        wires = [box for box, patch in flat.items()
                 if box.y2 - box.y1 < .045 * image.height and _crossed_by_wire(patch)]
        # Isolated shelf edges are common in stocked rows. Verify only when
        # the repetitive response accounts for a substantial part of the front.
        if (len(wires) < 6 or len(wires) * 2 < len(front.boxes)
                or union_length([(b.x1, b.x2) for b in wires]) < image.width / 3):
            continue
        if other_boxes is None:
            other_boxes = corroborate(image)
        # True products must meet the same shelf front and extend farther up
        # than the short horizontal wire responses that triggered verification.
        witnesses = [box for box in other_boxes if abs(box.y2 - front.y) <= .018 * image.height
                     and box.y2 - box.y1 > .045 * image.height
                     and any(overlap(box, original) >= .10 for original in foreground)]
        if len(witnesses) < 2:
            continue
        rejected.update(box for box in flat if not any(overlap(box, other) >= .10 for other in witnesses))
    return [box for box in boxes if box not in rejected]
