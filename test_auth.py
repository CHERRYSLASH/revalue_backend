import smtplib

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import database
import mail
import main
import models

ANA = {"name": "Ana", "email": "ana@college.edu", "password": "secret123"}


@pytest.fixture
def client(monkeypatch):
    # In-memory database, so tests never write to the real one.
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setitem(main.app.dependency_overrides, database.get_db, lambda: session)
    monkeypatch.setattr(main, "COLLEGE_EMAIL_DOMAIN", "college.edu")
    yield TestClient(main.app)
    session.close()


@pytest.fixture
def inbox(monkeypatch):
    """Every (email, code) that was sent."""
    sent = []
    monkeypatch.setattr(mail, "send_code", lambda to, code, is_reset: sent.append((to, code)))
    return sent


@pytest.fixture
def clock(monkeypatch):
    """Call it with seconds to move time forward."""
    now = [1_800_000_000]
    monkeypatch.setattr(main.time, "time", lambda: now[0])
    return lambda seconds: now.__setitem__(0, now[0] + seconds)


def signup(client, **changes):
    return client.post("/api/auth/signup", json=ANA | changes)


def verify(client, token, code):
    return client.post("/api/auth/signup/verify", json={"token": token, "code": code})


def resend(client, token):
    return client.post("/api/auth/signup/resend", json={"token": token}).status_code


def login(client, **changes):
    return client.post("/api/auth/login", json={k: (ANA | changes)[k] for k in ("email", "password")}).status_code


def wrong(code):
    return "000000" if code != "000000" else "111111"


def test_an_account_exists_only_after_the_code_is_confirmed(client, inbox):
    reply = signup(client)
    assert reply.status_code == 200
    assert inbox[0][0] == "ana@college.edu"
    assert len(inbox[0][1]) == 6 and inbox[0][1].isdigit()
    assert inbox[0][1] not in reply.text
    assert login(client) == 401

    confirmed = verify(client, reply.json()["token"], inbox[0][1])
    assert confirmed.status_code == 200
    assert confirmed.json()["token_type"] == "bearer"
    claims = jwt.decode(confirmed.json()["access_token"], main.SECRET_KEY, algorithms=[main.ALGORITHM])
    assert {k: claims[k] for k in ("sub", "name", "uid", "student")} == {
        "sub": "ana@college.edu", "name": "Ana", "uid": 1, "student": True,
    }
    assert login(client) == 200
    assert signup(client).status_code == 400
    assert verify(client, reply.json()["token"], inbox[0][1]).status_code == 400, "a code works once"


def test_email_ignores_capitals_and_spaces(client, inbox):
    token = signup(client, email=" Ana@College.edu ").json()["token"]
    assert verify(client, token, inbox[0][1]).status_code == 200
    assert login(client) == login(client, email="ANA@college.edu ") == 200
    assert signup(client).status_code == 400


@pytest.mark.parametrize(
    "email",
    [
        "ana@gmail.com",
        "ana@notcollege.edu",
        "ana@college.edu.evil.com",
        "ana@evil.com,ana@college.edu",
        "ana@evil.com\nana@college.edu",
        "ana+second@college.edu",
        "@college.edu",
        "college.edu",
        "",
    ],
)
def test_only_college_emails_can_join(client, inbox, email):
    reply = signup(client, email=email)
    assert reply.status_code == 422
    assert "@college.edu" in reply.json()["detail"]
    assert inbox == []


def test_without_a_college_anyone_can_join_but_nobody_counts_as_a_student(client, inbox, monkeypatch):
    monkeypatch.setattr(main, "COLLEGE_EMAIL_DOMAIN", "")
    token = signup(client, email="ana@gmail.com").json()["token"]
    access = verify(client, token, inbox[0][1]).json()["access_token"]
    assert jwt.decode(access, main.SECRET_KEY, algorithms=[main.ALGORITHM])["student"] is False
    assert signup(client, email="nonsense").status_code == 422


def test_guessing_is_stopped(client, inbox):
    token = signup(client).json()["token"]
    code = inbox[0][1]
    for _ in range(5):
        assert verify(client, token, wrong(code)).status_code == 400
    reply = verify(client, token, code)
    assert reply.status_code == 400
    assert "new code" in reply.json()["detail"]


def test_a_few_wrong_tries_are_fine(client, inbox):
    token = signup(client).json()["token"]
    for guess in (wrong(inbox[0][1]), "", "1234567", "१२३४५६"):
        assert verify(client, token, guess).status_code == 400
    assert verify(client, token, inbox[0][1]).status_code == 200


def test_codes_expire(client, inbox, clock):
    token = signup(client).json()["token"]
    clock(15 * 60 + 1)
    assert verify(client, token, inbox[0][1]).status_code == 400
    assert resend(client, token) == 204
    assert verify(client, token, inbox[1][1]).status_code == 200


def test_a_new_code_replaces_the_old_one(client, inbox, clock, monkeypatch):
    codes = iter([123456, 654321])
    monkeypatch.setattr(main.secrets, "randbelow", lambda _: next(codes))
    token = signup(client).json()["token"]
    assert resend(client, token) == 429, "not straight away"
    clock(61)
    assert resend(client, token) == 204
    assert verify(client, token, "123456").status_code == 400
    assert verify(client, token, "654321").status_code == 200


def test_an_email_address_cannot_be_flooded(client, inbox, clock):
    token = signup(client).json()["token"]
    for _ in range(2):
        clock(61)
        assert resend(client, token) == 204
    assert signup(client).status_code == signup(client).status_code == 200
    clock(61)
    assert signup(client).status_code == 429
    assert resend(client, token) == 429
    assert len(inbox) == 5
    assert signup(client, email="bo@college.edu").status_code == 200, "others are not affected"
    clock(3601)
    assert signup(client).status_code == 200


def test_nobody_can_choose_the_password_for_someone_elses_email(client, inbox):
    victim = signup(client).json()["token"]
    attacker = signup(client, password="attackers-choice").json()["token"]
    victims_code, attackers_code = inbox[0][1], inbox[1][1]
    if victims_code != attackers_code:
        assert verify(client, victim, attackers_code).status_code == 400
    assert verify(client, victim, victims_code).status_code == 200
    assert login(client) == 200
    assert login(client, password="attackers-choice") == 401
    assert verify(client, attacker, attackers_code).status_code == 400


def test_unknown_signups_are_refused(client):
    assert verify(client, "made-up", "123456").status_code == 400
    assert resend(client, "made-up") == 400


def test_if_the_email_fails_the_user_is_told_and_can_try_again(client, monkeypatch):
    def fail(to, code, is_reset):
        raise smtplib.SMTPAuthenticationError(535, b"bad password")

    monkeypatch.setattr(mail, "send_code", fail)
    for _ in range(7):
        assert signup(client).status_code == 503


def test_the_email_itself(monkeypatch, capsys):
    sent = []

    class Server:
        def __init__(self, host, port, timeout, context):
            sent.append((host, port, context.check_hostname))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def login(self, user, password):
            sent.append((user, password))

        def send_message(self, message):
            sent.append((message["To"], message["From"], "012345" in message.get_content()))

    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", Server)
    mail.send_code("ana@college.edu", "012345", is_reset=False)
    assert sent == [], "no account is set"
    assert "012345" in capsys.readouterr().out

    monkeypatch.setenv("SMTP_USER", "revalue@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app password")
    mail.send_code("ana@college.edu", "012345", is_reset=False)
    assert sent == [
        ("smtp.gmail.com", 465, True),
        ("revalue@gmail.com", "app password"),
        ("ana@college.edu", "Revalue <revalue@gmail.com>", True),
    ]
    assert "012345" not in capsys.readouterr().out


def test_a_forgotten_signup_expires(client, inbox, clock):
    token = signup(client).json()["token"]
    clock(3601)
    assert resend(client, token) == 400
    assert verify(client, token, inbox[0][1]).status_code == 400


NEW = "a-new-password"


@pytest.fixture
def ana(client, inbox):
    """Ana has an account. Returns her login."""
    token = signup(client).json()["token"]
    access = verify(client, token, inbox.pop()[1]).json()["access_token"]
    return {"Authorization": f"Bearer {access}"}


def reset(client, email=ANA["email"], password=NEW):
    return client.post("/api/auth/reset", json={"email": email, "password": password})


def test_a_forgotten_password_can_be_reset(client, inbox, ana):
    token = reset(client, email=" Ana@College.edu ").json()["token"]
    assert login(client) == 200, "nothing changes before the code is confirmed"
    assert login(client, password=NEW) == 401
    assert verify(client, token, wrong(inbox[0][1])).status_code == 400

    confirmed = verify(client, token, inbox[0][1])
    assert confirmed.status_code == 200
    access = {"Authorization": f"Bearer {confirmed.json()['access_token']}"}
    assert client.get("/api/deals", headers=access).status_code == 200
    assert login(client, password=NEW) == 200
    assert login(client) == 401
    assert verify(client, token, inbox[0][1]).status_code == 400, "a code works once"


def test_a_reset_ends_other_logins(client, inbox, ana):
    assert client.get("/api/deals", headers=ana).status_code == 200
    token = reset(client).json()["token"]
    assert client.get("/api/deals", headers=ana).status_code == 200, "asking is not enough"
    verify(client, token, inbox[0][1])
    assert client.get("/api/deals", headers=ana).status_code == 401


def test_only_existing_accounts_can_be_reset(client, inbox):
    assert reset(client).status_code == 400
    assert inbox == []


def test_accounts_from_before_the_college_rule_can_be_reset(client, inbox, ana, monkeypatch):
    monkeypatch.setattr(main, "COLLEGE_EMAIL_DOMAIN", "other.edu")
    assert reset(client).status_code == 200


def test_reset_codes_are_limited_per_day_and_apart_from_signups(client, inbox, ana, clock):
    for _ in range(5):
        assert reset(client).status_code == 200
    clock(3601)
    assert reset(client).status_code == 429, "or someone could keep guessing"
    assert signup(client, email="bo@college.edu").status_code == 200
    clock(24 * 3600)
    assert reset(client).status_code == 200


def test_passwords_must_be_long_enough(client, inbox, ana):
    for reply in (reset(client, password="1234567"), signup(client, email="bo@college.edu", password="1234567")):
        assert reply.status_code == 422
        assert reply.json()["detail"] == "Use a password of at least 8 characters"
    assert inbox == []


def test_the_reset_email_says_what_it_is_for(monkeypatch, capsys):
    texts = []
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", lambda *a, **k: FakeServer(texts))
    monkeypatch.setenv("SMTP_USER", "revalue@gmail.com")
    mail.send_code("ana@college.edu", "012345", is_reset=True)
    assert "password" in texts[0] and "signing up" not in texts[0]


class FakeServer:
    def __init__(self, texts):
        self.texts = texts

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def login(self, *_):
        pass

    def send_message(self, message):
        self.texts.append(message.get_content())
