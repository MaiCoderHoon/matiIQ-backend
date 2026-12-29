from datetime import date, timedelta

from scripts.advice_report import outcomes


def test_advice_is_judged_by_the_price_a_week_later() -> None:
    start = date(2026, 1, 1)
    prices = {start + timedelta(days=i): 1000 for i in range(20)}
    prices[start + timedelta(days=20)] = 700
    prices[start + timedelta(days=27)] = 950
    result = outcomes(prices)
    assert result["hold"] == [(700, 950)]
    # Advice starts on the 8th price. Seven days have a price just a week later,
    # and three more have one within ten days.
    assert len(result["sell_now"]) == 7 + 3
