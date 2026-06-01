import os
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

# Docker feeds this URL directly into our environment variables via docker-compose
# Environment variables should be the single source of truth for infrastructure locations.
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is not set!")

# The Engine is the core portal that communicates with the Postgres instance
engine = create_engine(DATABASE_URL)

# Each request to our API will get its own temporary database session
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Base class that our database models will inherit from
Base = declarative_base()

# Dependency injector function to safely open and close DB connections per request
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()