from app.services.agent import _spoken_dates


def test_dates_are_written_as_words():
    assert _spoken_dates("This price is from 2026-12-28.", "en") == "This price is from 28 December."
    assert _spoken_dates("भाव 2027-03-31 तक", "hi") == "भाव 31 मार्च तक"


def test_other_numbers_stay():
    assert _spoken_dates("Call 1800-180-1551, not 2026-13-40.", "en") == (
        "Call 1800-180-1551, not 2026-13-40."
    )
