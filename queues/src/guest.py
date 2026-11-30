"""Guest identity. A guest has no account, so the service gives each browser a random session id in a cookie."""

import re
import uuid
from typing import Annotated

from fastapi import Cookie, Depends, Response

GUEST_COOKIE = "guest-session"
GUEST_MAX_AGE = 60 * 60 * 24 * 365
_VALID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def get_guest_id(response: Response, guest_session: Annotated[str | None, Cookie(alias=GUEST_COOKIE)] = None) -> str:
    """The session id of the caller. A new id is made and set as cookie when the cookie is missing or not valid."""
    if guest_session is not None and _VALID.match(guest_session):
        return guest_session
    guest_id = uuid.uuid4().hex
    response.set_cookie(GUEST_COOKIE, guest_id, max_age=GUEST_MAX_AGE, httponly=True, secure=True, samesite="lax")
    return guest_id


GuestDep = Annotated[str, Depends(get_guest_id)]
