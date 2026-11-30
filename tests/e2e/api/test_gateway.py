"""Rules of the caddy gateway."""

import pytest

from conftest import anonymous


@pytest.mark.parametrize(
    "path",
    ["/api/internal/users/names?ids=1", "/api/internal/songs?ids=1", "/api/unknown"],
)
def test_internal_routes_are_not_routed(path):
    with anonymous() as client:
        response = client.get(path)
    assert response.status_code == 404
    assert response.text == "Not found"


def test_frontend_is_served():
    with anonymous() as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "<html" in response.text.lower()
