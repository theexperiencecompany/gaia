"""The declarative base, in a leaf module so app.db.postgresql can import every model."""

from sqlalchemy.orm import declarative_base

Base = declarative_base()
