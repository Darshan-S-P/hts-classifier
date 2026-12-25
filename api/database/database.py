import os

from dotenv import load_dotenv
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine

load_dotenv()

# No pool: many short-lived servers share the few connections the database allows
engine = create_engine(os.environ["DATABASE_URL"].replace("postgres://", "postgresql://", 1), poolclass=NullPool)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
