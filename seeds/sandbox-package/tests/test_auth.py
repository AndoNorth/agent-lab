from acme.auth import InvalidEmail, login, login_page, validate_email
import pytest


def test_a_known_user_logs_in():
    assert login("ada@example.com", "correct horse")


def test_a_wrong_password_does_not():
    assert not login("ada@example.com", "wrong")


def test_the_email_is_lower_cased():
    assert validate_email("Ada@Example.com") == "ada@example.com"


def test_an_invalid_email_is_rejected():
    with pytest.raises(InvalidEmail):
        validate_email("not-an-email")


def test_the_login_page_answers_by_outcome():
    assert login_page({"email": "ada@example.com", "password": "correct horse"}).status == 200
    assert login_page({"email": "ada@example.com", "password": "wrong"}).status == 401
