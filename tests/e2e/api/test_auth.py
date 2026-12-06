"""Auth through the gateway, and the account delete that reaches the queues service."""

import base64
import hashlib
import hmac
import json
import time

import pytest

from conftest import PASSWORD, TOKEN_COOKIE, User, anonymous, login, queued_room, signup, unique


def test_signup_login_me(make_user):
    user = make_user()
    me = user.client.get("/api/auth/me").json()
    assert me["name"] == user.name
    assert me["id"] == user.id


def test_duplicate_username_is_409(make_user):
    user = make_user()
    assert signup(user.name).status_code == 409


def test_wrong_password_is_401(make_user):
    user = make_user()
    with anonymous() as client:
        response = client.post("/api/auth/token", data={"username": user.name, "password": "wrong"})
    assert response.status_code == 401


def test_no_cookie_is_403():
    with anonymous() as client:
        assert client.get("/api/auth/me").status_code == 403


def test_change_username(make_user):
    user = make_user()
    new_name = unique("renamed")
    assert user.client.post("/api/auth/change_username", json={"new_username": new_name}).status_code == 200
    assert user.client.get("/api/auth/me").json()["name"] == new_name


def test_change_password(make_user):
    user = make_user()
    response = user.client.post("/api/auth/change_password", json={"old_password": PASSWORD, "new_password": "new-password"})
    assert response.status_code == 200
    with anonymous() as client:
        assert client.post("/api/auth/token", data={"username": user.name, "password": PASSWORD}).status_code == 401
    User(user.name, "new-password").client.close()


def test_logout_deletes_cookie(make_user):
    user = make_user()
    response = user.client.post("/api/auth/logout")
    assert response.status_code == 200
    # the Set-Cookie header expires the token cookie
    assert 'jwt-token=""' in response.headers["set-cookie"]


def test_delete_account_removes_rooms_in_queues(make_user):
    user = make_user()
    room_id = user.create_room()
    assert user.client.post("/api/auth/delete").status_code == 200

    with anonymous() as client:
        assert client.get(f"/api/room/{room_id}").status_code == 404
        assert client.post("/api/auth/token", data={"username": user.name, "password": PASSWORD}).status_code == 401


def jwt_hs256(payload: dict, key: str) -> str:
    """A HS256 JWT signed with key."""

    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64(json.dumps(payload).encode())
    signature = hmac.new(key.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{b64(signature)}"


def test_garbage_token_is_401():
    with anonymous() as client:
        response = client.get("/api/auth/me", headers={"Cookie": f"{TOKEN_COOKIE}=garbage"})
    assert response.status_code == 401


def test_token_with_other_key_is_401(make_user):
    user = make_user()
    token = jwt_hs256({"sub": str(user.id), "exp": int(time.time()) + 600}, "not-the-secret")
    with anonymous() as client:
        assert client.get("/api/room/mine", headers={"Cookie": f"{TOKEN_COOKIE}={token}"}).status_code == 401
        assert client.get("/api/auth/me", headers={"Cookie": f"{TOKEN_COOKIE}={token}"}).status_code == 401


def test_rename_to_taken_name_is_409(make_user):
    user = make_user()
    other = make_user()
    assert user.client.post("/api/auth/change_username", json={"new_username": other.name}).status_code == 409
    assert user.client.get("/api/auth/me").json()["name"] == user.name


def test_login_after_rename(make_user):
    user = make_user()
    new_name = unique("renamed")
    assert user.client.post("/api/auth/change_username", json={"new_username": new_name}).status_code == 200

    assert login(new_name).status_code == 200
    assert login(user.name).status_code == 401


def test_wrong_old_password_is_401(make_user):
    user = make_user()
    response = user.client.post("/api/auth/change_password", json={"old_password": "wrong", "new_password": "new-password"})
    assert response.status_code == 401
    assert login(user.name).status_code == 200
    assert login(user.name, "new-password").status_code == 401


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/delete", None),
        ("/api/auth/change_username", {"new_username": "x"}),
        ("/api/auth/change_password", {"old_password": PASSWORD, "new_password": "x"}),
    ],
)
def test_account_routes_need_login(path, body):
    with anonymous() as client:
        assert client.post(path, json=body).status_code == 403


def test_unknown_user_login_is_401():
    assert login(unique("nobody")).status_code == 401


def test_token_cookie_attributes(make_user):
    user = make_user()
    response = login(user.name)
    header = response.headers["set-cookie"]
    parts = [part.strip() for part in header.split(";")]
    attributes = {part.split("=", 1)[0].lower(): part.split("=", 1)[1] if "=" in part else True for part in parts[1:]}

    assert parts[0].startswith(f"{TOKEN_COOKIE}=")
    assert attributes["httponly"] is True
    assert attributes["secure"] is True
    assert attributes["samesite"].lower() == "lax"
    assert attributes["path"] == "/api"
    assert attributes["max-age"] == "7200"


def test_delete_account_removes_all_rooms(make_user, guest, listen):
    user = make_user()
    rooms = [user.create_room(), user.create_room()]
    guest.request_ok(rooms[0], 1)
    listener = listen(rooms[0])
    # a delete works only one time, so a repeated edit first makes sure that the stream is open
    listener.wait_for("edited", lambda: user.client.put(f"/api/room/edit/{rooms[0]}", json={"description": "x"}))

    assert user.client.post("/api/auth/delete").status_code == 200
    assert listener.wait_for("deleted") == {"topic": "room", "type": "deleted"}
    for room_id in rooms:
        assert guest.client.get(f"/api/room/{room_id}").status_code == 404
        assert guest.client.get(f"/api/room/{room_id}/queue").status_code == 404


def test_deleted_user_votes_keep_other_queue(host, guest, make_user):
    room_id, ids = queued_room(host, guest, [1])
    user = make_user()
    assert user.vote(room_id, ids[0]).status_code == 200
    assert user.client.post("/api/auth/delete").status_code == 200

    # votes belong to the guest session, not to the account, so the vote stays
    entry = guest.queue(room_id)["order"][0]
    assert (entry["id"], entry["score"]) == (ids[0], 2)
    assert host.client.put(f"/api/room/{room_id}/queue/next").status_code == 200
