import datetime

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jose import jwt

from common import auth


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret")


def _status(func, *args) -> int:
    with pytest.raises(auth.HTTPException) as err:
        func(*args)
    return err.value.status_code


def test_token_round_trip():
    token = auth.create_access_token({"sub": "42"})
    assert auth.user_id_from_token(token) == 42


def test_expired_token_is_401():
    token = auth.create_access_token({"sub": "1"}, expires_delta=datetime.timedelta(seconds=-1))
    assert _status(auth.user_id_from_token, token) == 401


def test_wrong_secret_is_401():
    token = jwt.encode({"sub": "1"}, "other-secret", algorithm=auth.ALGORITHM)
    assert _status(auth.user_id_from_token, token) == 401


def test_missing_sub_is_401():
    token = auth.create_access_token({"name": "x"})
    assert _status(auth.user_id_from_token, token) == 401


def test_non_int_sub_is_401():
    token = auth.create_access_token({"sub": "abc"})
    assert _status(auth.user_id_from_token, token) == 401


def test_garbage_token_is_401():
    assert _status(auth.user_id_from_token, "not-a-jwt") == 401


def test_password_hash_round_trip():
    hashed = auth.get_password_hash("hunter2")
    assert hashed != "hunter2"
    assert auth.verify_password("hunter2", hashed)
    assert not auth.verify_password("wrong", hashed)


@pytest.mark.parametrize("password", ["x" * 5000, "a\0b"], ids=["too long", "nul"])
def test_password_that_bcrypt_cannot_take_does_not_match(password):
    assert auth.verify_password(password, auth.get_password_hash("hunter2")) is False


def test_audience_token_round_trip():
    token = auth.create_access_token({"aud": "room", "n": 1})
    claims = auth.claims_for_audience(token, "room")
    assert claims is not None
    assert claims["n"] == 1
    assert auth.claims_for_audience(token, "other") is None


def test_audience_token_is_not_an_auth_token():
    token = auth.create_access_token({"aud": "room", "sub": "1"})
    assert _status(auth.user_id_from_token, token) == 401


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not-a-jwt",
        jwt.encode({"sub": "1", "exp": 9999999999}, "test-secret"),
        jwt.encode({"aud": "room"}, "test-secret"),
        jwt.encode({"aud": "room", "exp": 1}, "test-secret"),
        jwt.encode({"aud": "room", "exp": 9999999999}, "other-secret"),
    ],
    ids=["empty", "garbage", "auth token", "no expiry", "expired", "wrong secret"],
)
def test_bad_audience_token_gives_none(token):
    assert auth.claims_for_audience(token, "room") is None


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()

    @app.get("/who")
    def who(user: auth.CurrentUserDep):
        return {"id": user.id}

    @app.get("/token-only")
    def token_only(token: str = Depends(auth.oauth2_scheme)):
        return {"token": token}

    return TestClient(app)


def test_no_cookie_is_403(client):
    assert client.get("/who").status_code == 403


def test_cookie_gives_current_user(client):
    client.cookies.set(auth.TOKEN_COOKIE, auth.create_access_token({"sub": "7"}))
    response = client.get("/who")
    assert response.status_code == 200
    assert response.json() == {"id": 7}


def test_bad_cookie_is_401(client):
    client.cookies.set(auth.TOKEN_COOKIE, "bad")
    assert client.get("/who").status_code == 401


def test_bearer_header_is_not_accepted(client):
    token = auth.create_access_token({"sub": "7"})
    response = client.get("/who", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403


def test_empty_cookie_is_403(client):
    client.cookies.set(auth.TOKEN_COOKIE, "")
    assert client.get("/who").status_code == 403


def test_token_only_returns_raw_cookie(client):
    client.cookies.set(auth.TOKEN_COOKIE, "any-value")
    response = client.get("/token-only")
    assert response.status_code == 200
    assert response.json() == {"token": "any-value"}


def test_token_only_without_cookie_is_403(client):
    assert client.get("/token-only").status_code == 403


def test_custom_token_name():
    scheme = auth.OAuth2PasswordCookie(tokenUrl="auth/token", token_name="other-cookie")
    assert scheme.token_name == "other-cookie"
    app = FastAPI()

    @app.get("/token")
    def token(value: str = Depends(scheme)):
        return {"token": value}

    client = TestClient(app)
    client.cookies.set(auth.TOKEN_COOKIE, "default")
    assert client.get("/token").status_code == 403
    client.cookies.set("other-cookie", "custom")
    assert client.get("/token").json() == {"token": "custom"}


def test_default_token_name():
    assert auth.oauth2_scheme.token_name == auth.TOKEN_COOKIE


def test_default_expiry_is_120_minutes():
    before = datetime.datetime.now(datetime.UTC)
    token = auth.create_access_token({"sub": "1"})
    exp = jwt.get_unverified_claims(token)["exp"]
    expected = before + datetime.timedelta(minutes=auth.ACCESS_TOKEN_EXPIRE_MINUTES)
    assert abs(exp - expected.timestamp()) < 5
    assert auth.ACCESS_TOKEN_EXPIRE_MINUTES == 120


def test_other_algorithm_is_401():
    token = jwt.encode({"sub": "1"}, "test-secret", algorithm="HS512")
    assert _status(auth.user_id_from_token, token) == 401


def test_int_sub_is_401():
    token = jwt.encode({"sub": 1}, "test-secret", algorithm=auth.ALGORITHM)
    assert _status(auth.user_id_from_token, token) == 401


def test_401_has_bearer_header(client):
    client.cookies.set(auth.TOKEN_COOKIE, "bad")
    response = client.get("/who")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
