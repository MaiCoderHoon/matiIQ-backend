"""How the app's hold or sell advice would have done on real past prices.

Run from backend/:  python -m scripts.advice_report

For each day a mandi reported, the advice is worked out from the prices up to
that day only, then compared with the next price 7 to 10 days later. The rule's
10% limits were chosen on these same prices, so this is not an unseen test.
Storage cost and spoilage are not counted.
"""

import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

from app.services.market import sell_verdict

DATA = Path(__file__).resolve().parents[2] / "data"
Outcome = tuple[int, int]  # the price that day, and about a week later


def outcomes(prices: dict[date, int]) -> dict[str, list[Outcome]]:
    """One mandi's outcomes, by the advice given."""
    result: dict[str, list[Outcome]] = defaultdict(list)
    days = sorted(prices)
    for i, day in enumerate(days):
        later = next((d for d in days[i + 1 :] if (d - day).days >= 7), None)
        if later is None or (later - day).days > 10:
            continue
        known = days[max(0, i - 60) : i + 1]
        verdict = sell_verdict([prices[d] for d in known], known)
        if verdict:
            result[verdict.action].append((prices[day], prices[later]))
    return result


def report(crop: str) -> dict[str, list[Outcome]]:
    mandis: dict[str, dict[date, int]] = defaultdict(dict)
    with open(DATA / f"odisha_{crop}_prices.csv", newline="") as file:
        for row in csv.DictReader(file):
            mandis[row["mandi"]][date.fromisoformat(row["date"])] = round(
                float(row["price_per_quintal"])
            )
    total: dict[str, list[Outcome]] = defaultdict(list)
    for prices in mandis.values():
        for action, found in outcomes(prices).items():
            total[action] += found
    return total


def describe(name: str, found: list[Outcome]) -> str:
    n = len(found)
    rose = sum(later > now for now, later in found)
    fell = sum(later < now for now, later in found)
    change = sum(later - now for now, later in found) / n
    return (
        f"{name}: {n} times, a week later the price rose {rose / n:.0%}, "
        f"fell {fell / n:.0%}, average change Rs {change:+.0f} per quintal"
    )


def main() -> None:
    both: dict[str, list[Outcome]] = defaultdict(list)
    for crop in ("tomato", "onion"):
        for action, found in sorted(report(crop).items()):
            print(describe(f"{crop} {action}", found))
            both[action] += found
    for action, found in sorted(both.items()):
        print(describe(f"both {action}", found))


if __name__ == "__main__":
    main()
