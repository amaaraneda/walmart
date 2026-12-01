import unittest

from backend.coverage import Box
from backend.visual_occupancy import estimate_visual_occupancy, reconcile_occupancy


class VisualOccupancyTests(unittest.TestCase):
    def test_no_products_is_unknown_not_zero_stock(self):
        result = estimate_visual_occupancy([], 1000, 500)
        self.assertIsNone(result["occupancy_percent"])

    def test_sparse_front_does_not_shrink_denominator(self):
        boxes = [Box(x, 50, x + 80, 180, .9) for x in (0, 90, 180, 270, 360, 450, 540, 630, 720, 810, 920)]
        boxes += [Box(x, 280, x + 40, 400, .9) for x in (50, 110, 170)]
        result = estimate_visual_occupancy(boxes, 1000, 500)
        self.assertEqual(len(result["shelves"]), 2)
        self.assertGreater(result["shelves"][0]["occupancy_percent"], 80)
        self.assertLess(result["shelves"][1]["occupancy_percent"], 30)
        self.assertTrue(result["shelves"][1]["low_stock_candidate"])
        self.assertIsNone(result["shelves"][1]["low_stock_alert"])

    def test_unframed_crop_is_unknown(self):
        boxes = [Box(x, 50, x + 40, 180, .9) for x in (200, 250, 300, 350, 400)]
        result = estimate_visual_occupancy(boxes, 1000, 500)
        self.assertIsNone(result["occupancy_percent"])
        self.assertEqual(result["reason"], "shelf_width_not_observable")

    def test_candidate_threshold_is_strict_for_measurable_shelf(self):
        reference = [Box(x, 65, x + 85, 190, .9) for x in (20, 145, 270, 395, 520, 645, 770, 895)]
        for percent, candidate in ((29, True), (30, False), (31, False)):
            with self.subTest(percent=percent):
                box_width = 960 * percent / 100 / 3
                target = [Box(x, 315, x + box_width, 450, .9) for x in (95, 385, 675)]
                result = estimate_visual_occupancy(reference + target, 1000, 600)
                self.assertEqual(len(result["shelves"]), 2)
                self.assertEqual(result["shelves"][1]["occupancy_percent"], percent)
                self.assertEqual(result["shelves"][1]["low_stock_candidate"], candidate)

    def test_gap_far_above_populated_shelves_is_excluded(self):
        def region(y):
            return {"left": 20, "right": 980, "top": y - 20, "bottom": y + 20}

        anchors = [{"id": i, "region": region(y), "detections": 8, "occupancy_percent": 90}
                   for i, y in enumerate((190, 250, 310), 1)]
        gaps = [{"region": region(y), "occupancy_percent": None, "low_stock_candidate": True}
                for y in (45, 105)]
        result = reconcile_occupancy({"shelves": anchors, "occupancy_percent": 90}, gaps, 30)
        candidates = [shelf for shelf in result["shelves"] if shelf["low_stock_candidate"]]
        self.assertEqual([shelf["region"] for shelf in candidates], [region(105)])

    def test_first_shelf_can_reach_the_rack_at_its_lower_end(self):
        anchors = [{"id": i, "region": {"left": 20, "right": 980, "top": y - 20, "bottom": y + 20},
                    "occupancy_percent": 90, "detections": 8}
                   for i, y in enumerate((270, 330, 390), 1)]
        outline = [(150, 120), (900, 30), (900, 110), (150, 185)]
        candidate = {"region": {"left": 150, "right": 900, "top": 30, "bottom": 185},
                     "outline": outline, "partial_frontage": True,
                     "occupancy_percent": None, "low_stock_candidate": True}
        result = reconcile_occupancy({"shelves": anchors, "occupancy_percent": 90}, [candidate], 30)
        self.assertTrue(result["shelves"][0]["low_stock_candidate"])


if __name__ == "__main__":
    unittest.main()
