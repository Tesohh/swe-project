"""Rooms in the queues service, with the user from the auth token."""

from conftest import anonymous, unique


def test_create_and_get(host):
    name = unique("room")
    room_id = host.create_room(name, description="beach party")

    with anonymous() as client:
        room = client.get(f"/api/room/{room_id}").json()
    assert room == {"id": room_id, "name": name, "user_id": host.id, "description": "beach party", "is_password_protected": False}


def test_mine_lists_only_own_rooms(host, guest):
    own = {host.create_room(), host.create_room()}
    guest.create_room()
    assert {room["id"] for room in host.client.get("/api/room/mine").json()} == own


def test_create_needs_login():
    with anonymous() as client:
        assert client.post("/api/room/create", json={"name": unique("room")}).status_code == 403


def test_duplicate_name_is_409(host, guest):
    name = unique("room")
    host.create_room(name)
    assert guest.client.post("/api/room/create", json={"name": name}).status_code == 409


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


def test_only_host_edits_and_deletes(host, guest):
    room_id = host.create_room()
    assert guest.client.put(f"/api/room/edit/{room_id}", json={"name": unique("x")}).status_code == 403
    assert guest.client.delete(f"/api/room/delete/{room_id}").status_code == 403


def test_delete(host):
    room_id = host.create_room()
    assert host.client.delete(f"/api/room/delete/{room_id}").status_code == 200
    assert host.client.get(f"/api/room/{room_id}").status_code == 404
