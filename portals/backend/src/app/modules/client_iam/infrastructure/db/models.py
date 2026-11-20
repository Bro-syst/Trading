from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base


class ClientAccountModel(Base):
    __tablename__ = "client_accounts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'blocked', 'archived')",
            name="client_accounts_status_allowed",
        ),
        Index(
            "ix_client_accounts_status_created_id",
            "status",
            "created_at",
            "id",
        ),
        Index("uq_client_accounts_trading_workspace", text("(1)"), unique=True),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ClientUserModel(Base):
    __tablename__ = "client_users"
    __table_args__ = (
        CheckConstraint(
            "role_code IN ('client_admin', 'client_user')",
            name="client_users_role_allowed",
        ),
        CheckConstraint(
            "status IN ('active', 'blocked', 'archived')",
            name="client_users_status_allowed",
        ),
        CheckConstraint(
            "failed_login_attempts >= 0",
            name="client_users_failed_login_attempts_nonnegative",
        ),
        CheckConstraint(
            "totp_enabled = false OR totp_secret IS NOT NULL",
            name="client_users_totp_enabled_requires_secret",
        ),
        CheckConstraint(
            "totp_secret IS NULL OR totp_secret ~ "
            "'^sp2:[0-9a-f]{16}:[A-Za-z0-9_-]{39,}$'",
            name="client_users_totp_secret_aead",
        ),
        Index(
            "ix_client_users_email_normalized",
            "email_normalized",
            unique=True,
        ),
        Index(
            "ix_client_users_account_status_created_id",
            "client_account_id",
            "status",
            "created_at",
            "id",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    client_account_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("client_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    email_normalized: Mapped[str] = mapped_column(String(320), nullable=False)
    role_code: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    totp_secret: Mapped[str | None] = mapped_column(String(512), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ClientTOTPEnrollmentModel(Base):
    __tablename__ = "client_totp_enrollments"
    __table_args__ = (
        CheckConstraint(
            "secret ~ '^sp2:[0-9a-f]{16}:[A-Za-z0-9_-]{39,}$'",
            name="client_totp_enrollments_secret_aead",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="client_totp_enrollments_expiry_after_creation",
        ),
        CheckConstraint(
            "NOT (confirmed_at IS NOT NULL AND invalidated_at IS NOT NULL)",
            name="client_totp_enrollments_one_terminal_state",
        ),
        Index(
            "uq_client_totp_enrollments_pending_user",
            "client_user_id",
            unique=True,
            postgresql_where=text("confirmed_at IS NULL AND invalidated_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    client_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("client_users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    secret: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClientTOTPLoginChallengeModel(Base):
    __tablename__ = "client_totp_login_challenges"
    __table_args__ = (
        CheckConstraint(
            "expires_at > created_at",
            name="client_totp_login_challenges_expiry_after_creation",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="client_totp_login_challenges_attempts_nonnegative",
        ),
        CheckConstraint(
            "max_attempts > 0",
            name="client_totp_login_challenges_max_attempts_positive",
        ),
        CheckConstraint(
            "attempt_count <= max_attempts",
            name="client_totp_login_challenges_attempts_bounded",
        ),
        CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND invalidated_at IS NOT NULL)",
            name="client_totp_login_challenges_one_terminal_state",
        ),
        Index(
            "uq_client_totp_login_challenges_current_user",
            "client_user_id",
            unique=True,
            postgresql_where=text("consumed_at IS NULL AND invalidated_at IS NULL"),
        ),
        Index(
            "ix_client_totp_login_challenges_user_expires",
            "client_user_id",
            "expires_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    client_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("client_users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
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


class ClientAdminIdempotencyRecordModel(Base):
    __tablename__ = "client_admin_idempotency_records"
    __table_args__ = (
        CheckConstraint(
            "operation_code IN ('create_client_account', 'add_client_user')",
            name="client_admin_idempotency_operation_allowed",
        ),
        CheckConstraint(
            "idempotency_key_hash ~ '^[0-9a-f]{64}$'",
            name="client_admin_idempotency_key_hash_sha256",
        ),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name="client_admin_idempotency_fingerprint_hmac_sha256",
        ),
        CheckConstraint(
            "success_http_status = 201",
            name="client_admin_idempotency_success_status_created",
        ),
        CheckConstraint(
            "jsonb_typeof(response_json) = 'object'",
            name="client_admin_idempotency_response_object",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="client_admin_idempotency_expiry_after_creation",
        ),
        UniqueConstraint(
            "admin_actor_id",
            "operation_code",
            "idempotency_key_hash",
            name="uq_client_admin_idempotency_actor_operation_key",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    admin_actor_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("admin_users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    operation_code: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    success_http_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
