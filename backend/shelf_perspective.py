"""Propose validation-only shelf fronts from converging rails and uprights."""

from itertools import combinations

from PIL import Image

from .shelf_rails import Rail, RailBand
from .shelf_structure import _height_at, find_shelf_structure


def convergent_family(rails, quality, width, height):
    center = width / 2
    # Avoid estimating the perspective from short fragments alone.
    long_rails = [rail for rail in rails if rail.right - rail.left >= .40 * width]
    families = []
    for first, second in combinations(long_rails, 2):
        difference = first.slope - second.slope
        if abs(difference) < .16:
            continue
        x = center + (second.y - first.y) / difference
        if not (-3.5 * width <= x <= -.08 * width or 1.08 * width <= x <= 4.5 * width):
            continue
        y = _height_at(first, x, center)
        if not -.25 * height < y < 1.25 * height:
            continue
        inliers = [rail for rail in long_rails if abs(_height_at(rail, x, center) - y) <= .027 * height]
        if len(inliers) < 5 or inliers[-1].y - inliers[0].y < .22 * height:
            continue
        # Count support in distinct rays. A shelf lip often has two nearby edges.
        distinct = []
        for rail in sorted(inliers, key=lambda rail: quality[rail] * (rail.right - rail.left), reverse=True):
            if not any(abs(old.y - rail.y) < .038 * height for old in distinct):
                distinct.append(rail)
        if len(distinct) >= 5:
            score = sum(quality[rail] * (rail.right - rail.left) / width for rail in distinct)
            families.append((score, distinct))
    return sorted(max(families, key=lambda family: family[0])[1], key=lambda rail: rail.y) if families else []


def module_spans(rails, posts, width, height):
    """Use long uprights that are present alongside most of the convergent rails."""
    center = width / 2
    candidates = []
    for post in posts:
        x = post.y
        if not .05 * width <= x <= .95 * width or post.right - post.left < .42 * height:
            continue
        crossings = sum(rail.left - .08 * width <= x <= rail.right + .08 * width
                        and post.left <= _height_at(rail, x, center) <= post.right for rail in rails)
        if crossings >= .70 * len(rails):
            candidates.append((x, crossings, post))
    distinct = []
    for x, crossings, post in sorted(candidates, key=lambda row: (row[1], row[2].right - row[2].left), reverse=True):
        if all(abs(x - old) >= .12 * width for old in distinct):
            distinct.append(x)
    return [(left, right) for left, right in zip(sorted(distinct), sorted(distinct)[1:])
            if right - left >= .25 * width]


def perspective_bands(rails, quality, posts, width, height):
    family = convergent_family(rails, quality, width, height)
    if not family:
        return []
    found = []
    center = width / 2
    for start, end in module_spans(family, posts, width, height):
        for upper, lower in zip(family, family[1:]):
            left, right = max(start, upper.left, lower.left), min(end, upper.right, lower.right)
            # Require image evidence across the module. No extrapolation across missing shelf edges.
            if right - left < .82 * (end - start):
                continue
            gaps = [_height_at(lower, x, center) - _height_at(upper, x, center) for x in (left, right)]
            if min(gaps) < .018 * height or min(gaps) < .20 * max(gaps) or max(gaps) > .27 * height:
                continue
            # These bands have converging rails and two corroborating uprights.
            # The narrow-module confidence gate is reserved for the legacy local bands.
            found.append(RailBand(Rail(left, right, upper.y, upper.slope), Rail(left, right, lower.y, lower.slope),
                                  center))
    return found


def find_perspective_bands(image: Image.Image) -> list[RailBand]:
    return find_shelf_structure(image, group_bands=perspective_bands)
