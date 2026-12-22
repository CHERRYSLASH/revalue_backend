from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import jwt

import database
import main
import models

# In-memory database, so tests never write to the real one.
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
models.Base.metadata.create_all(engine)
TestSession = sessionmaker(bind=engine)


def override_get_db():
    db = TestSession()
    try:
        yield db
    finally:
        db.close()


main.app.dependency_overrides[database.get_db] = override_get_db
client = TestClient(main.app)


def test_signup_logs_the_user_in():
    user = {"name": "Ana", "email": "ana@example.com", "password": "secret123"}

    signup = client.post("/api/auth/signup", json=user)
    assert signup.status_code == 200
    assert signup.json()["token_type"] == "bearer"
    claims = jwt.decode(signup.json()["access_token"], main.SECRET_KEY, algorithms=[main.ALGORITHM])
    assert (claims["sub"], claims["name"], claims["uid"]) == ("ana@example.com", "Ana", 1)

    login = client.post("/api/auth/login", json={"email": user["email"], "password": user["password"]})
    assert login.status_code == 200

    assert client.post("/api/auth/signup", json=user).status_code == 400


def test_email_ignores_capitals_and_spaces():
    signup = {"name": "Bo", "email": " Bo@Example.com ", "password": "secret123"}
    assert client.post("/api/auth/signup", json=signup).status_code == 200

    login = {"email": "bo@example.com", "password": "secret123"}
    assert client.post("/api/auth/login", json=login).status_code == 200
    assert client.post("/api/auth/login", json={**login, "email": "BO@example.com "}).status_code == 200
    assert client.post("/api/auth/signup", json={**signup, "email": "bo@example.com"}).status_code == 400
