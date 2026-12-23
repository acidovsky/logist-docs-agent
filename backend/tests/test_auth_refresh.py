"""Тихий перезаход: refresh-токен меняет истёкший access на новый."""

from datetime import timedelta

from app.auth import create_access_token, create_refresh_token

from tests.conftest import USER_EMAIL


def test_refresh_exchanges_refresh_token_for_new_access(client):
    refresh_token = create_refresh_token({"sub": USER_EMAIL})
    response = client.post("/api/auth/refresh", json={"refresh_token": refresh_token})
    assert response.status_code == 200
    data = response.json()
    assert data["access_token"]
    assert data["refresh_token"]

    me = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == USER_EMAIL


def test_refresh_token_cannot_be_used_as_access(client):
    refresh_token = create_refresh_token({"sub": USER_EMAIL})
    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {refresh_token}"},
    )
    assert response.status_code == 401


def test_access_token_cannot_be_used_as_refresh(client):
    access_token = create_access_token({"sub": USER_EMAIL})
    response = client.post("/api/auth/refresh", json={"refresh_token": access_token})
    assert response.status_code == 401


def test_expired_refresh_token_rejected(client):
    from app.auth import SECRET_KEY
    from jose import jwt

    expired = jwt.encode(
        {"sub": USER_EMAIL, "type": "refresh", "exp": 1},
        SECRET_KEY,
        algorithm="HS256",
    )
    response = client.post("/api/auth/refresh", json={"refresh_token": expired})
    assert response.status_code == 401


def test_expired_access_but_valid_refresh_still_refreshes(client):
    # Истёкший access сам по себе негоден, но refresh при этом работает.
    expired_access = create_access_token(
        {"sub": USER_EMAIL}, expires_delta=timedelta(minutes=-1)
    )
    me = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {expired_access}"},
    )
    assert me.status_code == 401

    refresh_token = create_refresh_token({"sub": USER_EMAIL})
    response = client.post("/api/auth/refresh", json={"refresh_token": refresh_token})
    assert response.status_code == 200
