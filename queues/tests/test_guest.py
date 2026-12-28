import pytest

from src.guest import GUEST_COOKIE, GUEST_MAX_AGE
from tests.helpers import create_room


def guest_set_cookie(response) -> str | None:
    """The Set-Cookie header for the guest cookie, or None"""
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{GUEST_COOKIE}="):
            return header
    return None


@pytest.mark.parametrize("bad", ["has space", "a.b", "x" * 65])
def test_invalid_cookie_is_replaced(client, services, bad):
    room_id = create_room(client)
    client.cookies.set(GUEST_COOKIE, bad)
    header = guest_set_cookie(client.get(f"/room/{room_id}/queue"))
    assert header is not None
    new_id = header.split(";")[0].split("=", 1)[1]
    assert new_id != bad
    assert len(new_id) == 32


def test_valid_cookie_is_kept(client, services):
    room_id = create_room(client)
    client.cookies.set(GUEST_COOKIE, "a" * 64)
    response = client.get(f"/room/{room_id}/queue")
    assert response.status_code == 200
    assert guest_set_cookie(response) is None


def test_cookie_flags(client, services):
    room_id = create_room(client)
    client.cookies.delete(GUEST_COOKIE)
    header = guest_set_cookie(client.get(f"/room/{room_id}/queue"))
    assert header is not None
    flags = [part.strip().lower() for part in header.split(";")[1:]]
    assert "httponly" in flags
    assert "secure" in flags
    assert "samesite=lax" in flags
    assert f"max-age={GUEST_MAX_AGE}" in flags
