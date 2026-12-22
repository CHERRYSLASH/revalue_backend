from io import BytesIO

import jwt
import pytest
from fastapi.testclient import TestClient
from PIL import Image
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
    session.add(models.User(full_name="Bo", email="bo@example.com", password="unused"))
    session.add(models.User(full_name="Cy", email="cy@example.com", password="unused"))
    session.commit()
    yield TestClient(main.app, headers=login("ana"))
    session.close()


# Matches the password of the users above.
MARK = main.password_mark(models.User(password="unused"))


def login(name):
    return {"Authorization": f"Bearer {main.create_access_token({'sub': f'{name}@example.com', 'pwd': MARK})}"}


def photo(size=(40, 30), kind="JPEG", **options):
    out = BytesIO()
    Image.new("RGB", size, "navy").save(out, kind, **options)
    return out.getvalue()


def add(client, photos=None, headers=None, **fields):
    data = {"name": "Linen shirt", "price": 649, "condition": "Good"} | fields
    files = [("photos", ("photo", p)) for p in (photos if photos is not None else [photo()])]
    return client.post("/api/products", data=data, files=files, headers=headers)


def stored_files():
    return sorted(main.UPLOADS.iterdir())


def test_a_listed_item_belongs_to_the_seller_and_shows_its_photos(client):
    details = {"size": "M", "condition": "Like new", "original_price": 1799, "description": "Soft"}
    response = add(client, [photo(), photo(kind="PNG"), photo(kind="WEBP")], seller_name="Someone else", **details)
    assert response.status_code == 200

    item = client.get("/api/products").json()[0]
    assert {key: item[key] for key in details} == details
    assert (item["seller_id"], item["seller_name"], item["stock"]) == (1, "Ana", 1)
    assert len(item["photos"]) == 3
    assert item["image_url"] == item["photos"][0]
    for path in item["photos"]:
        shown = client.get(path)
        assert (shown.status_code, shown.headers["content-type"]) == (200, "image/jpeg")


def test_new_items_come_first(client):
    add(client, name="Old")
    add(client, name="New")
    assert [item["name"] for item in client.get("/api/products").json()] == ["New", "Old"]


def test_photos_are_shrunk_turned_upright_and_lose_their_location(client):
    exif = Image.Exif()
    exif[0x0112] = 6  # Taken with the phone on its side.
    exif.get_ifd(0x8825)[1] = "N"  # GPS
    path = add(client, [photo((3000, 1500), exif=exif)]).json()["image_url"]

    saved = Image.open(BytesIO(client.get(path).content))
    assert saved.size == (600, 1200)
    assert not saved.getexif()


@pytest.mark.parametrize(
    "bad",
    [
        {"condition": "Haunted"},
        {"price": "nan"},
        {"price": "inf"},
        {"price": -5},
        {"original_price": "nan"},
        {"original_price": -1},
        {"name": ""},
        {"photos": []},
        {"photos": [photo()] * 6},
        {"photos": [photo(), b"not a photo"]},
        {"photos": [photo()[:200]]},
        {"photos": [photo(kind="GIF")]},
    ],
)
def test_invalid_items_are_rejected_and_leave_nothing_behind(client, bad):
    before = stored_files()
    assert add(client, **bad).status_code == 422
    assert client.get("/api/products").json() == []
    assert stored_files() == before


def test_huge_photos_are_rejected(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_PHOTO_BYTES", 100)
    assert add(client).status_code == 413
    monkeypatch.undo()


def test_too_many_pixels_are_rejected(client, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(main, "MAX_PHOTO_PIXELS", 100)
        assert add(client).status_code == 413


def test_only_the_seller_can_remove_an_item(client):
    before = stored_files()
    item = add(client).json()
    url = f"/api/products/{item['id']}"
    client.put(f"/api/saved/{item['id']}", headers=login("bo"))

    assert client.delete(url, headers=login("bo")).status_code == 403
    assert len(client.get("/api/products").json()) == 1

    assert client.delete(url).status_code == 204
    assert client.get("/api/products").json() == []
    assert client.get("/api/deals", headers=login("bo")).json()["saved"] == []
    assert stored_files() == before
    assert client.delete(url).status_code == 404


def test_saved_items_are_private_and_saving_twice_is_fine(client):
    item = add(client).json()["id"]
    for _ in range(2):
        assert client.put(f"/api/saved/{item}").status_code == 204
    assert [saved["id"] for saved in client.get("/api/deals").json()["saved"]] == [item]
    assert client.get("/api/deals", headers=login("bo")).json()["saved"] == []

    for _ in range(2):
        assert client.delete(f"/api/saved/{item}").status_code == 204
    assert client.get("/api/deals").json()["saved"] == []
    assert client.put("/api/saved/999").status_code == 404


def test_browsing_needs_no_login(client):
    del client.headers["Authorization"]
    assert client.get("/api/products").status_code == 200


def test_everything_else_needs_a_login(client):
    item = add(client).json()["id"]
    del client.headers["Authorization"]
    for method, path in [
        ("DELETE", f"/api/products/{item}"),
        ("PUT", f"/api/saved/{item}"),
        ("DELETE", f"/api/saved/{item}"),
    ]:
        assert client.request(method, path).status_code == 401, (method, path)
    assert len(client.get("/api/products").json()) == 1


def _forged():
    return jwt.encode({"sub": "ana@example.com"}, "your-secret-key", algorithm=main.ALGORITHM)


def _expired(monkeypatch):
    monkeypatch.setattr(main, "ACCESS_TOKEN_EXPIRE_MINUTES", -1)
    return main.create_access_token({"sub": "ana@example.com", "pwd": MARK})


@pytest.mark.parametrize(
    "header",
    [
        lambda _: None,
        lambda _: "Bearer nonsense",
        lambda _: f"Bearer {_forged()}",
        lambda monkeypatch: f"Bearer {_expired(monkeypatch)}",
        lambda _: f"Bearer {main.create_access_token({'sub': 'deleted@example.com', 'pwd': MARK})}",
        lambda _: f"Bearer {main.create_access_token({})}",
    ],
    ids=["missing", "nonsense", "forged", "expired", "deleted user", "no user"],
)
def test_adding_a_product_needs_a_valid_login(client, monkeypatch, header):
    del client.headers["Authorization"]
    value = header(monkeypatch)
    assert add(client, headers={"Authorization": value} if value else {}).status_code == 401
    assert client.get("/api/products").json() == []
