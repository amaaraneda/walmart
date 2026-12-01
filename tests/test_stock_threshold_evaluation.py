import json

import pytest
from PIL import Image

from backend.evaluate_stock_threshold import compare_shelves, summarize_labeled
from backend.validate_stock_annotations import (
    build_test_reservation,
    measure_shelf,
    validate_controlled_threshold,
    validate_dataset,
    verify_test_reservation,
)


def test_unrecognized_low_shelf_counts_against_recall():
    references = [
        {"shelf_id": "low", "roi": [[0, 0], [99, 0], [99, 39], [0, 39]],
         "occupancy_percent": 20, "low_stock_alert": True},
        {"shelf_id": "full", "roi": [[0, 50], [99, 50], [99, 89], [0, 89]],
         "occupancy_percent": 100, "low_stock_alert": False},
        {"shelf_id": "blocked", "excluded": "occluded"},
    ]
    predictions = [
        {"id": 3, "region": {"left": 0, "right": 100, "top": 50, "bottom": 90},
         "occupancy_percent": 93, "low_stock_candidate": False},
        {"id": 4, "region": {"left": 0, "right": 100, "top": 100, "bottom": 140},
         "occupancy_percent": 15, "low_stock_candidate": True},
    ]
    levels, unmatched = compare_shelves(references, predictions)
    summary = summarize_labeled([{"reference_levels": levels, "unmatched_predictions": unmatched,
                                  "excluded_levels": [references[-1]]}])
    assert summary["pairing_coverage"] == 0.5
    assert summary["mae_matched_pp"] == 7
    assert summary["outcomes"]["omitted_positive"] == 1
    assert summary["outcomes"]["tn"] == 1
    assert summary["recall_all_reference_positives"] == 0
    assert summary["precision_paired_candidates"] is None
    assert summary["unmatched_candidates"] == 1


def test_exactly_30_is_negative_in_reference():
    roi = [[0, 0], [99, 0], [99, 19], [0, 19]]
    for occupied in (29, 30, 31):
        gap = [[occupied, 0], [99, 0], [99, 19], [occupied, 19]]
        result = measure_shelf({"roi": roi, "gaps": [gap]}, 100, 20)
        assert result["occupancy_percent"] == occupied
        assert result["low_stock_alert"] == (occupied == 29)


@pytest.mark.parametrize(("occupied", "expected_alert", "outcome"), [
    (250, True, "tp"), (299, True, "tp"), (300, False, "fp"),
    (301, False, "fp"), (350, False, "fp"),
])
def test_physical_reference_controls_classification_even_when_pixels_disagree(occupied, expected_alert, outcome):
    roi = [[0, 0], [99, 0], [99, 19], [0, 19]]
    gap = [[29, 0], [99, 0], [99, 19], [29, 19]]
    measure = measure_shelf({"roi": roi, "gaps": [gap], "measured_frontage": {
        "usable_mm": 1000, "occupied_mm": occupied,
    }}, 100, 20)

    assert measure["occupancy_percent"] == occupied / 10
    assert measure["image_occupancy_percent"] == 29
    assert measure["low_stock_alert"] is expected_alert
    levels, _ = compare_shelves([{"shelf_id": "nivel", "roi": roi, **measure}], [{
        "id": 1, "region": {"left": 0, "right": 100, "top": 0, "bottom": 20},
        "occupancy_percent": 29, "low_stock_candidate": True,
    }])
    assert levels[0]["outcome"] == outcome
    assert levels[0]["reference_source"] == "measured_frontage"
    assert levels[0]["image_reference_percent"] == 29


@pytest.mark.parametrize("measurement", [None, {}, {"usable_mm": 0, "occupied_mm": 0},
    {"usable_mm": 100, "occupied_mm": 101}, {"usable_mm": 100, "occupied_mm": True},
])
def test_invalid_physical_measurement_is_rejected(measurement):
    roi = [[0, 0], [99, 0], [99, 19], [0, 19]]
    with pytest.raises(ValueError, match="medición|measured_frontage"):
        measure_shelf({"roi": roi, "gaps": [], "measured_frontage": measurement}, 100, 20)


def test_gap_bound_counts_for_alert_metrics_without_polluting_mae():
    references = [{"shelf_id": "low", "roi": [[0, 0], [99, 0], [99, 39], [0, 39]],
                   "occupancy_percent": 12, "low_stock_alert": True}]
    predictions = [{"id": 1, "region": {"left": 0, "right": 100, "top": 0, "bottom": 40},
                    "occupancy_percent": None, "occupancy_upper_bound_percent": 20, "low_stock_candidate": True}]
    levels, unmatched = compare_shelves(references, predictions)
    summary = summarize_labeled([{"reference_levels": levels, "unmatched_predictions": unmatched,
                                  "excluded_levels": []}])
    assert summary["matched_levels"] == 1
    assert summary["decision_coverage"] == 1
    assert summary["recall_all_reference_positives"] == 1
    assert summary["mae_matched_pp"] is None


def test_outline_matching_keeps_parallel_shelf_fronts_separate():
    shelf = {"shelf_id": "nivel", "roi": [[0, 15], [120, 90], [120, 104], [0, 29]],
             "occupancy_percent": 20, "low_stock_alert": True}
    different_level = {"id": 2, "region": {"left": 0, "top": 39, "right": 120, "bottom": 128},
                       "outline": [[0, 39], [120, 114], [120, 128], [0, 53]],
                       "occupancy_percent": None, "low_stock_candidate": True}
    same_level = {**different_level, "id": 1, "outline": shelf["roi"],
                  "region": {"left": 0, "top": 15, "right": 120, "bottom": 104}}

    rectangular, _ = compare_shelves([shelf], [different_level])
    assert rectangular[0]["outcome"] == "tp"
    outlined, unmatched = compare_shelves([shelf], [different_level], geometry="outlines")
    assert outlined[0]["outcome"] == "omitted_positive"
    assert unmatched == [different_level]
    outlined, unmatched = compare_shelves([shelf], [different_level, same_level], geometry="outlines")
    assert outlined[0]["predicted_shelf_id"] == 1
    assert outlined[0]["match_iou"] == 1
    assert unmatched == [different_level]


def test_controlled_threshold_requires_two_reviewed_test_scenes_at_the_exact_limit():
    roi = [[0, 0], [99, 0], [99, 19], [0, 19]]
    records = []
    for scene in ("módulo-1", "módulo-2"):
        for occupied in (2500, 3000, 3500):
            shelf = measure_shelf({"roi": roi, "gaps": [],
                                   "measured_frontage": {"usable_mm": 10000, "occupied_mm": occupied}}, 100, 20)
            records.append({"image": f"{scene}-{occupied}.jpg", "scene_id": scene, "split": "test",
                            "review_status": "reviewed", "shelves": [{"shelf_id": "nivel", **shelf}]})

    controls = validate_controlled_threshold(records)
    assert set(controls) == {"módulo-1", "módulo-2"}
    assert [trial["percent"] for trial in controls["módulo-2"]["trials"]] == [25.0, 30.0, 35.0]

    exact_trial = records[4]
    exact_trial["review_status"] = "draft"
    with pytest.raises(ValueError, match="1 de 2"):
        validate_controlled_threshold(records)

    exact_trial["review_status"] = "reviewed"
    exact_trial["shelves"][0]["measured_frontage"]["occupied_mm"] = 2999
    with pytest.raises(ValueError, match="1 de 2"):
        validate_controlled_threshold(records)


def test_test_reservation_tracks_both_photos_and_annotations(tmp_path):
    images, annotations = tmp_path / "images", tmp_path / "annotations"
    images.mkdir()
    annotations.mkdir()
    for name, color, split in (("a", "red", "test"), ("b", "green", "test"), ("c", "blue", "train")):
        Image.new("RGB", (100, 80), color).save(images / f"{name}.png")
        record = {
            "version": 1, "image": f"{name}.png", "width": 100, "height": 80,
            "scene_id": "module-1" if split == "test" else "training-scene",
            "split": split, "review_status": "reviewed",
            "shelves": [{"id": "level1", "visibility": "clear",
                         "roi": [[5, 5], [94, 5], [94, 60], [5, 60]], "gaps": []}],
        }
        (annotations / f"{name}.json").write_text(json.dumps(record), encoding="utf8")

    manifest = build_test_reservation(validate_dataset(tmp_path, fingerprint=True))
    assert [(item["scene_id"], item["image"]) for item in manifest["images"]] == [
        ("module-1", "a.png"), ("module-1", "b.png"),
    ]
    output = tmp_path / "reservation.json"
    output.write_text(json.dumps(manifest), encoding="utf8")
    assert len(verify_test_reservation(output, validate_dataset(tmp_path, fingerprint=True))) == 64

    label = annotations / "b.json"
    original = label.read_bytes()
    label.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="reserva de test no coincide"):
        verify_test_reservation(output, validate_dataset(tmp_path, fingerprint=True))
    label.write_bytes(original)

    Image.new("RGB", (100, 80), "yellow").save(images / "a.png")
    with pytest.raises(ValueError, match="reserva de test no coincide"):
        verify_test_reservation(output, validate_dataset(tmp_path, fingerprint=True))
