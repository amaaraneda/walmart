"""Propose shelf fronts from image lines, independently of product detections."""

from dataclasses import dataclass
from math import ceil

import cv2
import numpy as np
from PIL import Image

from .coverage import Box, union_length


@dataclass(frozen=True)
class Rail:
    left: float
    right: float
    y: float  # Height at the center of the image.
    slope: float


@dataclass(frozen=True)
class RailBand:
    upper: Rail
    lower: Rail
    center_x: float
    edge_fallback: bool = False
    local_module: bool = False

    @property
    def span(self):
        return max(self.upper.left, self.lower.left), min(self.upper.right, self.lower.right)

    def middle(self, x):
        return (self.upper.y + self.lower.y) / 2 + (self.upper.slope + self.lower.slope) / 2 * (x - self.center_x)

    def contains(self, x, y, *, inset=0.0):
        left, right = self.span
        offset = x - self.center_x
        top = self.upper.y + self.upper.slope * offset
        bottom = self.lower.y + self.lower.slope * offset
        margin = (bottom - top) * inset
        return left <= x <= right and top + margin < y < bottom - margin

    def outline(self):
        left, right = self.span
        return [(round(x), round(rail.y + rail.slope * (x - self.center_x)))
                for rail, x in ((self.upper, left), (self.upper, right),
                                (self.lower, right), (self.lower, left))]

    def rectified_x(self, x):
        """Map x into a rectified frontage with the same endpoints as the image."""
        left, right = self.span
        slope = self.lower.slope - self.upper.slope
        separation = self.lower.y - self.upper.y
        height_left = separation + slope * (left - self.center_x)
        height_right = separation + slope * (right - self.center_x)
        if min(height_left, height_right, right - left) <= 0:
            return x
        projected = (x - left) / (right - left)
        # The vertical scales at the ends give the projective depth ratio.
        position = projected * height_right / ((1 - projected) * height_left + projected * height_right)
        return left + position * (right - left)


def _merge_rails(segments, width, height, *, coverage, continuity):
    rails = []
    segments.sort(key=lambda rail: rail.right - rail.left, reverse=True)
    while segments:
        anchor, *remaining = segments
        compatible = [rail for rail in remaining
                      if abs(rail.y - anchor.y) <= .021 * height
                      and abs(rail.slope - anchor.slope) <= .055]
        segments = [rail for rail in remaining if rail not in compatible]
        intervals = [(rail.left, rail.right) for rail in [anchor, *compatible]]
        left, right = min(a for a, _ in intervals), max(b for _, b in intervals)
        covered = union_length(intervals)
        if covered < coverage * width or covered < continuity * (right - left):
            continue
        rails.append(Rail(left, right, anchor.y, anchor.slope))
    return sorted(rails, key=lambda rail: rail.y)


def _pair_rails(rails, width, height, *, min_span, edge_fallback=False):
    return [RailBand(upper, lower, width / 2, edge_fallback)
            for upper, lower in zip(rails, rails[1:])
            if .042 * height <= lower.y - upper.y <= .20 * height
            and abs(lower.slope - upper.slope) * width < .65 * (lower.y - upper.y)
            and min(upper.right, lower.right) - max(upper.left, lower.left) >= min_span * width]


def _module_bands(segments, width, height):
    """Look for a stack of rails that repeatedly end at the same lateral borders."""
    tracks = []
    for rail in sorted(segments, key=lambda r: r.right - r.left, reverse=True):
        if not .25 * width <= rail.right - rail.left <= .57 * width or abs(rail.slope) > .30:
            continue
        duplicate = any(abs(rail.left - old.left) < .045 * width
                        and abs(rail.right - old.right) < .045 * width
                        and abs(rail.y - old.y) < .021 * height for old in tracks)
        if not duplicate:
            tracks.append(rail)
    tracks.sort(key=lambda r: r.y)

    def shares_module(upper, lower):
        return (.045 * height <= lower.y - upper.y <= .19 * height
                and abs(upper.left - lower.left) <= .045 * width
                and abs(upper.right - lower.right) <= .045 * width
                and abs(upper.slope - lower.slope) <= .045)

    below = {upper: next((lower for lower in tracks if shares_module(upper, lower)), None)
             for upper in tracks}
    middle_rails = {lower for lower in below.values() if lower is not None and below[lower] is not None}
    return [RailBand(upper, lower, width / 2, local_module=True)
            for upper, lower in below.items()
            if lower is not None and (upper in middle_rails or lower in middle_rails)]


def find_rail_bands(image: Image.Image) -> list[RailBand]:
    gray = image.convert("L")
    gray.thumbnail((768, 768))
    width, height = gray.size
    sx, sy = image.width / width, image.height / height
    detected = cv2.createLineSegmentDetector().detect(np.asarray(gray))[0]
    if detected is None:
        return []
    segments = []
    for x1, y1, x2, y2 in detected.reshape(-1, 4).tolist():
        length = abs(x2 - x1)
        if length < .10 * width or abs(y2 - y1) > .46 * length:
            continue
        slope = (y2 - y1) / (x2 - x1)
        segments.append(Rail(min(x1, x2), max(x1, x2), y1 + slope * (width / 2 - x1), slope))

    regular = [s for s in segments if s.right - s.left >= .12 * width and abs(s.slope) <= .25]
    rails = _merge_rails(regular, width, height, coverage=.58, continuity=.84)
    bands = _pair_rails(rails, width, height, min_span=.55)
    # A steep or fragmented first shelf may have two visible rails without
    # meeting the full-frame support used elsewhere in the photo.
    edge_rails = _merge_rails(segments, width, height, coverage=.46, continuity=.72)
    for band in _pair_rails(edge_rails, width, height, min_span=.49, edge_fallback=True):
        ys = [y for _, y in band.outline()]
        if not 0 <= min(ys) <= .085 * height or max(ys) >= height:
            continue
        left, right = band.span
        x = (left + right) / 2
        if any(known.contains(x, band.middle(x), inset=.20) for known in bands):
            continue
        bands.append(band)
    bands.extend(_module_bands(segments, width, height))

    def scale(rail):
        return Rail(rail.left * sx, rail.right * sx, rail.y * sy, rail.slope * sy / sx)

    return [RailBand(scale(band.upper), scale(band.lower), image.width / 2,
                     band.edge_fallback, band.local_module)
            for band in bands]


def _gap_interval(band: RailBand, gap: Box, *, rectify=False):
    left, right = band.span
    start, end = max(left, gap.x1), min(right, gap.x2)
    if end <= start:
        return None
    x = (start + end) / 2
    if not band.contains(x, (gap.y1 + gap.y2) / 2):
        return None
    if not all(gap.y1 <= band.middle(edge) <= gap.y2 for edge in (start, end)):
        slope = (band.upper.slope + band.lower.slope) / 2
        if not band.edge_fallback or not slope:
            return None
        # Count only the interval where the sloped front intersects the gap
        # proposal. Its axis-aligned edges can cut off one end of the shelf.
        crossings = sorted(band.center_x + (y - band.middle(band.center_x)) / slope
                           for y in (gap.y1, gap.y2))
        start, end = max(start, crossings[0]), min(end, crossings[1])
    if end <= start:
        return None
    if rectify:
        start, end = band.rectified_x(start), band.rectified_x(end)
    # Where a proposal reaches a rail end, keep the edge uncertain instead of
    # extrapolating emptiness to the very edge of the observed frontage.
    margin = .05 * (right - left)
    if start - left < margin:
        start = left + margin
    if right - end < margin:
        end = right - margin
    return (start, end) if end > start else None


def _product_intervals(band: RailBand, products: list[Box], *, rectify=False):
    left, right = band.span
    intervals = [(max(left, box.x1), min(right, box.x2)) for box in products if box.x1 < right and box.x2 > left]
    if rectify:
        return [(band.rectified_x(a), band.rectified_x(b)) for a, b in intervals]
    return intervals


def _visible_gap_width(band: RailBand, gap: Box, products: list[Box], *, rectify=False) -> float:
    interval = _gap_interval(band, gap, rectify=rectify)
    if interval is None:
        return 0.0
    start, end = interval
    contradiction = union_length([
        (max(start, a), min(end, b)) for a, b in _product_intervals(band, products, rectify=rectify)
        if a < end and b > start
    ])
    return max(0.0, end - start - contradiction)


def low_stock_bounds(bands: list[RailBand], boxes: list[Box], gaps: list[Box], threshold: float,
                     *, rectify=False) -> list[dict]:
    results = []
    for band in bands:
        left, right = band.span
        width = right - left
        products = [box for box in boxes
                    if band.contains((box.x1 + box.x2) / 2, (box.y1 + box.y2) / 2)]
        gap_width = 0.0
        for gap in gaps:
            if gap.confidence < (.65 if band.local_module else .35):
                continue
            visible = _visible_gap_width(band, gap, products, rectify=rectify)
            # A weaker gap needs agreement with the center of a nearly empty
            # band. This rejects proposals centered in the air above the front.
            midpoint = (max(left, gap.x1) + min(right, gap.x2)) / 2
            centered = band.contains(midpoint, (gap.y1 + gap.y2) / 2, inset=.35)
            if gap.confidence >= .50 or (not products and visible >= .85 * width and centered):
                gap_width = max(gap_width, visible)
        # Require a broad positive cue even when the caller requests a high threshold.
        if gap_width / width <= .50 or (band.edge_fallback and (products or gap_width < .85 * width)):
            continue
        maximum = ceil(1000 * (width - gap_width) / width - 1e-9) / 10
        if maximum >= threshold:
            continue
        outline = band.outline()
        ys = [y for _, y in outline]
        result = {
            "region": {"left": round(left), "top": min(ys), "right": round(right), "bottom": max(ys)},
            "outline": outline, "detections": len(products), "occupancy_percent": None,
            "occupancy_upper_bound_percent": maximum, "empty_percent": None,
            "void_candidate_percent": None, "low_stock_candidate": True, "low_stock_alert": None,
            "review_required": True, "method": "rail_and_gap_frontage_bound",
        }
        if band.edge_fallback:
            result["partial_frontage"] = True
        if band.local_module:
            result["module_frontage"] = True
        if rectify:
            result["method"] = "rectified_rail_and_gap_frontage_bound"
        results.append(result)
    return results
