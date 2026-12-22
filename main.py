import os

from fastapi import FastAPI, HTTPException, Depends, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session
from typing import Annotated, List, Literal
import models
import database
from passlib.context import CryptContext
from pydantic import BaseModel
import jwt
from datetime import datetime, timedelta

SECRET_KEY = os.environ["SECRET_KEY"]  # database.py loads .env
if len(SECRET_KEY) < 32:
    raise RuntimeError("SECRET_KEY needs at least 32 characters. See .env.example.")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7
app = FastAPI(title="Revalue E-Commerce API")

models.Base.metadata.create_all(bind=database.engine)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")



# NaN and infinity cannot be sent as JSON, so one bad price would break the product list.
Price = Annotated[float, Query(ge=0, allow_inf_nan=False)]
Condition = Literal["New with tags", "Like new", "Good", "Well loved"]


class LoginRequest(BaseModel):
    email: str
    password: str

class SignUpRequest(BaseModel):
    name: str
    email: str
    password: str

def get_password_hash(password):
    return pwd_context.hash(password)

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

# auto_error would answer 403 when the token is missing; the right answer is 401.
bearer = HTTPBearer(auto_error=False)

def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Session = Depends(database.get_db),
) -> models.User:
    user = None
    if credentials:
        try:
            claims = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
            user = db.query(models.User).filter(models.User.email == claims.get("sub")).first()
        except jwt.InvalidTokenError:
            pass
    if not user:
        raise HTTPException(401, "Please log in", headers={"WWW-Authenticate": "Bearer"})
    return user


@app.get("/api/products")
async def get_products(db: Session = Depends(database.get_db)):
  
    return db.query(models.Product).all()

@app.post("/api/products", dependencies=[Depends(get_current_user)])
async def add_product(
    name: str,
    price: Price,
    description: str,
    stock: Annotated[int, Query(ge=0)] = 0,
    image_url: str | None = None,
    size: str | None = None,
    condition: Condition | None = None,
    original_price: Price | None = None,
    seller_name: str | None = None,
    db: Session = Depends(database.get_db),
):
    new_product = models.Product(
        name=name,
        price=price,
        description=description,
        stock=stock,
        image_url=image_url,
        size=size,
        condition=condition,
        original_price=original_price,
        seller_name=seller_name,
    )
    db.add(new_product)
    db.commit()
    db.refresh(new_product)
    return new_product



@app.post("/api/auth/signup")
async def signup(user: SignUpRequest, db: Session = Depends(database.get_db)):
    email = user.email.strip().lower()
    db_user = db.query(models.User).filter(models.User.email == email).first()
    if db_user:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    hashed_pwd = get_password_hash(user.password)
    new_user = models.User(full_name=user.name, email=email, password=hashed_pwd)
    
    db.add(new_user)
    db.commit()

    token = create_access_token({"sub": email, "name": user.name})
    return {"access_token": token, "token_type": "bearer"}

@app.post("/api/auth/login")
async def login(credentials: LoginRequest, db: Session = Depends(database.get_db)):

    user = db.query(models.User).filter(models.User.email == credentials.email.strip().lower()).first()
    

    if not user or not verify_password(credentials.password, user.password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    

    token = create_access_token({"sub": user.email, "name": user.full_name})
    return {"access_token": token, "token_type": "bearer"}

