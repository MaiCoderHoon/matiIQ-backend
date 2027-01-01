from app.districts import place_in_text


def test_the_place_named_in_a_question_is_found() -> None:
    assert place_in_text("paddy price in Bareilly").state == "Uttar Pradesh"
    assert place_in_text("weather in Cuttack?").state == "Odisha"


def test_a_hindi_place_name_is_found() -> None:
    assert place_in_text("बरगढ़ में धान का भाव").names["english"] == "Bargarh"


def test_a_question_with_no_place_finds_none() -> None:
    assert place_in_text("paddy price?") is None
    assert place_in_text("   ") is None

