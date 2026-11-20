from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base


class EmailOutboxMessageModel(Base):
    __tablename__ = "email_outbox_messages"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'retry', 'sent', 'dead_letter')",
            name="email_outbox_status_allowed",
        ),
        CheckConstraint(
            "dispatch_attempts >= 0",
            name="email_outbox_attempts_non_negative",
        ),
        CheckConstraint(
            "contour IS NULL OR contour IN ('admin_panel', 'client_panel')",
            name="email_outbox_contour_allowed",
        ),
        CheckConstraint(
            "purpose IS NULL OR purpose IN ('setup', 'reset')",
            name="email_outbox_purpose_allowed",
        ),
        CheckConstraint(
            "protected_capability IS NULL OR "
            "protected_capability ~ '^pd1:[0-9a-f]{16}:[A-Za-z0-9_-]+$'",
            name="email_outbox_capability_envelope",
        ),
        CheckConstraint(
            "status IN ('sent', 'dead_letter') OR "
            "(password_token_id IS NOT NULL AND contour IS NOT NULL AND "
            "purpose IS NOT NULL AND template_key IS NOT NULL AND "
            "protected_capability IS NOT NULL AND next_attempt_at IS NOT NULL)",
            name="email_outbox_deliverable_fields",
        ),
        CheckConstraint(
            "status NOT IN ('sent', 'dead_letter') OR "
            "(claim_token IS NULL AND claimed_by IS NULL AND claimed_at IS NULL "
            "AND claim_until IS NULL)",
            name="email_outbox_terminal_without_lease",
        ),
        CheckConstraint(
            "(claim_token IS NULL AND claimed_by IS NULL AND claimed_at IS NULL "
            "AND claim_until IS NULL) OR "
            "(claim_token IS NOT NULL AND claimed_by IS NOT NULL AND "
            "claimed_at IS NOT NULL AND claim_until IS NOT NULL)",
            name="email_outbox_lease_consistent",
        ),
        Index("ix_email_outbox_messages_status_created", "status", "created_at"),
        Index(
            "ix_email_outbox_messages_delivery_eligible",
            "status",
            "next_attempt_at",
            "claim_until",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    recipient_email: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str] = mapped_column(String(512), nullable=False)
    body_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    template_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    template_context: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    dispatch_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    password_token_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("auth_hub_password_setup_tokens.id", ondelete="SET NULL"),
        nullable=True,
    )
    contour: Mapped[str | None] = mapped_column(String(32), nullable=True)
    purpose: Mapped[str | None] = mapped_column(String(16), nullable=True)
    protected_capability: Mapped[str | None] = mapped_column(Text, nullable=True)
    claim_token: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
