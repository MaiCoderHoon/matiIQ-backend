"""Fits the Crop Doctor's confidence to how often each model is really right.

Needs photos whose disease is known, one folder per answer:

    photos/riceBlast/*.jpg  photos/brownSpot/*.jpg  photos/bacterialLeafBlight/*.jpg
    photos/healthy/*.jpg    photos/unknown/*.jpg   (not rice, blurred, other diseases)

The folder names of the public rice leaf datasets work too ("Blast", "Brown
spot", "Bacterial leaf blight", "Healthy", anything else counts as unknown).
Use photos taken in the field, like a farmer's, not only lab ones. About 50 per
folder is enough for one number.

Run from backend/, with the model's key in .env:

    python -m scripts.calibrate_diagnosis photos --provider gemini
    python -m scripts.calibrate_diagnosis photos --provider groq

Each answer is saved in photos/answers-<provider>.jsonl as it comes, so a run
that stops (a quota, a lost connection) carries on where it left off, and a
rerun costs no API calls. It prints the error before and after, and the line
to put in .env and on Render.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

from app.services.calibration import (
    LABELS,
    Sample,
    expected_calibration_error,
    fit_temperature,
    negative_log_likelihood,
    read_answer,
)

_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

# Folder names of public datasets, lower case with spaces and _ removed.
_ALIASES = {
    "riceblast": "riceBlast",
    "blast": "riceBlast",
    "leafblast": "riceBlast",
    "brownspot": "brownSpot",
    "bacterialleafblight": "bacterialLeafBlight",
    "bacterialblight": "bacterialLeafBlight",
    "blight": "bacterialLeafBlight",
    "healthy": "healthy",
}


def label_for_folder(name: str) -> str:
    """The answer a folder's photos should get. A disease the API does not
    know, such as leaf smut, should be "unknown"."""
    key = name.lower().replace(" ", "").replace("_", "").replace("-", "")
    return _ALIASES.get(key, "unknown")


def find_photos(root: Path) -> list[tuple[Path, str]]:
    """Every photo under [root], with its true label, in a fixed order."""
    photos = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        label = label_for_folder(folder.name)
        for photo in sorted(folder.rglob("*")):
            if photo.suffix.lower() in _IMAGE_TYPES:
                photos.append((photo, label))
    return photos


def report(samples: list[Sample]) -> dict[str, Any]:
    """The fitted temperature and how much it helps."""
    temperature = fit_temperature(samples)
    hits = sum(1 for s in samples if read_answer(s.answer, temperature).label == s.truth)
    return {
        "photos": len(samples),
        "accuracy": hits / len(samples),
        "temperature": temperature,
        "ece_before": expected_calibration_error(samples, 1.0),
        "ece_after": expected_calibration_error(samples, temperature),
        "nll_before": negative_log_likelihood(samples, 1.0),
        "nll_after": negative_log_likelihood(samples, temperature),
    }


def _load_saved(path: Path) -> dict[str, dict[str, Any]]:
    saved = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                saved[row["photo"]] = row
    return saved


async def _ask(provider: str, photo: Path) -> dict[str, Any]:
    from app.routers import diagnose

    call = diagnose.diagnose_with_gemini if provider == "gemini" else diagnose.diagnose_with_groq
    return await call(photo.read_bytes(), _IMAGE_TYPES[photo.suffix.lower()])


async def collect(root: Path, provider: str, delay: float) -> list[Sample]:
    """Asks the model about every photo not answered before."""
    answers_file = root / f"answers-{provider}.jsonl"
    saved = _load_saved(answers_file)
    samples = []
    photos = find_photos(root)
    with answers_file.open("a", encoding="utf-8") as out:
        for n, (photo, label) in enumerate(photos, 1):
            key = str(photo.relative_to(root))
            if key not in saved:
                try:
                    answer = await _ask(provider, photo)
                except Exception as exc:  # noqa: BLE001 - one bad photo must not end the run
                    print(f"[{n}/{len(photos)}] {key}: failed ({type(exc).__name__}), skipped")
                    continue
                saved[key] = {"photo": key, "truth": label, "answer": answer}
                out.write(json.dumps(saved[key], ensure_ascii=False) + "\n")
                out.flush()
                print(f"[{n}/{len(photos)}] {key}: {label}")
                time.sleep(delay)
            samples.append(Sample(label, saved[key]["answer"]))
    return samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("photos", type=Path)
    parser.add_argument("--provider", choices=["gemini", "groq"], required=True)
    parser.add_argument("--delay", type=float, default=4.0, help="seconds between calls (free tier limits)")
    args = parser.parse_args()
    if not args.photos.is_dir():
        sys.exit(f"{args.photos} is not a folder")

    samples = asyncio.run(collect(args.photos, args.provider, args.delay))
    if not samples:
        sys.exit("no answers: check the folder names and the API key")
    counts = {label: sum(1 for s in samples if s.truth == label) for label in LABELS}
    result = report(samples)
    print()
    print(f"photos per answer: {counts}")
    print(f"right answers:     {result['accuracy']:.0%}")
    print(f"calibration error: {result['ece_before']:.3f} before, {result['ece_after']:.3f} after")
    print()
    print("Put this in backend/.env and in the Render environment:")
    print(f"DIAGNOSIS_TEMPERATURE_{args.provider.upper()}={result['temperature']}")


if __name__ == "__main__":
    main()
