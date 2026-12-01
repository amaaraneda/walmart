import base64
import unittest
from io import BytesIO
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend import app as app_module
from backend.coverage import Box
from backend.shelf_rails import Rail, RailBand


class FakeDetector:
    ready = True
    metadata = {}

    def predict(self, image):
        return [Box(0, 0, image.width * 0.2, image.height, 0.9)]


class UntrainedDetector:
    ready = False


class FrontDetector:
    ready = True
    metadata = {}

    def predict(self, image):
        width, height = image.size
        boxes = [Box(x * width / 1000, .1 * height, (x + 80) * width / 1000,
                     .36 * height, .9) for x in (0, 90, 180, 270, 360, 450, 540, 630, 720, 810, 920)]
        boxes += [Box(x * width / 1000, .56 * height, (x + 40) * width / 1000,
                      .8 * height, .9) for x in (50, 110, 170)]
        return boxes


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app_module.app)
        image = Image.new("RGB", (100, 100), "white")
        buffer = BytesIO()
        image.save(buffer, format="JPEG")
        self.image = buffer.getvalue()

    def test_missing_checkpoint_is_explicit(self):
        with patch.object(app_module, "companion_detector", UntrainedDetector()):
            response = self.client.post("/api/analyze", files={"image": ("test.jpg", self.image, "image/jpeg")})
        self.assertEqual(response.status_code, 503)

    def test_health_lists_both_models(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual({item["id"] for item in response.json()["models"]}, {"principal", "companero"})
        self.assertEqual(response.json()["models"][0]["id"], "companero")
        self.assertEqual(response.json()["models"][0]["label"], "Detector de productos · Principal")
        self.assertEqual(response.json()["models"][1]["label"], "Detector de productos · Comparativo (YOLO26n)")
        self.assertEqual(response.json()["model_preparation"], {"state": "deferred"})

    def test_model_preparation_runs_in_background_and_preserves_health_access(self):
        started, release = Event(), Event()
        models = [FakeDetector(), FakeDetector(), FakeDetector()]

        def prepare(_detector):
            started.set()
            if not release.wait(timeout=5):
                raise RuntimeError("La aplicación no respondió durante la preparación")

        candidate = app_module.create_app(prepare_models=True)
        with patch.object(app_module, "companion_detector", models[0]), \
             patch.object(app_module, "void_candidate_detector", models[1]), \
             patch.object(app_module, "detector", models[2]), \
             patch.object(app_module, "_prepare_detector", side_effect=prepare) as preparation:
            with TestClient(candidate) as client:
                try:
                    self.assertTrue(started.wait(timeout=5))
                    self.assertEqual(client.get("/api/health").json()["model_preparation"], {"state": "preparing"})
                finally:
                    release.set()
        self.assertEqual([call.args[0] for call in preparation.call_args_list], models)
        self.assertEqual(candidate.state.model_preparation["state"], "ready")

    def test_companion_is_default(self):
        with patch.object(app_module, "companion_detector", FakeDetector()):
            response = self.client.post("/api/analyze", files={"image": ("test.jpg", self.image, "image/jpeg")})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["model_id"], "companero")

    def test_void_candidates_are_explicit_and_never_trigger_alert(self):
        with patch.object(app_module, "companion_detector", FakeDetector()), patch.object(app_module, "void_candidate_detector", FakeDetector()):
            response = self.client.post("/api/analyze", data={"include_void_candidates": "true"},
                                        files={"image": ("test.jpg", self.image, "image/jpeg")})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["void_candidate_requested"])
        self.assertEqual(payload["void_candidate_detections"], 1)
        self.assertIsNone(payload["occupancy_percent"])
        self.assertIsNone(payload["low_stock_alert"])

    def test_requested_void_candidate_must_exist(self):
        with patch.object(app_module, "companion_detector", FakeDetector()), patch.object(app_module, "void_candidate_detector", UntrainedDetector()):
            response = self.client.post("/api/analyze", data={"include_void_candidates": "true"},
                                        files={"image": ("test.jpg", self.image, "image/jpeg")})
        self.assertEqual(response.status_code, 503)

    def test_companion_model_can_be_selected(self):
        with patch.object(app_module, "companion_detector", FakeDetector()):
            response = self.client.post("/api/analyze", data={"model_id": "companero"}, files={"image": ("test.jpg", self.image, "image/jpeg")})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["model_id"], "companero")
        self.assertEqual(response.json()["detections"], 1)
        self.assertIsNone(response.json()["occupancy_percent"])

    def test_unknown_model_is_rejected(self):
        response = self.client.post("/api/analyze", data={"model_id": "otro"}, files={"image": ("test.jpg", self.image, "image/jpeg")})
        self.assertEqual(response.status_code, 422)

    def test_product_detections_do_not_invent_empty_stock(self):
        image = Image.new("RGB", (800, 400), "white")
        draw = ImageDraw.Draw(image)
        boxes = []
        for top, bottom in ((70, 180), (240, 350)):
            for x in (80, 120, 160, 200):
                draw.rectangle((x, top, x + 22, bottom - 5), fill="blue")
                boxes.append(Box(x, top, x + 22, bottom - 5, .9))
            draw.rectangle((50, bottom, 750, bottom + 4), fill="black")
        buffer = BytesIO()
        image.save(buffer, format="JPEG")
        with patch.object(app_module, "companion_detector", FakeDetector()), patch.object(FakeDetector, "predict", return_value=boxes):
            response = self.client.post("/api/analyze", files={"image": ("test.jpg", buffer.getvalue(), "image/jpeg")})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["detections"], len(boxes))
        self.assertEqual(payload["visible_detections"], len(boxes))
        self.assertEqual(payload["high_confidence_detections"], len(boxes))
        self.assertEqual(len(payload["product_detections"]), len(boxes))
        self.assertIsNone(payload["occupancy_percent"])
        self.assertIsNone(payload["low_stock_alert"])
        self.assertFalse(payload["threshold_applied"])
        self.assertEqual(payload["empty_regions"], [])
        self.assertTrue(base64.b64decode(payload["annotated_image"].split(",", 1)[1]))

    def test_zero_detections_does_not_claim_empty_shelf(self):
        with patch.object(app_module, "companion_detector", FakeDetector()), patch.object(FakeDetector, "predict", return_value=[]):
            response = self.client.post("/api/analyze", files={"image": ("test.jpg", self.image, "image/jpeg")})
        payload = response.json()
        self.assertTrue(payload["review_required"])
        self.assertIsNone(payload["occupancy_percent"])
        self.assertIsNone(payload["low_stock_alert"])
        self.assertEqual(payload["empty_regions"], [])

    def test_low_projection_without_gap_is_unconfirmed(self):
        image = Image.new("RGB", (1000, 500), "white")
        buffer = BytesIO()
        image.save(buffer, format="JPEG")
        with patch.object(app_module, "companion_detector", FrontDetector()):
            response = self.client.post("/api/analyze", files={"image": ("front.jpg", buffer.getvalue(), "image/jpeg")})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIsInstance(payload["occupancy_percent"], float)
        self.assertEqual(len(payload["shelves"]), 2)
        self.assertFalse(payload["low_stock_candidate"])
        self.assertIsNone(payload["shelves"][1]["occupancy_percent"])
        self.assertIsNone(payload["shelves"][1]["low_stock_candidate"])
        self.assertIsNone(payload["replenishment_preview"])
        self.assertIsNone(payload["low_stock_alert"])
        self.assertFalse(payload["threshold_applied"])

    def test_replenishment_preview_requires_stock_below_the_exact_threshold(self):
        band = RailBand(Rail(10, 90, 30, 0), Rail(10, 90, 70, 0), 50)
        for occupancy, reference in ((25, 30), (30, 30), (35, 30), (25, 40)):
            with self.subTest(occupancy=occupancy, reference=reference):
                half_gap = (100 - occupancy) * .4
                with patch.object(app_module, "find_rail_bands", return_value=[band]), \
                     patch.object(app_module, "companion_detector", FakeDetector()) as products, \
                     patch.object(app_module, "void_candidate_detector", FakeDetector()) as gaps, \
                     patch.object(products, "predict", return_value=[]), \
                     patch.object(gaps, "predict", return_value=[Box(50 - half_gap, 35, 50 + half_gap, 65, .9)]):
                    response = self.client.post("/api/analyze", data={"threshold": reference},
                        files={"image": ("control.jpg", self.image, "image/jpeg")})
                self.assertEqual(response.status_code, 200)
                payload = response.json()
                if (occupancy, reference) == (25, 30):
                    self.assertEqual(payload["replenishment_preview"], {
                        "mode": "simulation", "recipient_role": "Reponedor", "threshold_percent": 30,
                        "levels": [{"id": 1, "occupancy_upper_bound_percent": 25.0}],
                    })
                else:
                    self.assertIsNone(payload["replenishment_preview"])
                self.assertIsNone(payload["low_stock_alert"])
                self.assertFalse(payload["threshold_applied"])

    def test_reports_broad_gap_on_sparse_level_with_visible_rails(self):
        image = Image.new("RGB", (1000, 600), "#aaa")
        draw = ImageDraw.Draw(image)
        for y in (130, 240, 350):
            draw.rectangle((40, y, 960, y + 4), fill="black")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        box = Box(925, 265, 945, 334, .8)
        another_box = Box(58, 265, 76, 334, .8)
        gap = Box(88, 254, 912, 338, .8)
        for sparse_products in ([], [box], [box, another_box]):
            with self.subTest(product_count=len(sparse_products)):
                with patch.object(app_module, "companion_detector", FakeDetector()) as product_detector, \
                     patch.object(app_module, "void_candidate_detector", FakeDetector()) as gap_detector, \
                     patch.object(product_detector, "predict", return_value=sparse_products), \
                     patch.object(gap_detector, "predict", return_value=[gap]):
                    response = self.client.post("/api/analyze",
                        files={"image": ("sparse.png", buffer.getvalue(), "image/png")})
                self.assertEqual(response.status_code, 200)
                payload = response.json()
                self.assertEqual(len(payload["shelves"]), 1)
                shelf = payload["shelves"][0]
                self.assertEqual(shelf["detections"], len(sparse_products))
                self.assertLess(shelf["occupancy_upper_bound_percent"], 30)
                self.assertIsNone(shelf["occupancy_percent"])
                self.assertTrue(payload["low_stock_candidate"])
                self.assertFalse(payload["void_candidate_requested"])
                self.assertIsNone(payload["low_stock_alert"])

    def test_validation_app_rectifies_extra_bands_without_changing_the_standard_app(self):
        band = RailBand(Rail(10, 90, 10, 0), Rail(10, 90, 26, .2), 50, local_module=True)
        candidate = app_module.create_app(experimental_frontage=lambda _image: [band])
        gap = Box(10 + 80 * (.10 / 24) / (.90 / 8 + .10 / 24), 10.7,
                  10 + 80 * (.85 / 24) / (.15 / 8 + .85 / 24), 24.7, .9)
        with patch.object(app_module, "find_rail_bands", return_value=[]), \
             patch.object(app_module, "companion_detector", FakeDetector()) as products, \
             patch.object(app_module, "void_candidate_detector", FakeDetector()) as gaps, \
             patch.object(products, "predict", return_value=[]), \
             patch.object(gaps, "predict", return_value=[gap]), TestClient(candidate) as reviewer:
            standard = self.client.post("/api/analyze", files={"image": ("test.jpg", self.image, "image/jpeg")}).json()
            experimental = reviewer.post("/api/analyze", files={"image": ("test.jpg", self.image, "image/jpeg")}).json()
        self.assertEqual(standard["frontage_mode"], "standard")
        self.assertFalse(standard["low_stock_candidate"])
        self.assertEqual(experimental["frontage_mode"], "perspective_validation")
        self.assertEqual(experimental["shelves"][0]["occupancy_upper_bound_percent"], 25)
        self.assertTrue(experimental["shelves"][0]["module_frontage"])
        self.assertIsNone(experimental["low_stock_alert"])

    def test_medium_confidence_product_is_visible(self):
        predictions = [Box(10, 10, 35, 60, .3), Box(50, 10, 75, 60, .8)]
        with patch.object(app_module, "companion_detector", FakeDetector()), patch.object(FakeDetector, "predict", return_value=predictions):
            response = self.client.post("/api/analyze", files={"image": ("test.jpg", self.image, "image/jpeg")})
        payload = response.json()
        self.assertEqual(payload["visible_detections"], 2)
        self.assertEqual(payload["high_confidence_detections"], 1)

    def test_shelf_structure_is_independent_of_product_and_gap_boxes(self):
        image = Image.new("RGB", (1000, 640), "#263139")
        draw = ImageDraw.Draw(image)
        for y in (105, 205, 305, 405):
            draw.line((75, y, 920, 230 + (y - 105) * .4), fill="#ece8de", width=7)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        with patch.object(app_module, "companion_detector", FakeDetector()), \
             patch.object(FakeDetector, "predict", return_value=[]), \
             patch.object(app_module, "void_candidate_detector", UntrainedDetector()):
            response = self.client.post("/api/analyze", files={"image": ("empty.png", buffer.getvalue(), "image/png")})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["structural_shelves"]), 3)
        self.assertEqual(payload["shelves"], [])
        self.assertIsNone(payload["occupancy_percent"])
        self.assertIsNone(payload["low_stock_alert"])
        self.assertFalse(payload["low_stock_candidate"])

    def test_bad_threshold_rejected(self):
        with patch.object(app_module, "companion_detector", FakeDetector()):
            response = self.client.post("/api/analyze", data={"threshold": "120"}, files={"image": ("test.jpg", self.image, "image/jpeg")})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
