from sqlalchemy import JSON, Column, Float, ForeignKey, Integer, String
from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String)
    email = Column(String, unique=True, index=True)
    password = Column(String)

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

class SavedItem(Base):
    __tablename__ = "saved_items"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
