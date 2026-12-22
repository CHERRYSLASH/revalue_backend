import pytest

from test_products import add, client, login, stored_files  # noqa: F401 (client is a fixture)
import models

ANA, BO, CY = login("ana"), login("bo"), login("cy")  # Ana sells.


@pytest.fixture
def item(client):  # noqa: F811
    return add(client).json()["id"]


def ask(client, item, who):  # noqa: F811
    return client.post(f"/api/products/{item}/request", headers=who).status_code


def cancel(client, item, who):  # noqa: F811
    return client.delete(f"/api/products/{item}/request", headers=who).status_code


def answer(client, item, who, action, seller=ANA):  # noqa: F811
    """Ana answers the request from [who]."""
    deals = client.get("/api/deals", headers=who).json()["buying"]
    request = next(deal["id"] for deal in deals if deal["product"]["id"] == item)
    return client.post(f"/api/products/{item}/requests/{request}/{action}", headers=seller).status_code


def sell(client, item, who=ANA):  # noqa: F811
    return client.post(f"/api/products/{item}/sold", headers=who).status_code


def status(client, item):  # noqa: F811
    return next((p["status"] for p in client.get("/api/products").json() if p["id"] == item), None)


def deals(client, who, side):  # noqa: F811
    return [(d["person"], d["status"], d["product"]["status"]) for d in client.get("/api/deals", headers=who).json()[side]]


def test_from_request_to_sold(client, item):  # noqa: F811
    assert ask(client, item, BO) == ask(client, item, CY) == 204
    assert sorted(deals(client, ANA, "selling")) == [("Bo", "waiting", "for_sale"), ("Cy", "waiting", "for_sale")]
    assert deals(client, BO, "buying") == [("Ana", "waiting", "for_sale")]
    assert deals(client, BO, "selling") == deals(client, ANA, "buying") == []

    assert answer(client, item, BO, "accept") == 204
    assert status(client, item) == "reserved"
    assert deals(client, BO, "buying") == [("Ana", "accepted", "reserved")]
    assert deals(client, CY, "buying") == [("Ana", "declined", "reserved")]
    assert deals(client, ANA, "selling") == [("Bo", "accepted", "reserved")]

    assert sell(client, item) == 204
    assert status(client, item) is None, "sold items leave the rack"
    assert deals(client, BO, "buying") == [("Ana", "accepted", "sold")]
    assert deals(client, ANA, "selling") == [("Bo", "accepted", "sold")]
    another = add(client).json()
    assert another["seller_sold"] == 1


def test_only_one_buyer_can_have_it(client, item):  # noqa: F811
    ask(client, item, BO), ask(client, item, CY)
    assert answer(client, item, BO, "accept") == 204
    assert answer(client, item, CY, "accept") == 409
    assert ask(client, item, CY) == 409
    assert deals(client, BO, "buying") == [("Ana", "accepted", "reserved")]


def test_asking_twice_makes_one_request(client, item):  # noqa: F811
    assert ask(client, item, BO) == ask(client, item, BO) == 204
    assert len(deals(client, ANA, "selling")) == 1


@pytest.mark.parametrize("who_backs_out", ["buyer", "seller"])
def test_backing_out_puts_it_on_sale_again(client, item, who_backs_out):  # noqa: F811
    ask(client, item, BO), ask(client, item, CY)
    answer(client, item, BO, "accept")
    if who_backs_out == "buyer":
        assert cancel(client, item, BO) == 204
        assert deals(client, BO, "buying") == []
    else:
        assert answer(client, item, BO, "decline") == 204
        assert deals(client, BO, "buying") == [("Ana", "declined", "for_sale")]
    assert status(client, item) == "for_sale"
    assert ask(client, item, CY) == 204
    assert answer(client, item, CY, "accept") == 204


def test_declining_one_leaves_the_others(client, item):  # noqa: F811
    ask(client, item, BO), ask(client, item, CY)
    assert answer(client, item, BO, "decline") == 204
    assert deals(client, ANA, "selling") == [("Cy", "waiting", "for_sale")]
    assert answer(client, item, BO, "accept") == 409, "a declined buyer has to ask again"
    assert cancel(client, item, BO) == 204
    assert status(client, item) == "for_sale"


def test_a_waiting_buyer_cancelling_keeps_someone_elses_reservation(client, item):  # noqa: F811
    ask(client, item, BO), ask(client, item, CY)
    answer(client, item, BO, "accept")
    assert cancel(client, item, CY) == 204
    assert cancel(client, item, CY) == 204
    assert status(client, item) == "reserved"


def test_a_sale_is_final(client, item):  # noqa: F811
    client.put(f"/api/saved/{item}", headers=CY)
    ask(client, item, BO)
    assert sell(client, item) == 409, "nobody has reserved it"
    answer(client, item, BO, "accept")
    assert client.delete(f"/api/products/{item}").status_code == 409, "it is reserved"
    assert sell(client, item) == 204
    assert sell(client, item) == 409
    assert cancel(client, item, BO) == 409
    assert answer(client, item, BO, "decline") == 409
    assert ask(client, item, CY) == 409
    assert client.delete(f"/api/products/{item}").status_code == 409
    assert client.get("/api/deals", headers=CY).json()["saved"][0]["status"] == "sold"


def test_only_the_seller_answers_and_nobody_buys_from_themselves(client, item):  # noqa: F811
    assert ask(client, item, ANA) == 409
    ask(client, item, BO)
    for stranger in (BO, CY):
        assert answer(client, item, BO, "accept", seller=stranger) == 403
        assert answer(client, item, BO, "decline", seller=stranger) == 403
        assert sell(client, item, stranger) == 403
    assert status(client, item) == "for_sale"


def test_a_request_belongs_to_its_item(client, item):  # noqa: F811
    other = add(client).json()["id"]
    ask(client, item, BO)
    request = client.get("/api/deals", headers=BO).json()["buying"][0]["id"]
    assert client.post(f"/api/products/{other}/requests/{request}/accept").status_code == 404
    assert status(client, other) == "for_sale"


def test_sample_items_have_nobody_to_ask(client):  # noqa: F811
    import database
    import main

    db = main.app.dependency_overrides[database.get_db]()
    db.add(models.Product(name="Sample", price=1))
    db.commit()
    sample = client.get("/api/products").json()[0]
    assert ask(client, sample["id"], BO) == 409


def test_removing_an_item_removes_its_requests(client, item):  # noqa: F811
    ask(client, item, BO)
    assert client.delete(f"/api/products/{item}").status_code == 204
    assert deals(client, BO, "buying") == []


def test_everything_needs_a_login(client, item):  # noqa: F811
    ask(client, item, BO)
    del client.headers["Authorization"]
    for method, path in [
        ("GET", "/api/deals"),
        ("POST", f"/api/products/{item}/request"),
        ("DELETE", f"/api/products/{item}/request"),
        ("POST", f"/api/products/{item}/requests/1/accept"),
        ("POST", f"/api/products/{item}/requests/1/decline"),
        ("POST", f"/api/products/{item}/sold"),
    ]:
        assert client.request(method, path).status_code == 401, (method, path)
