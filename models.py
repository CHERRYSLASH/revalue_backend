import time

from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, Float, ForeignKey, Integer, String, UniqueConstraint, false, func, select
)
from sqlalchemy.orm import aliased, column_property
from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String)
    email = Column(String, unique=True, index=True)
    password = Column(String)
    college_email_confirmed = Column(Boolean, nullable=False, default=False, server_default=false())

class PendingSignup(Base):
    """Someone who still has to enter the code from their email, to join or to reset their password."""
    __tablename__ = "pending_signups"

    # Known only to the app that signed up, so nobody else can confirm it with their own code.
    token = Column(String, primary_key=True)
    full_name = Column(String, nullable=False)
    email = Column(String, nullable=False, index=True)
    password = Column(String, nullable=False)
    code_hash = Column(String, nullable=False)
    codes_sent = Column(Integer, nullable=False)
    wrong_tries = Column(Integer, nullable=False)
    last_sent_at = Column(BigInteger, nullable=False)
    # True if the account exists and `password` is to replace its old one.
    is_reset = Column(Boolean, nullable=False, default=False, server_default=false())

class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    description = Column(String)
    price = Column(Float)
    stock = Column(Integer, default=0)
    image_url = Column(String)
    size = Column(String)
    condition = Column(String)
    original_price = Column(Float)
    seller_name = Column(String)
    # Empty for the sample products, which have no real seller.
    seller_id = Column(Integer, ForeignKey("users.id"))
    # Paths of all photos. image_url is the first one.
    photos = Column(JSON)
    # for_sale, reserved (a request was accepted), sold, or removed (kept only for its chats).
    status = Column(String, nullable=False, default="for_sale", server_default="for_sale")

_sold = aliased(Product)
Product.seller_sold = column_property(
    select(func.count(_sold.id))
    .where(_sold.seller_id == Product.seller_id, _sold.status == "sold")
    .correlate(Product.__table__)
    .scalar_subquery()
)

class PurchaseRequest(Base):
    __tablename__ = "purchase_requests"
    __table_args__ = (UniqueConstraint("product_id", "buyer_id"),)

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    buyer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # waiting, accepted, declined (by the seller) or cancelled (by the buyer).
    status = Column(String, nullable=False, default="waiting", server_default="waiting")

def _now():
    return int(time.time())

class Message(Base):
    """Part of the chat between the buyer and the seller of one request."""
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True)
    request_id = Column(
        Integer, ForeignKey("purchase_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    text = Column(String, nullable=False)
    # Seconds since 1970, so time zones cannot confuse it.
    sent_at = Column(BigInteger, nullable=False, default=_now)
    # Whether the other person has seen it.
    is_read = Column(Boolean, nullable=False, default=False)

class Block(Base):
    __tablename__ = "blocks"

    blocker_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    blocked_id = Column(Integer, ForeignKey("users.id"), primary_key=True)

class Report(Base):
    """Read them with show_reports.py."""
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True)
    reporter_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    reported_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    reason = Column(String, nullable=False)
    product_name = Column(String)
    # A copy, so it does not depend on the chat still being there.
    chat = Column(JSON, nullable=False)
    sent_at = Column(BigInteger, nullable=False, default=_now)

class SavedItem(Base):
    __tablename__ = "saved_items"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
