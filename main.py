import os
import uuid
from io import BytesIO
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from sqlalchemy.orm import Session
from typing import Annotated, Literal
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

UPLOADS = Path(os.environ.get("UPLOAD_DIR") or Path(__file__).parent / "uploads")
UPLOADS.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOADS), name="uploads")

MAX_PHOTOS = 5
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_PIXELS = 50_000_000

models.Base.metadata.create_all(bind=database.engine)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")



# NaN and infinity cannot be sent as JSON, so one bad price would break the product list.
Price = Annotated[float, Form(ge=0, allow_inf_nan=False)]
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


def clean_photo(upload: UploadFile) -> bytes:
    """Reads an uploaded photo and returns it as a new, smaller JPEG.

    Saving it again proves it is a real image, and drops hidden data such as where it was taken.
    """
    data = upload.file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "Each photo can be up to 10 MB")
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as photo:
            if photo.width * photo.height > MAX_PHOTO_PIXELS:
                raise HTTPException(413, "That photo is too large")
            photo = ImageOps.exif_transpose(photo).convert("RGB")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, "That photo could not be read. Use a JPEG, PNG or WebP image.")
    photo.thumbnail((1200, 1200))
    out = BytesIO()
    photo.save(out, "JPEG", quality=85)
    return out.getvalue()


CurrentUser = Annotated[models.User, Depends(get_current_user)]
Db = Annotated[Session, Depends(database.get_db)]


def find_product(product_id: int, db: Session) -> models.Product:
    product = db.get(models.Product, product_id)
    if not product:
        raise HTTPException(404, "This item is no longer for sale")
    return product


@app.get("/api/products")
def get_products(db: Db):
    return db.query(models.Product).order_by(models.Product.id.desc()).all()

@app.post("/api/products")
def add_product(
    user: CurrentUser,
    db: Db,
    name: Annotated[str, Form(min_length=1, max_length=80)],
    price: Price,
    condition: Annotated[Condition, Form()],
    photos: Annotated[list[UploadFile], File()],
    description: Annotated[str, Form(max_length=1000)] = "",
    size: Annotated[str | None, Form(max_length=20)] = None,
    # Not "Price | None": FastAPI would drop the limits and the form marker.
    original_price: Annotated[float | None, Form(ge=0, allow_inf_nan=False)] = None,
):
    if len(photos) > MAX_PHOTOS:
        raise HTTPException(422, f"Add up to {MAX_PHOTOS} photos")

    # All photos are checked before any is written, so a bad one leaves no files behind.
    paths = []
    for data in [clean_photo(photo) for photo in photos]:
        filename = f"{uuid.uuid4().hex}.jpg"
        (UPLOADS / filename).write_bytes(data)
        paths.append(f"/uploads/{filename}")

    new_product = models.Product(
        name=name,
        price=price,
        description=description,
        stock=1,
        image_url=paths[0],
        photos=paths,
        size=size,
        condition=condition,
        original_price=original_price,
        seller_id=user.id,
        seller_name=user.full_name,
    )
    db.add(new_product)
    db.commit()
    db.refresh(new_product)
    return new_product

@app.delete("/api/products/{product_id}", status_code=204)
def remove_product(product_id: int, user: CurrentUser, db: Db):
    product = find_product(product_id, db)
    if product.seller_id != user.id:
        raise HTTPException(403, "Only the seller can remove this item")
    paths = product.photos or []
    db.query(models.SavedItem).filter_by(product_id=product_id).delete()
    db.delete(product)
    db.commit()
    for path in paths:
        (UPLOADS / Path(path).name).unlink(missing_ok=True)


@app.get("/api/saved")
def get_saved(user: CurrentUser, db: Db):
    return (
        db.query(models.Product)
        .join(models.SavedItem, models.SavedItem.product_id == models.Product.id)
        .filter(models.SavedItem.user_id == user.id)
        .order_by(models.Product.id.desc())
        .all()
    )

@app.put("/api/saved/{product_id}", status_code=204)
def save_item(product_id: int, user: CurrentUser, db: Db):
    find_product(product_id, db)
    db.merge(models.SavedItem(user_id=user.id, product_id=product_id))
    db.commit()

@app.delete("/api/saved/{product_id}", status_code=204)
def unsave_item(product_id: int, user: CurrentUser, db: Db):
    db.query(models.SavedItem).filter_by(user_id=user.id, product_id=product_id).delete()
    db.commit()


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

    token = create_access_token({"sub": email, "name": user.name, "uid": new_user.id})
    return {"access_token": token, "token_type": "bearer"}

@app.post("/api/auth/login")
async def login(credentials: LoginRequest, db: Session = Depends(database.get_db)):

    user = db.query(models.User).filter(models.User.email == credentials.email.strip().lower()).first()
    

    if not user or not verify_password(credentials.password, user.password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    

    token = create_access_token({"sub": user.email, "name": user.full_name, "uid": user.id})
    return {"access_token": token, "token_type": "bearer"}

