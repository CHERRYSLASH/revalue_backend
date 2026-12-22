import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import database
import main
import models


@pytest.fixture
def client(monkeypatch):
    # In-memory database, so tests never write to the real one.
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setitem(main.app.dependency_overrides, database.get_db, lambda: session)
    session.add(models.User(full_name="Ana", email="ana@example.com", password="unused"))
    session.commit()
    token = main.create_access_token({"sub": "ana@example.com"})
    yield TestClient(main.app, headers={"Authorization": f"Bearer {token}"})
    session.close()


BASIC = {"name": "Linen shirt", "price": 45, "description": "Soft"}
DETAILS = {
    "size": "M",
    "condition": "Like new",
    "original_price": 75,
    "seller_name": "Leo",
    "stock": 1,
    "image_url": "https://example.com/shirt.jpg",
}


def test_item_details_are_saved_and_listed(client):
    assert client.post("/api/products", params=BASIC | DETAILS).status_code == 200
    item = client.get("/api/products").json()[0]
    assert {key: item[key] for key in DETAILS} == DETAILS


def test_item_details_are_optional(client):
    assert client.post("/api/products", params=BASIC).status_code == 200
    item = client.get("/api/products").json()[0]
    assert (item["size"], item["condition"], item["original_price"], item["seller_name"]) == (None,) * 4
    assert item["stock"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"condition": "Haunted"},
        {"price": "nan"},
        {"price": "inf"},
        {"price": -5},
        {"original_price": "nan"},
        {"original_price": -1},
        {"stock": -1},
    ],
)
def test_invalid_values_are_rejected(client, bad):
    assert client.post("/api/products", params=BASIC | bad).status_code == 422
    assert client.get("/api/products").json() == []


def test_browsing_needs_no_login(client):
    del client.headers["Authorization"]
    assert client.get("/api/products").status_code == 200


def _forged():
    return jwt.encode({"sub": "ana@example.com"}, "your-secret-key", algorithm=main.ALGORITHM)


def _expired(monkeypatch):
    monkeypatch.setattr(main, "ACCESS_TOKEN_EXPIRE_MINUTES", -1)
    return main.create_access_token({"sub": "ana@example.com"})


@pytest.mark.parametrize(
    "header",
    [
        lambda _: None,
        lambda _: "Bearer nonsense",
        lambda _: f"Bearer {_forged()}",
        lambda monkeypatch: f"Bearer {_expired(monkeypatch)}",
        lambda _: f"Bearer {main.create_access_token({'sub': 'deleted@example.com'})}",
        lambda _: f"Bearer {main.create_access_token({})}",
    ],
    ids=["missing", "nonsense", "forged", "expired", "deleted user", "no user"],
)
def test_adding_a_product_needs_a_valid_login(client, monkeypatch, header):
    del client.headers["Authorization"]
    value = header(monkeypatch)
    headers = {"Authorization": value} if value else {}
    assert client.post("/api/products", params=BASIC, headers=headers).status_code == 401
    assert client.get("/api/products").json() == []
