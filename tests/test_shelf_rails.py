from PIL import Image, ImageDraw

from backend.coverage import Box
from backend.shelf_rails import Rail, RailBand, find_rail_bands, low_stock_bounds
from backend.shelf_structure import find_shelf_structure


def test_gap_bound_uses_a_strict_threshold():
    band = RailBand(Rail(100, 900, 100, 0), Rail(100, 900, 200, 0), 500)
    bounds = []
    for coverage in (.71, .70, .69):
        half_width = coverage * 400
        gap = Box(500 - half_width, 120, 500 + half_width, 180, .85)
        bounds.append(low_stock_bounds([band], [], [gap], 30))
    assert bounds[0][0]["occupancy_upper_bound_percent"] == 29
    assert not bounds[1]
    assert not bounds[2]


def test_gap_overlapping_products_requires_more_evidence():
    band = RailBand(Rail(100, 900, 100, 0), Rail(100, 900, 200, 0), 500)
    gap = Box(135, 120, 865, 180, .85)
    product = Box(390, 115, 590, 197, .85)
    assert not low_stock_bounds([band], [product], [gap], 30)


def test_rectified_frontage_preserves_the_threshold_in_both_oblique_directions():
    band_left, band_right, y = 100, 900, 100
    width = band_right - band_left
    legacy_outcomes = []
    for height_left, height_right, start in ((80, 240, .10), (240, 80, .05)):
        lower = Rail(band_left, band_right, y + (height_left + height_right) / 2,
                     (height_right - height_left) / width)
        band = RailBand(Rail(band_left, band_right, y, 0), lower, 500)

        def project(physical_fraction):
            image_fraction = physical_fraction / height_right
            depth = (1 - physical_fraction) / height_left + image_fraction
            return band_left + width * image_fraction / depth

        for occupancy in (25, 30, 35):
            end = start + (100 - occupancy) / 100
            gap = Box(project(start), 107, project(end), 247, .9)
            assert abs(band.rectified_x(gap.x1) - (band_left + width * start)) < 1e-8
            assert abs(band.rectified_x(gap.x2) - (band_left + width * end)) < 1e-8

            legacy_outcomes.append(bool(low_stock_bounds([band], [], [gap], 30)))
            revised = low_stock_bounds([band], [], [gap], 30, rectify=True)
            assert bool(revised) is (occupancy < 30)
            if revised:
                assert revised[0]["occupancy_upper_bound_percent"] == occupancy
                assert revised[0]["low_stock_alert"] is None
    assert legacy_outcomes == [False, False, False, True, True, True]


def test_fragmented_sloping_rails_form_a_band_near_the_top():
    image = Image.new("RGB", (640, 640), "#bbb")
    draw = ImageDraw.Draw(image)
    for y in (23, 111):
        for start, end in ((70, 177), (193, 304), (320, 427), (443, 554)):
            draw.line((start, y + (start - 320) * .08, end, y + (end - 320) * .08),
                      fill="black", width=4)
    bands = find_rail_bands(image)
    assert len(bands) == 1
    assert bands[0].contains(320, 67)
    results = low_stock_bounds(bands, [], [Box(70, 10, 554, 130, .8)], 30)
    assert len(results) == 1
    assert results[0]["low_stock_candidate"] is True


def test_moderate_gap_requires_very_wide_coverage_and_no_product_evidence():
    band = RailBand(Rail(100, 900, 100, 0), Rail(100, 900, 200, 0), 500)
    broad = Box(110, 120, 890, 180, .40)
    narrower = Box(190, 120, 820, 180, .40)
    off_center = Box(110, 90, 890, 153, .40)
    product = Box(850, 120, 880, 190, .8)
    assert low_stock_bounds([band], [], [broad], 30)
    assert not low_stock_bounds([band], [], [narrower], 30)
    assert not low_stock_bounds([band], [], [off_center], 30)
    assert not low_stock_bounds([band], [product], [broad], 30)


def test_steep_first_shelf_uses_only_the_visible_part_of_the_gap():
    image = Image.new("RGB", (640, 640), "#bbb")
    draw = ImageDraw.Draw(image)
    for y in (75, 155):
        draw.line((80, y + 76.8, 540, y - 70.4), fill="black", width=4)
    bands = find_rail_bands(image)
    assert len(bands) == 1 and bands[0].edge_fallback
    gap = Box(80, 30, 540, 182, .8)
    row, = low_stock_bounds(bands, [], [gap], 30)
    assert 10 < row["occupancy_upper_bound_percent"] <= 15
    assert row["partial_frontage"] is True
    assert not low_stock_bounds(bands, [Box(310, 100, 327, 130, .8)], [gap], 30)


def test_narrow_module_uses_repeated_lateral_limits():
    image = Image.new("RGB", (1000, 600), "#bbb")
    draw = ImageDraw.Draw(image)
    for y in (200, 280, 360):
        draw.line((560, y, 965, y + 17), fill="black", width=5)
    bands = find_rail_bands(image)
    gap = Box(562, 290, 962, 372, .86)
    neighbor = Box(450, 300, 540, 350, .9)
    row, = low_stock_bounds(bands, [neighbor], [gap], 30)
    assert row["module_frontage"] is True
    assert 555 <= row["region"]["left"] <= 566
    assert row["occupancy_upper_bound_percent"] < 30
    assert not low_stock_bounds(bands, [neighbor], [Box(562, 290, 962, 372, .6)], 30)


def test_interrupted_upright_separates_two_modules():
    image = Image.new("RGB", (900, 650), "#282a28")
    draw = ImageDraw.Draw(image)
    heights = [85, 180, 280, 380, 485, 570]
    for upper, lower in zip(heights, heights[1:]):
        draw.line((485, upper + 15, 485, lower - 15), fill="#a7b0ad", width=6)
    for y in heights:
        draw.line((85, y, 815, y), fill="#c4ccca", width=7)

    shelves = find_shelf_structure(image)

    assert len(shelves) == 10
    assert sum(abs(shelf.span[1] - 485) <= 4 for shelf in shelves) == 5
    assert sum(abs(shelf.span[0] - 485) <= 4 for shelf in shelves) == 5
