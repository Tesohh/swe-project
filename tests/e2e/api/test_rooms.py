"""Rooms in the queues service, with the user from the auth token."""

import pytest

from conftest import anonymous, unique


def test_create_and_get(host):
    name = unique("room")
    room_id = host.create_room(name, description="beach party")

    with anonymous() as client:
        room = client.get(f"/api/room/{room_id}").json()
    assert room == {"id": room_id, "name": name, "user_id": host.id, "description": "beach party", "is_password_protected": False}


def test_mine_lists_only_own_rooms(host, make_user):
    own = {host.create_room(), host.create_room()}
    make_user().create_room()
    assert {room["id"] for room in host.client.get("/api/room/mine").json()} == own


def test_create_needs_login():
    with anonymous() as client:
        assert client.post("/api/room/create", json={"name": unique("room")}).status_code == 403


def test_duplicate_name_is_409(host, make_user):
    name = unique("room")
    host.create_room(name)
    assert make_user().client.post("/api/room/create", json={"name": name}).status_code == 409


def test_password_protected(host):
    room_id = host.create_room(password="secret")
    with anonymous() as client:
        room = client.get(f"/api/room/{room_id}").json()
    assert room["is_password_protected"] is True
    assert "password" not in str(room).replace("is_password_protected", "")


def test_edit(host):
    room_id = host.create_room()
    new_name = unique("edited")
    response = host.client.put(f"/api/room/edit/{room_id}", json={"name": new_name, "description": "new"})
    assert response.status_code == 200
    room = host.client.get(f"/api/room/{room_id}").json()
    assert (room["name"], room["description"]) == (new_name, "new")


def test_only_host_edits_and_deletes(host, make_user):
    room_id = host.create_room()
    other = make_user()
    assert other.client.put(f"/api/room/edit/{room_id}", json={"name": unique("x")}).status_code == 403
    assert other.client.delete(f"/api/room/delete/{room_id}").status_code == 403


def test_delete(host):
    room_id = host.create_room()
    assert host.client.delete(f"/api/room/delete/{room_id}").status_code == 200
    assert host.client.get(f"/api/room/{room_id}").status_code == 404


def test_edit_to_taken_name_is_409(host, make_user):
    taken = unique("room")
    make_user().create_room(taken)
    room_id = host.create_room()
    assert host.client.put(f"/api/room/edit/{room_id}", json={"name": taken}).status_code == 409
    assert host.client.get(f"/api/room/{room_id}").json()["name"] != taken


def test_edit_to_same_name(host):
    name = unique("room")
    room_id = host.create_room(name)
    assert host.client.put(f"/api/room/edit/{room_id}", json={"name": name}).status_code == 200
    assert host.client.get(f"/api/room/{room_id}").json()["name"] == name


def test_edit_sets_password_and_keeps_other_fields(host):
    name = unique("room")
    room_id = host.create_room(name, description="beach party")
    assert host.client.put(f"/api/room/edit/{room_id}", json={"password": "secret"}).status_code == 200

    room = host.client.get(f"/api/room/{room_id}").json()
    assert room == {"id": room_id, "name": name, "user_id": host.id, "description": "beach party", "is_password_protected": True}


@pytest.mark.xfail(strict=True, reason="bug: edit with an empty password makes the room protected, create does not")
def test_edit_with_empty_password_is_not_protected(host):
    room_id = host.create_room()
    assert host.client.put(f"/api/room/edit/{room_id}", json={"password": ""}).status_code == 200
    assert host.client.get(f"/api/room/{room_id}").json()["is_password_protected"] is False


def test_create_with_empty_password_is_not_protected(host):
    room_id = host.create_room(password="")
    assert host.client.get(f"/api/room/{room_id}").json()["is_password_protected"] is False


def test_missing_room_is_404(host):
    assert host.client.get("/api/room/999999999").status_code == 404
    assert host.client.put("/api/room/edit/999999999", json={"name": unique("x")}).status_code == 404
    assert host.client.delete("/api/room/delete/999999999").status_code == 404


def test_edit_delete_mine_need_login(host):
    room_id = host.create_room()
    with anonymous() as client:
        assert client.put(f"/api/room/edit/{room_id}", json={"name": unique("x")}).status_code == 403
        assert client.delete(f"/api/room/delete/{room_id}").status_code == 403
        assert client.get("/api/room/mine").status_code == 403
    assert host.client.get(f"/api/room/{room_id}").status_code == 200


def test_delete_removes_queue(host, guest):
    room_id = host.create_room()
    guest.request_ok(room_id, 1)
    assert host.client.delete(f"/api/room/delete/{room_id}").status_code == 200

    assert guest.client.get(f"/api/room/{room_id}/queue").status_code == 404
    assert guest.request(room_id, 1).status_code == 404


def test_edit_sends_edited(host, listen):
    room_id = host.create_room()
    listener = listen(room_id)
    event = listener.wait_for("edited", lambda: host.client.put(f"/api/room/edit/{room_id}", json={"description": "new"}))
    assert event == {"topic": "room", "type": "edited"}


def test_create_without_name_is_422(host):
    assert host.client.post("/api/room/create", json={"description": "no name"}).status_code == 422
