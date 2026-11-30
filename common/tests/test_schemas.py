import pytest

from common.schemas import ERROR_DESCRIPTIONS, ErrorDetail, errors


def test_errors_keys_are_the_codes():
    assert list(errors(404, 401)) == [404, 401]


def test_errors_without_codes_is_empty():
    assert errors() == {}


@pytest.mark.parametrize("code", sorted(ERROR_DESCRIPTIONS))
def test_errors_entry_has_model_and_description(code):
    assert errors(code)[code] == {"model": ErrorDetail, "description": ERROR_DESCRIPTIONS[code]}


def test_errors_descriptions():
    assert errors(403)[403]["description"].startswith("No token cookie")
    assert errors(502)[502]["description"] == "Another service is not available or failed"


def test_unknown_code_is_key_error():
    with pytest.raises(KeyError):
        errors(418)
