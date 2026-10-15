"""Login."""

import re

from acme.http import Response

_EMAIL = re.compile(r"[A-Za-z0-9._-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")

# A tiny in-memory user store: email -> password.
USERS = {"ada@example.com": "correct horse"}


class InvalidEmail(ValueError):
    pass


def validate_email(email: str) -> str:
    if not _EMAIL.fullmatch(email):
        raise InvalidEmail(email)
    return email.lower()


def login(email: str, password: str) -> bool:
    return USERS.get(validate_email(email)) == password


def login_page(form: dict) -> Response:
    """The login form handler. An unexpected error is a 500, as a web framework would answer."""
    try:
        ok = login(form["email"], form["password"])
    except Exception:
        return Response(500, "server error")
    return Response(200, "welcome") if ok else Response(401, "invalid credentials")
