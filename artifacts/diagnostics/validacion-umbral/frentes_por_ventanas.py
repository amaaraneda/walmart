"""Busca módulos pequeños cuyos bordes se mantienen al variar el contexto lateral."""

from dataclasses import replace

import cv2
import numpy as np
from PIL import Image

from backend.shelf_rails import Rail, RailBand
from backend.shelf_structure import (
    _horizontal_rails, _repeated_bands, _scale_bands, _scene_lines, _vertical_posts, find_shelf_structure,
)


def global_band(band, offset, center):
    original_center = offset + band.center_x

    def move(rail):
        return replace(rail, left=rail.left + offset, right=rail.right + offset,
                       y=rail.y + rail.slope * (center - original_center))

    return RailBand(move(band.upper), move(band.lower), center,
                    edge_fallback=band.edge_fallback, local_module=True)


def has_visible_ends(band, start, span, full_width):
    left, right = band.span
    guard = .035 * span
    return (start == 0 or left >= guard) and (start + span == full_width or right <= span - guard)


def overlap(left, right):
    a, b = (np.asarray(band.outline(), dtype=np.float32) for band in (left, right))
    inter, _ = cv2.intersectConvexConvex(a, b)
    union = cv2.contourArea(a) + cv2.contourArea(b) - inter
    return inter / union if union > 0 else 0


def clip_to_window(lines, left, right):
    if lines is None:
        return None
    x1, y1, x2, y2 = lines.reshape(-1, 4).T
    start = np.maximum(np.minimum(x1, x2), left)
    end = np.minimum(np.maximum(x1, x2), right - 1)
    visible = end > start
    slope = (y2[visible] - y1[visible]) / (x2[visible] - x1[visible])
    y = y1[visible]
    x = x1[visible]
    a, b = start[visible], end[visible]
    return np.column_stack((a - left, y + slope * (a - x), b - left, y + slope * (b - x)))


class SceneShelfEvidence:
    """Comparte líneas, gradiente y postes entre la foto completa y las ventanas."""

    def __init__(self, photo):
        self.photo_size = photo.size
        gray = photo.convert("L")
        gray.thumbnail((768, 768))
        self.size = gray.size
        pixels = np.asarray(gray)
        self.lines = _scene_lines(pixels)
        self.gradient = cv2.Sobel(pixels, cv2.CV_16S, 0, 1, ksize=3)
        self.posts = _vertical_posts(pixels, self.lines[0])
        self.rails, self.quality = _horizontal_rails(self.gradient, self.lines)

    def full_bands(self, grouper=_repeated_bands):
        return _scale_bands(grouper(self.rails, self.quality, self.posts, *self.size), self.size, self.photo_size)

    def window_bands(self, x, width):
        scene_width, scene_height = self.size
        photo_width, photo_height = self.photo_size
        left = round(x * scene_width / photo_width)
        right = round((x + width) * scene_width / photo_width)
        lines = [clip_to_window(group, left, right) for group in self.lines]
        rails, quality = _horizontal_rails(self.gradient[:, left:right], lines)
        posts = [replace(post, y=post.y - left) for post in self.posts if left <= post.y < right]
        span = right - left
        bands = _repeated_bands(rails, quality, posts, span, scene_height)
        return _scale_bands(bands, (span, scene_height), (width, photo_height))


def find_window_fronts(photo, whole_bands, *, discover=find_shelf_structure, shared=None):
    windows = []
    for fraction in (.55, .70):
        width = round(photo.width * fraction)
        for start in (0, (photo.width - width) // 2, photo.width - width):
            found = shared.window_bands(start, width) if shared else discover(photo.crop((start, 0, start + width, photo.height)))
            bands = [global_band(band, start, photo.width / 2) for band in found
                     if not band.edge_fallback and has_visible_ends(band, start, width, photo.width)]
            windows.append((fraction, bands))
    selected = []
    for fraction, bands in windows:
        other_scales = [other for scale, window in windows if scale != fraction for other in window]
        for band in bands:
            if any(overlap(band, known) >= .63 for known in (*whole_bands, *selected)):
                continue
            if not any(overlap(band, other) >= .50 for other in other_scales):
                continue
            selected.append(band)
    return selected


def contained_fragment(band, anchored, vertical_overlap):
    """Se abstiene si el recorte pierde una parte sustancial del módulo corroborado."""
    left, right = band.span
    span = right - left
    if span <= 0:
        return None
    compatible = []
    for full in anchored:
        a, b = full.span
        shared = min(right, b) - max(left, a)
        if shared < .90 * span:
            continue
        height_match = vertical_overlap(band, full)
        if height_match >= .68:
            compatible.append((full, b - a, height_match))
    # A shorter band can itself belong to a separately corroborated module.
    if any(span >= .80 * width for _, width, _ in compatible):
        return None
    return max(compatible, key=lambda match: (match[2], match[1]))[0] if compatible else None


def lower_lip_support(crop, front_height, margin):
    """Busca dos transiciones opuestas cerca del borde inferior rectificado."""
    gray = np.asarray(crop.convert("L"), dtype=np.float32)
    gray = cv2.GaussianBlur(gray, (0, 0), max(.5, .01 * front_height))
    gray = gray[:, round(.08 * crop.width):round(.92 * crop.width):2]
    edge = margin + front_height - 1
    stride = max(1, round(.025 * front_height))
    offsets = np.arange(-round(.22 * front_height), round(.22 * front_height) + 1)
    offsets = offsets[(edge + offsets - stride >= 0) & (edge + offsets + stride < crop.height)]
    delta = gray[edge + offsets + stride] - gray[edge + offsets - stride]
    rises, falls = (delta > 16).mean(axis=1), (delta < -16).mean(axis=1)
    separation = np.abs(offsets[:, None] - offsets)
    near_edge = np.minimum(np.abs(offsets[:, None]), np.abs(offsets)) <= .055 * front_height
    paired = near_edge & (.04 * front_height <= separation) & (separation <= .22 * front_height)
    scores = np.minimum(rises[:, None], falls)
    return float(np.max(scores[paired], initial=0))


def controls():
    front = RailBand(Rail(35, 115, 41, .12), Rail(35, 115, 125, .12), 80)
    shifted = global_band(front, 100, 250)
    assert shifted.outline() == [(x + 100, y) for x, y in front.outline()]
    assert has_visible_ends(front, 100, 150, 500)
    clipped = replace(front, upper=replace(front.upper, right=149), lower=replace(front.lower, right=149))
    assert not has_visible_ends(clipped, 100, 150, 500)
    assert has_visible_ends(clipped, 350, 150, 500)
    assert not find_window_fronts(Image.new("L", (500, 200)), [front], discover=lambda crop: [])
    assert overlap(shifted, shifted) == 1
    crossing = np.asarray([0, 10, 25, 35], dtype=np.float32)
    assert np.array_equal(clip_to_window(crossing, 5, 21), [[0, 15, 15, 30]])
    wall = np.full((184, 500), 80, dtype=np.uint8)
    wall[142:] = 200
    assert lower_lip_support(Image.fromarray(wall), 100, 42) == 0
    wall[154:] = 80
    assert lower_lip_support(Image.fromarray(wall), 100, 42) >= .90
    return {"translations_preserve_edges": True, "internal_crop_edges_excluded": True,
            "wall_step_does_not_match_two_lip_edges": True}
