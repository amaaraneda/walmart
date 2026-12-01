"""Locate sequences of shelf edges from the image alone."""

import cv2
import numpy as np
from PIL import Image

from .shelf_rails import Rail, RailBand, _merge_rails


def _height_at(rail: Rail, x: float, center: float) -> float:
    return rail.y + rail.slope * (x - center)


def _split_stack(stack: list[Rail], left: float, right: float, posts: list[Rail],
                 width: int, height: int) -> list[tuple[float, float]]:
    """Use uprights that cross several of the stack's edges as module dividers."""
    dividers = []
    center = width / 2
    for post in posts:
        x = post.y
        if not left + .18 * width < x < right - .12 * width:
            continue
        crossings = sum(post.left - .04 * height <= _height_at(rail, x, center)
                        <= post.right + .04 * height for rail in stack)
        if crossings >= 3:
            dividers.append(x)
    limits = [left]
    for x in sorted(dividers):
        if x - limits[-1] >= .18 * width:
            limits.append(x)
    limits.append(right)
    return [(a, b) for a, b in zip(limits, limits[1:]) if b - a >= .18 * width]


def _repeated_bands(rails: list[Rail], quality: dict[Rail, float], posts: list[Rail],
                    width: int, height: int) -> list[RailBand]:
    center = width / 2
    below = {rail: [] for rail in rails}
    for i, upper in enumerate(rails):
        for lower in rails[i + 1:]:
            left, right = max(upper.left, lower.left), min(upper.right, lower.right)
            if right - left < .23 * width:
                continue
            distances = [_height_at(lower, x, center) - _height_at(upper, x, center) for x in (left, right)]
            if min(distances) >= .016 * height and max(distances) <= .29 * height and sum(distances) >= .086 * height:
                below[upper].append(lower)

    stacks = []
    for upper in rails:
        for second in below[upper]:
            stack = [upper, second]
            left, right = max(upper.left, second.left), min(upper.right, second.right)
            while True:
                first, middle = stack[-2:]
                options = []
                for lower in below[middle]:
                    start, end = max(left, lower.left), min(right, lower.right)
                    if end - start < .23 * width:
                        continue
                    ratios = []
                    for x in (start + .1 * (end - start), end - .1 * (end - start)):
                        first_gap = _height_at(middle, x, center) - _height_at(first, x, center)
                        second_gap = _height_at(lower, x, center) - _height_at(middle, x, center)
                        ratios.append(second_gap / first_gap)
                    if min(ratios) >= .62 and max(ratios) <= 1.60 and max(ratios) - min(ratios) <= .48:
                        score = ((end - start) / width + .28 * quality[lower]
                                 - .35 * sum(abs(1 - ratio) for ratio in ratios))
                        options.append((score, lower, start, end))
                if not options:
                    break
                _, rail, left, right = max(options, key=lambda item: item[0])
                stack.append(rail)
            if len(stack) < 3:
                continue
            # Prefer a coherent covering stack over small coincidental alignments.
            size = right - left
            midpoint = (left + right) / 2
            extent = _height_at(stack[-1], midpoint, center) - _height_at(stack[0], midpoint, center)
            if extent >= .13 * height:
                support = sum(quality[rail] for rail in stack)
                stacks.append((size * support * (.65 + extent / height), stack, left, right))

    bands = []
    used_spans = []
    for _, stack, left, right in sorted(stacks, key=lambda item: item[0], reverse=True):
        if any(min(end, right) - max(start, left) > .08 * min(end - start, right - left)
               for start, end in used_spans):
            continue
        used_spans.append((left, right))
        modules = _split_stack(stack, left, right, posts, width, height)
        for start, end in modules:
            for upper, lower in zip(stack, stack[1:]):
                # Each pair may remain visible past the common span used to
                # verify the stack. Respect a divider where one was found.
                a, b = (max(upper.left, lower.left), min(upper.right, lower.right)) if len(modules) == 1 else (start, end)
                band = RailBand(Rail(a, b, upper.y, upper.slope), Rail(a, b, lower.y, lower.slope), center)
                duplicate = False
                for old in bands:
                    overlap_left, overlap_right = max(a, old.span[0]), min(b, old.span[1])
                    x = (overlap_left + overlap_right) / 2
                    if overlap_right - overlap_left > .40 * min(b - a, old.span[1] - old.span[0]) and (
                        old.contains(x, band.middle(x), inset=.16) or band.contains(x, old.middle(x), inset=.16)
                    ):
                        duplicate = True
                        break
                if not duplicate:
                    bands.append(band)
        if len(used_spans) == 2:
            break
    return bands


def _rail_support(rail: Rail, vertical_gradient: np.ndarray) -> float:
    height, width = vertical_gradient.shape
    x = np.arange(round(rail.left), min(width, round(rail.right) + 1), 2)
    if len(x) < 8:
        return 0.0
    y = np.rint(rail.y + rail.slope * (x - width / 2)).astype(int)
    valid = (y >= 2) & (y < height - 2)
    if valid.mean() < .90:
        return 0.0
    window = vertical_gradient[y[valid][None, :] + np.arange(-2, 3)[:, None], x[valid][None, :]]
    # The same side of a solid shelf edge should consistently darken or lighten.
    return float(max(np.mean(window.max(axis=0) >= 40), np.mean(window.min(axis=0) <= -40)))


def _vertical_posts(pixels: np.ndarray, segments: np.ndarray | None) -> list[Rail]:
    height, width = pixels.shape
    # A shelf lip often interrupts the visible upright. The Hough segments can
    # bridge these short interruptions where LSD finds separate pieces.
    upright_hough = cv2.HoughLinesP(cv2.Canny(pixels, 45, 125), 1, np.pi / 360,
                                   threshold=max(19, round(.045 * height)),
                                   minLineLength=round(.20 * height), maxLineGap=round(.045 * height))
    horizontal_gradient = cv2.Sobel(pixels, cv2.CV_16S, 1, 0, ksize=3).T
    vertical = []
    for lines, min_length, max_slope in ((segments, .08, .21), (upright_hough, .20, .14)):
        if lines is None:
            continue
        for x1, y1, x2, y2 in lines.reshape(-1, 4).tolist():
            dx, dy = x2 - x1, y2 - y1
            if abs(dy) < min_length * height or abs(dx) > max_slope * abs(dy):
                continue
            slope = dx / dy
            post = Rail(min(y1, y2), max(y1, y2), x1 + slope * (height / 2 - y1), slope)
            if _rail_support(post, horizontal_gradient) >= .65:
                vertical.append(post)
    return _merge_rails(vertical, height, width, coverage=.23, continuity=.72)


def _scene_lines(pixels):
    _, width = pixels.shape
    detected = cv2.createLineSegmentDetector().detect(pixels)[0]
    hough = cv2.HoughLinesP(cv2.Canny(pixels, 30, 100), 1, np.pi / 360,
                           threshold=max(18, round(.040 * width)),
                           minLineLength=max(15, round(.10 * width)), maxLineGap=round(.038 * width))
    return detected, hough


def _horizontal_rails(gradient, line_groups):
    height, width = gradient.shape
    segments = []
    for lines in line_groups:
        if lines is None:
            continue
        for x1, y1, x2, y2 in lines.reshape(-1, 4).tolist():
            dx, dy = x2 - x1, y2 - y1
            if abs(dx) < .075 * width or abs(dy) > 1.15 * abs(dx):
                continue
            slope = dy / dx
            segments.append(Rail(min(x1, x2), max(x1, x2), y1 + slope * (width / 2 - x1), slope))
    segments = [rail for rail in segments if _rail_support(rail, gradient) >= .68]
    rails = _merge_rails(segments, width, height, coverage=.23, continuity=.72)
    quality = {rail: _rail_support(rail, gradient) for rail in rails}
    return [rail for rail in rails if quality[rail] >= .58], quality


def _scale_bands(bands, source_size, target_size):
    width, height = source_size
    target_width, target_height = target_size
    sx, sy = target_width / width, target_height / height

    def scale(rail):
        return Rail(rail.left * sx, rail.right * sx, rail.y * sy, rail.slope * sy / sx)

    return [RailBand(scale(band.upper), scale(band.lower), target_width / 2,
                     band.edge_fallback, band.local_module)
            for band in bands if all(0 <= y < height for _, y in band.outline())]


def find_shelf_structure(image: Image.Image, *, group_bands=None) -> list[RailBand]:
    gray = image.convert("L")
    gray.thumbnail((768, 768))
    pixels = np.asarray(gray)
    detected, hough = _scene_lines(pixels)
    gradient = cv2.Sobel(pixels, cv2.CV_16S, 0, 1, ksize=3)
    rails, quality = _horizontal_rails(gradient, (detected, hough))
    posts = _vertical_posts(pixels, detected)
    bands = (group_bands or _repeated_bands)(rails, quality, posts, gray.width, gray.height)
    return _scale_bands(bands, gray.size, image.size)


def describe_structure(image: Image.Image) -> list[dict]:
    regions = []
    for index, band in enumerate(find_shelf_structure(image), 1):
        outline = band.outline()
        xs, ys = zip(*outline)
        regions.append({"id": index, "outline": outline,
                        "region": {"left": min(xs), "right": max(xs), "top": min(ys), "bottom": max(ys)}})
    return regions
