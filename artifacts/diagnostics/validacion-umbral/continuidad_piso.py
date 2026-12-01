"""Identifica líneas oblicuas que continúan del candidato hacia el piso visible."""

import cv2
import numpy as np
from PIL import Image


def scene_lines(image):
    gray = image.convert("L")
    gray.thumbnail((768, 768), Image.Resampling.BILINEAR)
    detected = cv2.createLineSegmentDetector().detect(np.asarray(gray))[0]
    if detected is None:
        return np.empty((0, 4)), (1, 1)
    x1, y1, x2, y2 = detected.reshape(-1, 4).T
    dx, dy = abs(x2 - x1), abs(y2 - y1)
    oblique = (.08 * dy < dx) & (dx < 1.60 * dy)
    lines = np.stack((np.where(y1 <= y2, x1, x2), np.minimum(y1, y2),
                      np.where(y1 <= y2, x2, x1), np.maximum(y1, y2)), axis=1)
    return lines[oblique], (gray.width / image.width, gray.height / image.height)


def crossings(scene, outline):
    lines, scale = scene
    top_left, top_right, bottom_right, bottom_left = np.asarray(outline) * scale
    span = bottom_right[0] - bottom_left[0]
    if span <= 0 or not len(lines):
        return []
    lower_slope = (bottom_right[1] - bottom_left[1]) / span
    upper_slope = (top_right[1] - top_left[1]) / span
    x_start, y_start, x_end, y_end = lines.T
    distance_start = y_start - (bottom_left[1] + lower_slope * (x_start - bottom_left[0]))
    distance_end = y_end - (bottom_left[1] + lower_slope * (x_end - bottom_left[0]))
    crosses = (distance_start < -4) & (distance_end > 12)
    fractions = -distance_start[crosses] / (distance_end[crosses] - distance_start[crosses])
    x = x_start[crosses] + (x_end[crosses] - x_start[crosses]) * fractions
    depth = bottom_left[1] + lower_slope * (x - bottom_left[0]) - top_left[1] - upper_slope * (x - top_left[0])
    inside = (bottom_left[0] + .08 * span <= x) & (x <= bottom_right[0] - .08 * span)
    continuous = inside & (-distance_start[crosses] >= .10 * depth) & (distance_end[crosses] >= .20 * depth)
    return [round(float(position / scale[0]), 1) for position in x[continuous]]
