import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import registry, sessionmaker, relationship

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

def db_url():
    return URL.create(
        "postgresql+psycopg", username=os.getenv("DB_USER", "hotel_app"),
        password=os.getenv("DB_PASSWORD", ""), host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5432")), database=os.getenv("DB_NAME", "hotel_complex"),
    )

engine = create_engine(db_url(), pool_pre_ping=True)
Session = sessionmaker(bind=engine, expire_on_commit=False)
mapper_registry = registry()
metadata = MetaData()
MODELS = {}

TABLES = {
    "buildings": "Building", "room_categories": "RoomCategory", "rooms": "Room",
    "seasons": "Season", "tariffs": "Tariff", "guests": "Guest",
    "guest_documents": "GuestDocument", "bookings": "Booking", "stays": "Stay",
    "services": "Service", "provided_services": "ProvidedService",
    "invoices": "Invoice", "payments": "Payment", "room_tasks": "RoomTask",
    "employees": "Employee", "app_users": "User", "audit_log": "AuditLog",
}

def init_models():
    """SQLAlchemy imperative mapping: классы отображаются на таблицы PostgreSQL."""
    if MODELS:
        return MODELS
    metadata.reflect(bind=engine, only=list(TABLES))
    classes = {name: type(cls, (), {}) for name, cls in TABLES.items()}
    for name, cls in classes.items():
        props = {}
        if name == "bookings":
            props = {"guest": relationship(classes["guests"]), "room": relationship(classes["rooms"])}
        elif name == "stays":
            props = {"booking": relationship(classes["bookings"])}
        elif name == "provided_services":
            props = {"stay": relationship(classes["stays"]), "service": relationship(classes["services"])}
        elif name == "invoices":
            props = {"stay": relationship(classes["stays"])}
        mapper_registry.map_imperatively(cls, metadata.tables[name], properties=props)
    MODELS.update(classes)
    return MODELS

def actor(session, username):
    session.execute(text("SELECT set_config('hotel.actor', :actor, true)"), {"actor": username})
