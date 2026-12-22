import pytest

from test_products import add, client, login, stored_files  # noqa: F401 (client is a fixture)
from test_requests import ANA, BO, CY, answer, ask, cancel, deals, sell, status
import database
import main
import models


@pytest.fixture
def item(client):  # noqa: F811
    return add(client).json()["id"]


@pytest.fixture
def chat(client, item):  # noqa: F811
    """Bo has reserved Ana's item. This is the address of their chat."""
    ask(client, item, BO)
    answer(client, item, BO, "accept")
    return f"/api/chats/{client.get('/api/deals', headers=BO).json()['buying'][0]['id']}"


def say(client, chat, who, text="Hi"):  # noqa: F811
    return client.post(chat, json={"text": text}, headers=who).status_code


def read(client, chat, who, after=0):  # noqa: F811
    reply = client.get(chat, params={"after": after}, headers=who).json()
    return [(m["mine"], m["text"]) for m in reply["messages"]], reply["can_send"]


def unread(client, who, side):  # noqa: F811
    return [d["unread"] for d in client.get("/api/deals", headers=who).json()[side]]


def reports():
    db = main.app.dependency_overrides[database.get_db]()
    return db.query(models.Report).all()


def test_a_conversation(client, chat):  # noqa: F811
    assert read(client, chat, BO) == ([], True)
    assert say(client, chat, BO, "  Library at 4? \n") == 204
    assert say(client, chat, BO, "₹1,499 by UPI 👍") == 204
    assert unread(client, ANA, "selling") == [2]
    assert unread(client, BO, "buying") == [0]

    assert read(client, chat, BO)[0] == [(True, "Library at 4?"), (True, "₹1,499 by UPI 👍")]
    assert unread(client, ANA, "selling") == [2], "reading your own messages is not reading theirs"
    assert read(client, chat, ANA)[0] == [(False, "Library at 4?"), (False, "₹1,499 by UPI 👍")]
    assert unread(client, ANA, "selling") == [0]

    last = client.get(chat, headers=BO).json()["messages"][-1]["id"]
    assert say(client, chat, ANA, "Yes") == 204
    assert read(client, chat, BO, after=last)[0] == [(False, "Yes")]


@pytest.mark.parametrize("text", ["", "  \n ", "x" * 1001])
def test_empty_and_huge_messages_are_refused(client, chat, text):  # noqa: F811
    assert say(client, chat, BO, text) == 422
    assert read(client, chat, BO)[0] == []


def test_a_chat_is_private(client, chat):  # noqa: F811
    say(client, chat, BO, "secret")
    for method, path, body in [
        ("GET", chat, None),
        ("POST", chat, {"text": "Hi"}),
        ("POST", f"{chat}/report", {"reason": "Something else"}),
        ("POST", f"{chat}/block", None),
    ]:
        assert client.request(method, path, json=body, headers=CY).status_code == 404, (method, path)
        assert client.request(method, path, json=body, headers={"Authorization": "x"}).status_code == 401
    assert unread(client, ANA, "selling") == [1], "a stranger's visit marks nothing as read"


def test_no_chat_before_the_seller_accepts(client, item):  # noqa: F811
    ask(client, item, BO)
    chat = f"/api/chats/{client.get('/api/deals', headers=BO).json()['buying'][0]['id']}"
    assert say(client, chat, BO) == 409
    assert read(client, chat, BO) == ([], False)


def test_the_chat_stays_open_after_the_sale(client, item, chat):  # noqa: F811
    sell(client, item)
    assert say(client, chat, BO, "A button is missing") == 204


@pytest.mark.parametrize("who_ends_it", ["buyer", "seller"])
def test_ending_a_deal_closes_the_chat_but_keeps_it_as_evidence(client, item, chat, who_ends_it):  # noqa: F811
    say(client, chat, BO, "something nasty")
    if who_ends_it == "buyer":
        assert cancel(client, item, BO) == 204
    else:
        assert answer(client, item, BO, "decline") == 204
    ended = "cancelled" if who_ends_it == "buyer" else "declined"
    assert deals(client, ANA, "selling") == [("Bo", ended, "for_sale")]
    assert deals(client, BO, "buying") == [("Ana", ended, "for_sale")]
    assert say(client, chat, BO) == 409
    assert read(client, chat, ANA) == ([(False, "something nasty")], False)

    # Removing the item does not remove the evidence either.
    assert client.delete(f"/api/products/{item}").status_code == 204
    assert status(client, item) is None
    assert client.delete(f"/api/products/{item}").status_code == 404
    assert ask(client, item, CY) == 409
    assert client.post(f"{chat}/report", json={"reason": "Rude or threatening"}).status_code == 204
    assert reports()[0].chat[0]["text"] == "something nasty"


def test_a_deal_can_start_again_after_ending(client, item, chat):  # noqa: F811
    say(client, chat, BO)
    cancel(client, item, BO)
    assert ask(client, item, BO) == 204
    assert answer(client, item, BO, "accept") == 204
    assert say(client, chat, BO, "Back again") == 204


def test_a_report_keeps_who_what_and_the_chat(client, chat):  # noqa: F811
    say(client, chat, ANA, "Pay first")
    say(client, chat, BO, "No")
    assert client.post(f"{chat}/report", json={"reason": "Made up"}, headers=BO).status_code == 422
    assert client.post(f"{chat}/report", json={"reason": "Scam or fake item"}, headers=BO).status_code == 204
    report = reports()[0]
    assert (report.reporter_id, report.reported_id, report.product_name) == (2, 1, "Linen shirt")
    assert [(m["from"], m["text"]) for m in report.chat] == [("Ana", "Pay first"), ("Bo", "No")]


@pytest.mark.parametrize("blocker, blocked", [(ANA, BO), (BO, ANA)])
def test_blocking_ends_everything_between_two_people(client, item, chat, blocker, blocked):  # noqa: F811
    other = add(client).json()["id"]
    third = add(client).json()["id"]
    ask(client, other, BO), ask(client, other, CY)
    for _ in range(2):
        assert client.post(f"{chat}/block", headers=blocker).status_code == 204

    assert status(client, item) == "for_sale", "the reservation is given up"
    assert deals(client, ANA, "selling") == [("Cy", "waiting", "for_sale")], "others are not affected"
    assert say(client, chat, BO) == say(client, chat, ANA) == 409
    assert ask(client, third, BO) == 409
    assert ask(client, third, CY) == 204


def test_blocking_after_a_sale_keeps_the_sale(client, item, chat):  # noqa: F811
    say(client, chat, BO)
    sell(client, item)
    assert client.post(f"{chat}/block", headers=BO).status_code == 204
    assert deals(client, BO, "buying") == [("Ana", "accepted", "sold")]
    assert say(client, chat, ANA) == 409
    assert read(client, chat, ANA)[1] is False
