from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base


class AuthHubAccountModel(Base):
    __tablename__ = "auth_hub_accounts"
    __table_args__ = (
        CheckConstraint(
            "contour IN ('admin_panel', 'client_panel')",
            name="auth_hub_accounts_contour_allowed",
        ),
        CheckConstraint(
            "status IN ('active', 'pending_setup', 'inactive')",
            name="auth_hub_accounts_status_allowed",
        ),
        Index("ix_auth_hub_accounts_email", "email_normalized"),
        Index(
            "ix_auth_hub_accounts_email_contour",
            "email_normalized",
            "contour",
            unique=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    email_normalized: Mapped[str] = mapped_column(String(320), nullable=False)
    contour: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_setup")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthHubPasswordSetupTokenModel(Base):
    __tablename__ = "auth_hub_password_setup_tokens"
    __table_args__ = (
        CheckConstraint(
            "contour IN ('admin_panel', 'client_panel')",
            name="auth_hub_password_setup_tokens_contour_allowed",
        ),
        CheckConstraint(
            "purpose IN ('setup', 'reset')",
            name="auth_hub_password_setup_tokens_purpose_allowed",
        ),
        Index("ix_auth_hub_password_setup_tokens_token_hash", "token_hash", unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    contour: Mapped[str] = mapped_column(String(32), nullable=False)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False, default="setup")
    subject_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
