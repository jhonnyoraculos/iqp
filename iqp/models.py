from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Employee(TimestampMixin, Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    registration: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(100), default="")
    department: Mapped[str] = mapped_column(String(100), default="")
    category: Mapped[str] = mapped_column(String(30), default="outros")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    workdays: Mapped[list] = mapped_column(JSONB, default=lambda: [0, 1, 2, 3, 4])
    expected_lunch_minutes: Mapped[int] = mapped_column(Integer, default=60)
    work_schedule: Mapped[str] = mapped_column(String(120), default="08:00–18:00")

    records: Mapped[list["DailyRecord"]] = relationship(back_populates="employee")


class ScoreRule(TimestampMixin, Base):
    __tablename__ = "score_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    effective_from: Mapped[date] = mapped_column(Date, unique=True, index=True)
    base_scores: Mapped[dict] = mapped_column(JSONB)
    lunch_penalties: Mapped[dict] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ClassificationRule(TimestampMixin, Base):
    __tablename__ = "classification_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    effective_from: Mapped[date] = mapped_column(Date, unique=True, index=True)
    ranges: Mapped[dict] = mapped_column(JSONB)


class DailyRecord(TimestampMixin, Base):
    __tablename__ = "daily_records"
    __table_args__ = (UniqueConstraint("employee_id", "record_date", name="uq_employee_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="RESTRICT"), index=True)
    record_date: Mapped[date] = mapped_column(Date, index=True)
    day_type: Mapped[str] = mapped_column(String(30), default="completa")
    punch_entry: Mapped[bool] = mapped_column(Boolean, default=False)
    punch_lunch_out: Mapped[bool] = mapped_column(Boolean, default=False)
    punch_lunch_in: Mapped[bool] = mapped_column(Boolean, default=False)
    punch_exit: Mapped[bool] = mapped_column(Boolean, default=False)
    lunch_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    lunch_end: Mapped[time | None] = mapped_column(Time, nullable=True)
    lunch_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="inconsistente", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    justification: Mapped[str] = mapped_column(Text, default="")
    justification_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    correct_punches: Mapped[int] = mapped_column(Integer, default=0)
    missing_punches: Mapped[int] = mapped_column(Integer, default=0)
    expected_punches: Mapped[int] = mapped_column(Integer, default=4)
    evaluated: Mapped[bool] = mapped_column(Boolean, default=True)
    score_rule_id: Mapped[int | None] = mapped_column(ForeignKey("score_rules.id"), nullable=True)
    scoring_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)

    employee: Mapped[Employee] = relationship(back_populates="records")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    entity: Mapped[str] = mapped_column(String(60), index=True)
    entity_id: Mapped[str] = mapped_column(String(60), default="")
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    profile: Mapped[str] = mapped_column(String(30), default="visualizador")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class RememberedSession(Base):
    __tablename__ = "remembered_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CompanySettings(TimestampMixin, Base):
    __tablename__ = "company_settings"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    company_name: Mapped[str] = mapped_column(String(180), default="Minha empresa")
    default_lunch_minutes: Mapped[int] = mapped_column(Integer, default=60)
    default_schedule: Mapped[str] = mapped_column(String(120), default="08:00–18:00")
    scoring_version: Mapped[int] = mapped_column(Integer, default=1)
    logo: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    logo_mime: Mapped[str | None] = mapped_column(String(80), nullable=True)

