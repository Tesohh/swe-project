import os

import httpx
import pytest
import respx
from common.auth import ACCESS_TOKEN_EXPIRE_MINUTES, ALGORITHM, TOKEN_COOKIE, verify_password
from jose import jwt
from sqlmodel import select

from src.models import User
from tests.conftest import token_for

QUEUES_DELETE = "http://queues:8000/internal/users/{id}"


def signup(client, name="alice", password="pw1"):
    return client.post("/api/auth/signup", json={"username": name, "password": password})


def login(client, name="alice", password="pw1"):
    return client.post("/api/auth/token", data={"username": name, "password": password})


def signed_in(client, name="alice", password="pw1") -> int:
    user_id = signup(client, name, password).json()["id"]
    assert login(client, name, password).status_code == 200
    return user_id


def test_signup_then_login_then_me(client):
    response = signup(client)
    assert response.status_code == 200
    assert response.json()["name"] == "alice"

    response = login(client)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert f"{TOKEN_COOKIE}=" in cookie
    assert "HttpOnly" in cookie
    assert "Path=/api" in cookie
    assert "Secure" in cookie

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["name"] == "alice"


def test_password_is_stored_hashed(client, session):
    signup(client, password="secret")
    user = session.exec(select(User)).one()
    assert user.password_hash != "secret"
    assert verify_password("secret", user.password_hash)


def test_signup_does_not_leak_password_hash(client):
    assert "password_hash" not in signup(client).json()


def test_me_does_not_leak_password_hash(client):
    signed_in(client)
    assert "password_hash" not in client.get("/api/auth/me").json()


def test_duplicate_signup_is_refused(client):
    signup(client)
    assert signup(client).status_code >= 400


def test_duplicate_signup_is_409(client):
    signup(client)
    assert signup(client).status_code == 409


def test_wrong_password_is_401(client):
    signup(client)
    assert login(client, password="wrong").status_code == 401


def test_unknown_user_is_401(client):
    assert login(client, name="nobody").status_code == 401


def test_me_without_cookie_is_403(client):
    assert client.get("/api/auth/me").status_code == 403


def test_token_of_missing_user_is_401(login):
    client = login(999)
    assert client.get("/api/auth/me").status_code == 401


def test_logout_deletes_cookie(client):
    signed_in(client)
    response = client.post("/api/auth/logout")
    assert response.status_code == 200
    assert f'{TOKEN_COOKIE}=""' in response.headers["set-cookie"]
    assert client.get("/api/auth/me").status_code == 403


def test_change_password(client):
    signed_in(client)
    response = client.post("/api/auth/change_password", json={"old_password": "pw1", "new_password": "pw2"})
    assert response.status_code == 200
    assert login(client, password="pw1").status_code == 401
    assert login(client, password="pw2").status_code == 200


def test_change_password_wrong_old_is_401(client):
    signed_in(client)
    response = client.post("/api/auth/change_password", json={"old_password": "bad", "new_password": "pw2"})
    assert response.status_code == 401
    assert login(client, password="pw1").status_code == 200


def test_change_username(client):
    signed_in(client)
    response = client.post("/api/auth/change_username", json={"new_username": "bob"})
    assert response.status_code == 200
    assert client.get("/api/auth/me").json()["name"] == "bob"
    assert login(client, name="bob").status_code == 200
    assert login(client, name="alice").status_code == 401


def test_change_username_to_taken_name_is_refused(client):
    signup(client, name="bob")
    signed_in(client)
    response = client.post("/api/auth/change_username", json={"new_username": "bob"})
    assert response.status_code >= 400
    assert client.get("/api/auth/me").json()["name"] == "alice"


@respx.mock
def test_delete_account_calls_queues_then_deletes(client, session):
    user_id = signed_in(client)
    route = respx.delete(QUEUES_DELETE.format(id=user_id)).respond(200, json={"status": "ok"})

    assert client.post("/api/auth/delete").status_code == 200
    assert route.called
    assert session.get(User, user_id) is None


@respx.mock
def test_delete_account_keeps_user_when_queues_fails(client, session):
    user_id = signed_in(client)
    respx.delete(QUEUES_DELETE.format(id=user_id)).respond(500)

    assert client.post("/api/auth/delete").status_code == 502
    assert session.get(User, user_id) is not None


@respx.mock
def test_delete_account_keeps_user_when_queues_is_down(client, session):
    user_id = signed_in(client)
    respx.delete(QUEUES_DELETE.format(id=user_id)).mock(side_effect=httpx.ConnectError("down"))

    assert client.post("/api/auth/delete").status_code == 502
    assert session.get(User, user_id) is not None


@respx.mock
def test_deleted_user_token_no_longer_works(client):
    user_id = signed_in(client)
    respx.delete(QUEUES_DELETE.format(id=user_id)).respond(200, json={})
    client.post("/api/auth/delete")
    client.cookies.set(TOKEN_COOKIE, token_for(user_id))
    assert client.get("/api/auth/me").status_code == 401


def test_internal_names(client):
    a = signup(client, name="alice").json()["id"]
    b = signup(client, name="bob").json()["id"]
    response = client.get("/internal/users/names", params={"ids": [a, b, 999]})
    assert response.status_code == 200
    assert response.json() == {str(a): "alice", str(b): "bob"}


def test_internal_names_without_ids(client):
    assert client.get("/internal/users/names").json() == {}


def test_internal_names_contract(client):
    """queues reads this as a dict of user id -> name (src/users.py)."""
    a = signup(client, name="alice").json()["id"]
    body = client.get("/internal/users/names", params={"ids": [a]}).json()
    assert {int(key): value for key, value in body.items()} == {a: "alice"}


def jwt_claims(token: str) -> dict:
    return jwt.decode(token, os.environ["JWT_SECRET_KEY"], algorithms=[ALGORITHM])


def test_login_cookie_attributes(client):
    user_id = signup(client).json()["id"]
    response = login(client)
    cookie = response.headers["set-cookie"]
    assert f"Max-Age={ACCESS_TOKEN_EXPIRE_MINUTES * 60}" in cookie
    assert "samesite=lax" in cookie.lower()
    assert jwt_claims(response.cookies[TOKEN_COOKIE])["sub"] == str(user_id)


def test_logout_cookie_attributes_match_login(client):
    signed_in(client)
    cookie = client.post("/api/auth/logout").headers["set-cookie"]
    assert "Path=/api" in cookie
    assert "Max-Age=0" in cookie
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "samesite=lax" in cookie.lower()


def test_change_username_to_taken_name_is_409(client):
    signup(client, name="bob")
    signed_in(client)
    response = client.post("/api/auth/change_username", json={"new_username": "bob"})
    assert response.status_code == 409


def test_change_username_to_own_name_is_409(client):
    # record behavior: the own name counts as taken
    signed_in(client)
    response = client.post("/api/auth/change_username", json={"new_username": "alice"})
    assert response.status_code == 409
    assert client.get("/api/auth/me").json()["name"] == "alice"


ACCOUNT_ROUTES = [
    ("/api/auth/delete", None),
    ("/api/auth/change_username", {"new_username": "bob"}),
    ("/api/auth/change_password", {"old_password": "pw1", "new_password": "pw2"}),
]


@pytest.mark.parametrize(("path", "body"), ACCOUNT_ROUTES)
def test_account_route_without_cookie_is_403(client, path, body):
    assert client.post(path, json=body).status_code == 403


@pytest.mark.parametrize(("path", "body"), ACCOUNT_ROUTES)
@respx.mock
def test_account_route_of_deleted_user_is_401(login, path, body):
    route = respx.delete(QUEUES_DELETE.format(id=999)).respond(200, json={})
    client = login(999)
    assert client.post(path, json=body).status_code == 401
    assert not route.called


@respx.mock
def test_delete_account_keeps_user_and_status_when_queues_is_4xx(client, session):
    user_id = signed_in(client)
    respx.delete(QUEUES_DELETE.format(id=user_id)).respond(404, json={"detail": "no such user"})

    response = client.post("/api/auth/delete")
    assert response.status_code == 404
    assert response.json()["detail"] == "no such user"
    assert session.get(User, user_id) is not None


@respx.mock
def test_delete_account_uses_queues_base_env(client, session, monkeypatch):
    monkeypatch.setenv("QUEUES_BASE", "http://other-queues:9000/")
    user_id = signed_in(client)
    route = respx.delete(f"http://other-queues:9000/internal/users/{user_id}").respond(200, json={})

    assert client.post("/api/auth/delete").status_code == 200
    assert route.called
    assert session.get(User, user_id) is None


@respx.mock
def test_delete_account_keeps_other_users(client, session):
    other_id = signup(client, name="bob").json()["id"]
    user_id = signed_in(client)
    respx.delete(QUEUES_DELETE.format(id=user_id)).respond(200, json={})

    assert client.post("/api/auth/delete").status_code == 200
    assert session.get(User, user_id) is None
    assert session.get(User, other_id) is not None


def test_change_password_writes_new_hash(client, session):
    user_id = signed_in(client)
    old_hash = session.get(User, user_id).password_hash
    client.post("/api/auth/change_password", json={"old_password": "pw1", "new_password": "pw2"})

    session.expire_all()
    new_hash = session.get(User, user_id).password_hash
    assert new_hash != old_hash
    assert verify_password("pw2", new_hash)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/signup", {"username": "alice"}),
        ("/api/auth/signup", {"password": "pw1"}),
        ("/api/auth/change_username", {}),
        ("/api/auth/change_password", {"old_password": "pw1"}),
        ("/api/auth/change_password", {"new_password": "pw2"}),
    ],
)
def test_missing_fields_is_422(client, path, body):
    signed_in(client)
    assert client.post(path, json=body).status_code == 422


def test_login_without_fields_is_422(client):
    assert client.post("/api/auth/token", data={}).status_code == 422
