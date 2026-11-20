from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base


class AdminUserModel(Base):
    __tablename__ = "admin_users"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'blocked', 'archived')",
            name="admin_users_status_allowed",
        ),
        CheckConstraint(
            "totp_enabled = false OR totp_secret IS NOT NULL",
            name="admin_users_totp_enabled_requires_secret",
        ),
        CheckConstraint(
            "totp_secret IS NULL OR totp_secret ~ "
            "'^sp2:[0-9a-f]{16}:[A-Za-z0-9_-]{39,}$'",
            name="admin_users_totp_secret_aead",
        ),
        Index("ix_admin_users_email_normalized", "email_normalized", unique=True),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    email_normalized: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False, default="platform_admin")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    totp_secret: Mapped[str | None] = mapped_column(String(512), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminTOTPEnrollmentModel(Base):
    __tablename__ = "admin_totp_enrollments"
    __table_args__ = (
        CheckConstraint(
            "secret ~ '^sp2:[0-9a-f]{16}:[A-Za-z0-9_-]{39,}$'",
            name="admin_totp_enrollments_secret_aead",
        ),
        Index("ix_admin_totp_enrollments_admin_id", "admin_id"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    admin_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    secret: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminTOTPLoginChallengeModel(Base):
    __tablename__ = "admin_totp_login_challenges"
    __table_args__ = (
        CheckConstraint(
            "expires_at > created_at",
            name="admin_totp_login_challenges_expiry_after_creation",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="admin_totp_login_challenges_attempts_nonnegative",
        ),
        CheckConstraint(
            "max_attempts > 0",
            name="admin_totp_login_challenges_max_attempts_positive",
        ),
        CheckConstraint(
            "attempt_count <= max_attempts",
            name="admin_totp_login_challenges_attempts_bounded",
        ),
        CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND invalidated_at IS NOT NULL)",
            name="admin_totp_login_challenges_one_terminal_state",
        ),
        Index(
            "uq_admin_totp_login_challenges_current_admin",
            "admin_id",
            unique=True,
            postgresql_where=text("consumed_at IS NULL AND invalidated_at IS NULL"),
        ),
        Index(
            "ix_admin_totp_login_challenges_admin_expires",
            "admin_id",
            "expires_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
        server_default=text("gen_random_uuid()"),
    )
    admin_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("admin_users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
