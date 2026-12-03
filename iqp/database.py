from __future__ import annotations

import os

import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from iqp.models import Base


load_dotenv()

# Incremente sempre que uma nova migração aditiva for incluída.
DATABASE_SCHEMA_VERSION = 8


def database_url() -> str | None:
    try:
        secret = st.secrets.get("DATABASE_URL")
    except Exception:
        secret = None
    return secret or os.getenv("DATABASE_URL")


def normalize_url(url: str) -> str:
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+psycopg" not in url.split("://", 1)[0]:
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


@st.cache_resource(show_spinner=False)
def get_engine() -> Engine:
    url = database_url()
    if not url:
        raise RuntimeError("DATABASE_URL não configurada")
    if not (url.startswith("postgresql://") or url.startswith("postgres://") or url.startswith("postgresql+psycopg://")):
        raise RuntimeError("O IQP aceita exclusivamente uma conexão PostgreSQL/Neon.")
    return create_engine(
        normalize_url(url),
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=10,
        connect_args={"connect_timeout": 10},
    )


@st.cache_resource(show_spinner=False)
def session_factory():
    return sessionmaker(get_engine(), expire_on_commit=False, class_=Session)


def get_session() -> Session:
    return session_factory()()


@st.cache_resource(show_spinner=False)
def initialize_database(schema_version: int = DATABASE_SCHEMA_VERSION) -> bool:
    """Cria tabelas ausentes e aplica migrações aditivas seguras."""
    _ = schema_version  # Faz a versão participar da chave do cache do Streamlit.
    engine = get_engine()
    Base.metadata.create_all(engine)
    # Migrações incrementais: somente ADD COLUMN, nunca removem dados.
    migrations = {
        "employees": {
            "work_schedule": "VARCHAR(120) DEFAULT '08:00–18:00' NOT NULL",
            "expected_lunch_minutes": "INTEGER DEFAULT 60 NOT NULL",
        },
        "daily_records": {
            "scoring_snapshot": "JSONB DEFAULT '{}'::jsonb NOT NULL",
            "evaluated": "BOOLEAN DEFAULT TRUE NOT NULL",
            "day_type": "VARCHAR(30) DEFAULT 'completa' NOT NULL",
            "expected_punches": "INTEGER DEFAULT 4 NOT NULL",
            "lunch_start": "TIME NULL",
            "lunch_end": "TIME NULL",
        },
        "company_settings": {
            "scoring_version": "INTEGER DEFAULT 1 NOT NULL",
        },
    }
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, columns in migrations.items():
            if table not in inspector.get_table_names():
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for column, definition in columns.items():
                if column not in existing:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}'))
        if "daily_records" in inspector.get_table_names():
            score_column = next((column for column in inspector.get_columns("daily_records") if column["name"] == "score"), None)
            score_type = str(score_column["type"]).upper() if score_column else ""
            if not any(name in score_type for name in ("DOUBLE", "REAL", "FLOAT", "NUMERIC", "DECIMAL")):
                conn.execute(text('ALTER TABLE "daily_records" ALTER COLUMN "score" TYPE DOUBLE PRECISION USING "score"::double precision'))
    return True

