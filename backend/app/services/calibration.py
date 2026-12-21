"""Turns a vision model's answer about a leaf into a calibrated confidence.

A model's own "I am 95% sure" is not a probability: vision language models are
known to say high numbers whether or not they are right. So the model is asked
for a score for every possible answer, and those scores are then:

1. made into a probability distribution (no negatives, summing to 1),
2. smoothed a little towards "no idea", so no answer is ever certain, and
3. temperature scaled: p_i is raised to the power 1/T and renormalised. T above
   1 pulls the distribution towards even, which is the usual fix for an
   over-confident classifier (Guo et al., "On Calibration of Modern Neural
   Networks", 2017).

T is fitted per model on photos whose disease is known, by
scripts/calibrate_diagnosis.py, which also reports the expected calibration
error before and after. Until it is fitted, the default T is a cautious prior,
not a measurement.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# Every answer the model may give. "unknown" covers a photo that is not a rice
# leaf, is not clear, or shows something else.
LABELS = ("riceBlast", "brownSpot", "bacterialLeafBlight", "healthy", "unknown")

# Share of the probability spread evenly over every label before scaling.
SMOOTHING = 0.05

# Photo quality the model reports. A poor photo can never reach the confidence
# that shows a disease: the farmer is asked to take it again instead.
POOR_PHOTO_CAP = 0.55


def scores_from_answer(raw: Mapping[str, Any]) -> dict[str, float] | None:
    """The model's scores as a probability distribution over [LABELS], or None
    when the answer has nothing usable.

    Reads {"scores": {label: number}}. An older style answer,
    {"disease": label, "confidence": number}, is read as that label with that
    share and the rest spread over the others."""
    scores = raw.get("scores")
    if isinstance(scores, Mapping):
        # Only the ratios count, so scores out of 100 work as well as out of 1.
        values = {label: _non_negative(scores.get(label)) for label in LABELS}
    else:
        disease, confidence = raw.get("disease"), _probability(raw.get("confidence"))
        if not isinstance(disease, str) or disease not in LABELS or confidence <= 0:
            return None
        rest = (1 - confidence) / (len(LABELS) - 1)
        values = {label: confidence if label == disease else rest for label in LABELS}
    total = sum(values.values())
    if total <= 0:
        return None
    return {label: value / total for label, value in values.items()}


def calibrate(
    probabilities: Mapping[str, float],
    temperature: float,
    smoothing: float = SMOOTHING,
) -> dict[str, float]:
    """[probabilities] smoothed, then temperature scaled. Sums to 1."""
    temperature = temperature if math.isfinite(temperature) and temperature > 0 else 1.0
    even = 1 / len(LABELS)
    smoothed = {
        label: (1 - smoothing) * probabilities.get(label, 0.0) + smoothing * even
        for label in LABELS
    }
    # In logs, so a large T or a tiny p cannot underflow to zero.
    logs = {label: math.log(max(p, 1e-12)) / temperature for label, p in smoothed.items()}
    top = max(logs.values())
    weights = {label: math.exp(value - top) for label, value in logs.items()}
    total = sum(weights.values())
    return {label: weight / total for label, weight in weights.items()}


@dataclass(frozen=True)
class Reading:
    """The calibrated answer: the most likely label and its probability."""

    label: str
    confidence: float


def read_answer(raw: Mapping[str, Any], temperature: float) -> Reading:
    """The calibrated label and confidence for one model answer. Anything that
    cannot be read is "unknown" with no confidence."""
    probabilities = scores_from_answer(raw)
    if probabilities is None:
        return Reading("unknown", 0.0)
    calibrated = calibrate(probabilities, temperature)
    label = max(LABELS, key=lambda name: (calibrated[name], name == "unknown"))
    confidence = calibrated[label]
    quality = raw.get("photoQuality")
    if quality == "notLeaf":
        return Reading("unknown", confidence if label == "unknown" else 0.0)
    if quality == "poor" and label != "unknown":
        confidence = min(confidence, POOR_PHOTO_CAP)
    return Reading(label, round(confidence, 3))


# Fitting -------------------------------------------------------------------


@dataclass(frozen=True)
class Sample:
    """One photo whose true label is known, with the model's raw answer."""

    truth: str
    answer: Mapping[str, Any]


def negative_log_likelihood(samples: Sequence[Sample], temperature: float) -> float:
    """Mean -log p(true label): what temperature scaling minimises."""
    total = 0.0
    for sample in samples:
        probabilities = scores_from_answer(sample.answer)
        if probabilities is None:
            probabilities = {label: 1 / len(LABELS) for label in LABELS}
        total -= math.log(calibrate(probabilities, temperature)[sample.truth])
    return total / len(samples)


def fit_temperature(
    samples: Sequence[Sample],
    candidates: Iterable[float] | None = None,
) -> float:
    """The temperature from [candidates] with the lowest negative log
    likelihood. A grid is enough for one number and never diverges."""
    if not samples:
        raise ValueError("no samples to fit on")
    grid = list(candidates) if candidates is not None else [i / 20 for i in range(5, 101)]
    return min(grid, key=lambda t: (negative_log_likelihood(samples, t), abs(t - 1)))


def expected_calibration_error(
    samples: Sequence[Sample], temperature: float, bins: int = 10
) -> float:
    """How far the stated confidence is from the real hit rate, weighted by how
    many answers fall in each confidence band. 0 is perfect."""
    if not samples:
        return 0.0
    buckets: list[list[tuple[float, bool]]] = [[] for _ in range(bins)]
    for sample in samples:
        reading = read_answer(sample.answer, temperature)
        index = min(int(reading.confidence * bins), bins - 1)
        buckets[index].append((reading.confidence, reading.label == sample.truth))
    error = 0.0
    for bucket in buckets:
        if bucket:
            stated = sum(c for c, _ in bucket) / len(bucket)
            hit_rate = sum(1 for _, hit in bucket if hit) / len(bucket)
            error += len(bucket) / len(samples) * abs(stated - hit_rate)
    return error


def _non_negative(value: Any) -> float:
    """A finite number of 0 or more, or 0 for anything else."""
    if isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and number >= 0 else 0.0


def _probability(value: Any) -> float:
    """A number from 0 to 1, or 0 for anything else."""
    number = _non_negative(value)
    return number if number <= 1 else 0.0
