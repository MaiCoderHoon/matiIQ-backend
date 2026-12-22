import random

import pytest

from app.services.calibration import (
    LABELS,
    Sample,
    calibrate,
    expected_calibration_error,
    fit_temperature,
    read_answer,
    scores_from_answer,
)


def test_calibrated_probabilities_add_up_to_one() -> None:
    probabilities = scores_from_answer({"scores": {"riceBlast": 0.7, "brownSpot": 0.3}})
    for temperature in (0.5, 1.0, 1.25, 3.0):
        assert sum(calibrate(probabilities, temperature).values()) == pytest.approx(1)


def test_temperature_one_without_smoothing_changes_nothing() -> None:
    probabilities = scores_from_answer({"scores": {"riceBlast": 0.7, "brownSpot": 0.3}})
    assert calibrate(probabilities, 1.0, smoothing=0) == pytest.approx(probabilities)


def test_no_answer_is_ever_certain() -> None:
    reading = read_answer({"scores": {"healthy": 1}}, 1.0)
    assert reading.label == "healthy"
    assert reading.confidence < 1


def test_a_higher_temperature_is_less_sure() -> None:
    answer = {"scores": {"healthy": 0.9, "unknown": 0.1}}
    assert read_answer(answer, 2.0).confidence < read_answer(answer, 1.0).confidence


@pytest.mark.parametrize(
    "answer",
    [{}, {"scores": {}}, {"scores": {"riceBlast": -1}}, {"scores": "riceBlast"},
     {"disease": "riceBlast", "confidence": 2}, {"disease": True, "confidence": 0.9}],
)
def test_an_unreadable_answer_is_unknown_with_no_confidence(answer) -> None:
    assert (read_answer(answer, 1.25).label, read_answer(answer, 1.25).confidence) == ("unknown", 0.0)


def _overconfident_model(accuracy: float, said: float, n: int = 400) -> list[Sample]:
    """A model that always claims [said] but is right [accuracy] of the time."""
    rng = random.Random(7)
    samples = []
    for _ in range(n):
        truth = rng.choice(LABELS)
        guess = truth if rng.random() < accuracy else rng.choice([x for x in LABELS if x != truth])
        samples.append(Sample(truth, {"disease": guess, "confidence": said}))
    return samples


def test_fitting_tones_down_an_overconfident_model() -> None:
    samples = _overconfident_model(accuracy=0.7, said=0.97)
    temperature = fit_temperature(samples)
    assert temperature > 1.5
    before = expected_calibration_error(samples, 1.0)
    after = expected_calibration_error(samples, temperature)
    assert after < before / 3
    assert read_answer({"disease": "healthy", "confidence": 0.97}, temperature).confidence == pytest.approx(0.7, abs=0.06)


def test_fitting_leaves_an_honest_model_about_alone() -> None:
    samples = _overconfident_model(accuracy=0.8, said=0.8)
    assert fit_temperature(samples) == pytest.approx(1.0, abs=0.2)


def test_fitting_needs_samples() -> None:
    with pytest.raises(ValueError):
        fit_temperature([])


def test_dataset_folder_names_map_to_answers(tmp_path) -> None:
    from scripts.calibrate_diagnosis import find_photos, label_for_folder

    assert [label_for_folder(n) for n in ("Blast", "Brown spot", "Bacterial leaf blight", "Healthy", "Leaf smut", "riceBlast")] == [
        "riceBlast", "brownSpot", "bacterialLeafBlight", "healthy", "unknown", "riceBlast",
    ]
    (tmp_path / "Brown spot").mkdir()
    (tmp_path / "Brown spot" / "a.JPG").write_bytes(b"x")
    (tmp_path / "Brown spot" / "notes.txt").write_text("x")
    assert [(p.name, label) for p, label in find_photos(tmp_path)] == [("a.JPG", "brownSpot")]


def test_the_report_finds_the_temperature() -> None:
    from scripts.calibrate_diagnosis import report

    result = report(_overconfident_model(accuracy=0.7, said=0.97))
    assert result["temperature"] > 1.5
    assert result["ece_after"] < result["ece_before"]
    assert result["nll_after"] < result["nll_before"]
