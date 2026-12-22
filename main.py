import hashlib
import hmac
import os
import re
import secrets
import time
import uuid
from io import BytesIO
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import Annotated, Literal
import models
import database
import mail
from passlib.context import CryptContext
from pydantic import BaseModel, StringConstraints
import jwt
from datetime import datetime, timedelta

SECRET_KEY = os.environ["SECRET_KEY"]  # database.py loads .env
if len(SECRET_KEY) < 32:
    raise RuntimeError("SECRET_KEY needs at least 32 characters. See .env.example.")
COLLEGE_EMAIL_DOMAIN = os.environ.get("COLLEGE_EMAIL_DOMAIN", "").strip().lower().lstrip("@")
if not COLLEGE_EMAIL_DOMAIN:
    print("WARNING: COLLEGE_EMAIL_DOMAIN is not set in .env, so anyone can sign up.", flush=True)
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

class ResetRequest(BaseModel):
    email: str
    password: str

class ResendRequest(BaseModel):
    token: str

class VerifyRequest(BaseModel):
    token: str
    code: str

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
            if user and claims.get("pwd") != password_mark(user):
                user = None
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


def lock_product(product_id: int, db: Session, seller: models.User | None = None) -> models.Product:
    """Finds a product, and makes other changes to its sale wait until this one is saved.

    Call it before reading requests, so two people can never both get the item.
    """
    product = db.query(models.Product).filter_by(id=product_id).populate_existing().with_for_update().first()
    if not product:
        raise HTTPException(404, "This item is no longer for sale")
    if seller and product.seller_id != seller.id:
        raise HTTPException(403, "Only the seller can do this")
    return product


@app.get("/api/products")
def get_products(db: Db):
    return db.query(models.Product).filter(models.Product.status.in_(["for_sale", "reserved"])).order_by(models.Product.id.desc()).all()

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
    product = lock_product(product_id, db, seller=user)
    if product.status == "reserved":
        raise HTTPException(409, "Someone has reserved this item. Cancel the reservation first.")
    if product.status == "sold":
        raise HTTPException(409, "Sold items cannot be removed")
    if product.status == "removed":
        raise HTTPException(404, "This item is already removed")
    paths = product.photos or []
    db.query(models.SavedItem).filter_by(product_id=product_id).delete()
    requests = db.query(models.PurchaseRequest).filter_by(product_id=product_id)
    if requests.filter(has_messages).first():
        # Someone may still need to report what was said.
        requests.filter_by(status="waiting").update({"status": "declined"})
        product.status = "removed"
        db.commit()
        return
    requests.delete()
    db.delete(product)
    db.commit()
    for path in paths:
        (UPLOADS / Path(path).name).unlink(missing_ok=True)


# For filtering requests.
has_messages = select(models.Message.id).where(models.Message.request_id == models.PurchaseRequest.id).exists()

@app.get("/api/deals")
def get_deals(user: CurrentUser, db: Db):
    """The user's saved items, the requests they sent, and the requests for their items."""
    saved = (
        db.query(models.Product)
        .join(models.SavedItem, models.SavedItem.product_id == models.Product.id)
        .filter(models.SavedItem.user_id == user.id)
        .order_by(models.Product.id.desc())
    )
    unread = (
        select(func.count(models.Message.id))
        .where(
            models.Message.request_id == models.PurchaseRequest.id,
            models.Message.sender_id != user.id,
            models.Message.is_read.is_(False),
        )
        .correlate(models.PurchaseRequest)
        .scalar_subquery()
    )
    requests = (
        db.query(models.PurchaseRequest, models.Product, models.User.full_name, has_messages, unread)
        .join(models.Product, models.PurchaseRequest.product_id == models.Product.id)
        .join(models.User, models.PurchaseRequest.buyer_id == models.User.id)
        .order_by(models.PurchaseRequest.id.desc())
    )
    # Ended requests stay visible if there is a chat, so that it can still be reported.
    buying = requests.filter(
        models.PurchaseRequest.buyer_id == user.id,
        or_(models.PurchaseRequest.status != "cancelled", has_messages),
    )
    selling = requests.filter(
        models.Product.seller_id == user.id,
        or_(models.PurchaseRequest.status.in_(["waiting", "accepted"]), has_messages),
    )

    def deals(rows, is_buying):
        return [
            {
                "id": request.id,
                "status": request.status,
                "person": product.seller_name if is_buying else buyer,
                "product": product,
                "has_messages": chatted,
                "unread": unread,
            }
            for request, product, buyer, chatted, unread in rows
        ]

    return {"saved": saved.all(), "buying": deals(buying, True), "selling": deals(selling, False)}

@app.post("/api/products/{product_id}/request", status_code=204)
def request_item(product_id: int, user: CurrentUser, db: Db):
    product = lock_product(product_id, db)
    if product.seller_id is None:
        raise HTTPException(409, "This is a sample item, so nobody can sell it to you")
    if product.seller_id == user.id:
        raise HTTPException(409, "This is your own item")
    if product.status == "reserved":
        raise HTTPException(409, "Someone else has already reserved this item")
    if product.status != "for_sale":
        raise HTTPException(409, "This item is no longer for sale")
    if is_blocked(user.id, product.seller_id, db):
        raise HTTPException(409, "You cannot request this item")
    request = db.query(models.PurchaseRequest).filter_by(product_id=product_id, buyer_id=user.id).first()
    if request:
        request.status = "waiting"
    else:
        db.add(models.PurchaseRequest(product_id=product_id, buyer_id=user.id))
    db.commit()

@app.delete("/api/products/{product_id}/request", status_code=204)
def cancel_request(product_id: int, user: CurrentUser, db: Db):
    product = lock_product(product_id, db)
    request = db.query(models.PurchaseRequest).filter_by(product_id=product_id, buyer_id=user.id).first()
    if not request:
        return
    if request.status == "accepted":
        if product.status == "sold":
            raise HTTPException(409, "This item is already sold to you")
        product.status = "for_sale"
    if db.query(models.Message).filter_by(request_id=request.id).first():
        # Deleting it would let someone be rude and then wipe the chat before it is reported.
        request.status = "cancelled"
    else:
        db.delete(request)
    db.commit()

@app.post("/api/products/{product_id}/requests/{request_id}/{answer}", status_code=204)
def answer_request(
    product_id: int, request_id: int, answer: Literal["accept", "decline"], user: CurrentUser, db: Db
):
    product = lock_product(product_id, db, seller=user)
    requests = db.query(models.PurchaseRequest).filter_by(product_id=product_id)
    request = requests.filter_by(id=request_id).first()
    if not request:
        raise HTTPException(404, "The buyer has cancelled this request")
    if product.status == "sold":
        raise HTTPException(409, "This item is already sold")

    if answer == "accept":
        if product.status != "for_sale" or request.status != "waiting":
            raise HTTPException(409, "This request can no longer be accepted")
        requests.update({"status": "declined"})
        request.status = "accepted"
        product.status = "reserved"
    else:
        if request.status == "accepted":
            product.status = "for_sale"
        request.status = "declined"
    db.commit()

@app.post("/api/products/{product_id}/sold", status_code=204)
def mark_as_sold(product_id: int, user: CurrentUser, db: Db):
    product = lock_product(product_id, db, seller=user)
    if product.status != "reserved":
        raise HTTPException(409, "Only a reserved item can be marked as sold")
    product.status = "sold"
    db.commit()


class NewMessage(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

class NewReport(BaseModel):
    reason: Literal["Rude or threatening", "Did not turn up", "Scam or fake item", "Something else"]

def is_blocked(user_id: int, other_id: int, db: Session) -> bool:
    """Whether either of the two has blocked the other."""
    pair = [user_id, other_id]
    return db.query(models.Block).filter(
        models.Block.blocker_id.in_(pair), models.Block.blocked_id.in_(pair)
    ).first() is not None

def find_chat(request_id: int, user: models.User, db: Session, lock: bool = False):
    """The request, its product, and the id of the other person. Only for the two people in it."""
    query = db.query(models.PurchaseRequest).filter_by(id=request_id).populate_existing()
    request = (query.with_for_update() if lock else query).first()
    product = request and db.get(models.Product, request.product_id)
    if not request or user.id not in (request.buyer_id, product.seller_id):
        raise HTTPException(404, "This chat no longer exists")
    return request, product, product.seller_id if user.id == request.buyer_id else request.buyer_id

@app.get("/api/chats/{request_id}")
def read_chat(request_id: int, user: CurrentUser, db: Db, after: int = 0):
    """The messages after the one with id [after]. Marks them as read."""
    request, _, other_id = find_chat(request_id, user, db)
    messages = (
        db.query(models.Message)
        .filter(models.Message.request_id == request_id, models.Message.id > after)
        .order_by(models.Message.id)
        .all()
    )
    reply = {
        "can_send": request.status == "accepted" and not is_blocked(user.id, other_id, db),
        "messages": [
            {"id": m.id, "mine": m.sender_id == user.id, "text": m.text, "sent_at": m.sent_at} for m in messages
        ],
    }
    new = [m for m in messages if m.sender_id != user.id and not m.is_read]
    for message in new:
        message.is_read = True
    if new:
        db.commit()
    return reply

@app.post("/api/chats/{request_id}", status_code=204)
def send_message(request_id: int, message: NewMessage, user: CurrentUser, db: Db):
    # Locked so that messages get their ids in the order they are saved. read_chat relies on that.
    request, _, other_id = find_chat(request_id, user, db, lock=True)
    if request.status != "accepted" or is_blocked(user.id, other_id, db):
        raise HTTPException(409, "This chat is closed")
    db.add(models.Message(request_id=request_id, sender_id=user.id, text=message.text))
    db.commit()

@app.post("/api/chats/{request_id}/report", status_code=204)
def report_person(request_id: int, report: NewReport, user: CurrentUser, db: Db):
    _, product, other_id = find_chat(request_id, user, db)
    chat = (
        db.query(models.Message, models.User.full_name)
        .join(models.User, models.Message.sender_id == models.User.id)
        .filter(models.Message.request_id == request_id)
        .order_by(models.Message.id)
    )
    db.add(models.Report(
        reporter_id=user.id,
        reported_id=other_id,
        reason=report.reason,
        product_name=product.name,
        chat=[{"from": name, "text": m.text, "sent_at": m.sent_at} for m, name in chat],
    ))
    db.commit()

@app.post("/api/chats/{request_id}/block", status_code=204)
def block_person(request_id: int, user: CurrentUser, db: Db):
    """Stops messages and new requests between the two, and ends their unfinished deals."""
    _, _, other_id = find_chat(request_id, user, db)
    db.merge(models.Block(blocker_id=user.id, blocked_id=other_id))

    between_them = or_(
        and_(models.PurchaseRequest.buyer_id == user.id, models.Product.seller_id == other_id),
        and_(models.PurchaseRequest.buyer_id == other_id, models.Product.seller_id == user.id),
    )
    unfinished = models.PurchaseRequest.status.in_(["waiting", "accepted"])
    rows = (
        db.query(models.Product.id)
        .join(models.PurchaseRequest, models.PurchaseRequest.product_id == models.Product.id)
        .filter(between_them, unfinished)
        .distinct()
    )
    # Always in the same order, so two people blocking each other cannot wait on each other forever.
    for product_id in sorted(product_id for product_id, in rows):
        product = lock_product(product_id, db)
        if product.status == "sold":
            continue
        for request in db.query(models.PurchaseRequest).filter(
            models.PurchaseRequest.product_id == product_id,
            models.PurchaseRequest.buyer_id.in_([user.id, other_id]),
            unfinished,
        ):
            if request.status == "accepted":
                product.status = "for_sale"
            request.status = "declined"
    db.commit()


@app.put("/api/saved/{product_id}", status_code=204)
def save_item(product_id: int, user: CurrentUser, db: Db):
    find_product(product_id, db)
    db.merge(models.SavedItem(user_id=user.id, product_id=product_id))
    db.commit()

@app.delete("/api/saved/{product_id}", status_code=204)
def unsave_item(product_id: int, user: CurrentUser, db: Db):
    db.query(models.SavedItem).filter_by(user_id=user.id, product_id=product_id).delete()
    db.commit()


CODE_LIFETIME = 15 * 60
# How long after the last code a new one can be asked for.
SIGNUP_LIFETIME = 60 * 60
MAX_WRONG_TRIES = 5
# Per email address, so nobody can flood someone's inbox or keep guessing with new codes.
MAX_CODES_PER_HOUR = 5
# Stricter, as guessing one of these codes would take over an account.
MAX_RESET_CODES_PER_DAY = 5
SECONDS_BETWEEN_CODES = 60

def password_mark(user: models.User) -> str:
    """In every login, so that changing the password ends the logins from before."""
    return hash_code("password", user.password)[:16]

def access_token_for(user: models.User) -> dict:
    token = create_access_token({
        "sub": user.email,
        "name": user.full_name,
        "uid": user.id,
        "student": user.college_email_confirmed,
        "pwd": password_mark(user),
    })
    return {"access_token": token, "token_type": "bearer"}

def hash_code(token: str, code: str) -> str:
    return hmac.new(SECRET_KEY.encode(), f"{token}:{code}".encode(), hashlib.sha256).hexdigest()

def hash_new_password(password: str) -> str:
    if len(password) < 8:
        raise HTTPException(422, "Use a password of at least 8 characters")
    return get_password_hash(password)

def check_code_limit(email: str, is_reset: bool, db: Session):
    signups, day = models.PendingSignup, 24 * 3600
    db.query(signups).filter(signups.last_sent_at < time.time() - day).delete()
    window, limit, wait = (day, MAX_RESET_CODES_PER_DAY, "tomorrow") if is_reset else (3600, MAX_CODES_PER_HOUR, "in an hour")
    sent = db.query(func.sum(signups.codes_sent)).filter(
        signups.email == email, signups.is_reset == is_reset, signups.last_sent_at >= time.time() - window
    ).scalar() or 0
    if sent >= limit:
        raise HTTPException(429, f"Too many codes were sent to this email. Try again {wait}.")

def send_new_code(signup: models.PendingSignup, db: Session):
    code = f"{secrets.randbelow(1_000_000):06}"
    signup.code_hash = hash_code(signup.token, code)
    signup.codes_sent += 1
    signup.wrong_tries = 0
    signup.last_sent_at = int(time.time())
    # Saved first, as sending can take seconds in which more codes could be asked for.
    db.commit()
    try:
        mail.send_code(signup.email, code, signup.is_reset)
    except OSError as error:
        print(f"Could not send a code: {error!r}", flush=True)
        # A code that never arrived does not count towards the limit.
        signup.codes_sent -= 1
        db.commit()
        raise HTTPException(503, "The email could not be sent. Try again in a moment.")

def find_pending(token: str, db: Session) -> models.PendingSignup:
    """Locks the sign-up, so that guesses sent at the same time are all counted."""
    pending = db.query(models.PendingSignup).filter_by(token=token).with_for_update().first()
    if not pending or pending.last_sent_at < time.time() - SIGNUP_LIFETIME:
        raise HTTPException(400, "This took too long. Go back and start again.")
    return pending

def start_pending(name: str, email: str, password: str, is_reset: bool, db: Session) -> dict:
    """Emails a code. `password` is used once verify_signup gets that code."""
    hashed = hash_new_password(password)
    check_code_limit(email, is_reset, db)
    pending = models.PendingSignup(
        token=secrets.token_urlsafe(32),
        full_name=name,
        email=email,
        password=hashed,
        codes_sent=0,
        is_reset=is_reset,
    )
    db.add(pending)
    send_new_code(pending, db)
    return {"token": pending.token}

@app.post("/api/auth/signup")
def signup(user: SignUpRequest, db: Db):
    """Emails a code. The account is made once verify_signup gets that code."""
    email = user.email.strip().lower()
    # No plus sign: ana+2@college.edu would let one student make many accounts.
    valid = re.fullmatch(r"[a-z0-9._'-]+@([a-z0-9-]+\.)+[a-z0-9-]+", email)
    if COLLEGE_EMAIL_DOMAIN and not (valid and email.endswith(f"@{COLLEGE_EMAIL_DOMAIN}")):
        raise HTTPException(422, f"Use your college email, ending in @{COLLEGE_EMAIL_DOMAIN}")
    if not valid:
        raise HTTPException(422, "Enter a valid email address")
    if db.query(models.User).filter_by(email=email).first():
        raise HTTPException(400, "Email already registered")
    return start_pending(user.name, email, user.password, False, db)

@app.post("/api/auth/reset")
def reset_password(request: ResetRequest, db: Db):
    """Continues like a sign-up: verify_signup sets the new password."""
    email = request.email.strip().lower()
    user = db.query(models.User).filter_by(email=email).first()
    if not user:
        # Says so openly, as signing up does too.
        raise HTTPException(400, "No account uses this email")
    return start_pending(user.full_name or "", email, request.password, True, db)

@app.post("/api/auth/signup/resend", status_code=204)
def resend_code(request: ResendRequest, db: Db):
    pending = find_pending(request.token, db)
    if time.time() - pending.last_sent_at < SECONDS_BETWEEN_CODES:
        raise HTTPException(429, "Wait a minute before asking for another code")
    check_code_limit(pending.email, pending.is_reset, db)
    send_new_code(pending, db)

@app.post("/api/auth/signup/verify")
def verify_signup(request: VerifyRequest, db: Db):
    pending = find_pending(request.token, db)
    if time.time() - pending.last_sent_at > CODE_LIFETIME:
        raise HTTPException(400, "This code has expired. Ask for a new code.")
    if pending.wrong_tries >= MAX_WRONG_TRIES:
        raise HTTPException(400, "Too many wrong tries. Ask for a new code.")
    if not hmac.compare_digest(pending.code_hash, hash_code(pending.token, request.code.strip())):
        pending.wrong_tries += 1
        db.commit()
        raise HTTPException(400, "That code is not right. Check it and try again.")

    if pending.is_reset:
        user = db.query(models.User).filter_by(email=pending.email).first()
        if not user:
            raise HTTPException(400, "No account uses this email")
        user.password = pending.password
        db.delete(pending)
        db.commit()
        return access_token_for(user)

    user = models.User(
        full_name=pending.full_name,
        email=pending.email,
        password=pending.password,
        college_email_confirmed=bool(COLLEGE_EMAIL_DOMAIN) and pending.email.endswith(f"@{COLLEGE_EMAIL_DOMAIN}"),
    )
    db.add(user)
    # Only this one: deleting others with the same email could deadlock. They can no longer succeed, and expire.
    db.delete(pending)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "Email already registered")
    return access_token_for(user)

@app.post("/api/auth/login")
def login(credentials: LoginRequest, db: Db):
    user = db.query(models.User).filter(models.User.email == credentials.email.strip().lower()).first()
    if not user or not verify_password(credentials.password, user.password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return access_token_for(user)
