"""Auth through the gateway, and the account delete that reaches the queues service."""

from conftest import PASSWORD, anonymous, login, signup, unique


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
    login(user.name, "new-password").close()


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


def test_delete_account_keeps_entries_without_name(host, guest):
    room_id = host.create_room()
    entry = guest.request_ok(room_id, 1)
    assert entry["added_by_name"] == guest.name

    assert guest.client.post("/api/auth/delete").status_code == 200
    pending = host.queue(room_id)["pending"]
    assert [e["id"] for e in pending] == [entry["id"]]
    assert pending[0]["added_by"] is None
