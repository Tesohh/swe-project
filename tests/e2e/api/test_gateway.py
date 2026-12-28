"""Rules of the caddy gateway."""

import pytest

from conftest import anonymous


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/internal/users/names?ids=1"),
        ("GET", "/api/internal/songs?ids=1"),
        ("GET", "/api/unknown"),
        ("DELETE", "/api/internal/users/1"),
        ("POST", "/api/internal/songs/metadata"),
        ("POST", "/api/internal/songs/1/download"),
    ],
)
def test_internal_routes_are_not_routed(method, path):
    with anonymous() as client:
        response = client.request(method, path)
    assert response.status_code == 404
    assert response.text == "Not found"


@pytest.mark.parametrize("path", ["/", "/room/123", "/auth/login"])
def test_frontend_is_served(path):
    with anonymous() as client:
        response = client.get(path)
    assert response.status_code == 200
    assert "<html" in response.text.lower()
