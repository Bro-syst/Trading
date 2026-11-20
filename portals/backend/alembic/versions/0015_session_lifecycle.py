"""Add shared idle-session and revocation-reason lifecycle fields.

Revision ID: 0015_session_lifecycle
Revises: 0014_password_delivery
Create Date: 2026-08-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0015_session_lifecycle"
down_revision: str | None = "0014_password_delivery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        op.f(
            "fk_email_outbox_messages_password_token_id_"
            "auth_hub_password_setup_tokens"
        ),
        "email_outbox_messages",
        type_="foreignkey",
    )
    op.create_foreign_key(
        op.f(
            "fk_email_outbox_messages_password_token_id_"
            "auth_hub_password_setup_tokens"
        ),
        "email_outbox_messages",
        "auth_hub_password_setup_tokens",
        ["password_token_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "auth_sessions",
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "auth_sessions",
        sa.Column("revocation_reason", sa.String(length=64), nullable=True),
    )
    op.execute(
        "UPDATE auth_sessions SET idle_expires_at = expires_at "
        "WHERE idle_expires_at IS NULL"
    )
    op.execute(
        "UPDATE auth_sessions SET last_seen_at = created_at "
        "WHERE last_seen_at IS NULL"
    )
    op.execute(
        "UPDATE auth_sessions SET revocation_reason = 'legacy_revoked' "
        "WHERE revoked_at IS NOT NULL AND revocation_reason IS NULL"
    )
    op.alter_column(
        "auth_sessions",
        "idle_expires_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
    op.alter_column(
        "auth_sessions",
        "last_seen_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
    op.create_check_constraint(
        op.f("ck_auth_sessions_auth_sessions_revocation_reason_consistent"),
        "auth_sessions",
        "(revoked_at IS NULL AND revocation_reason IS NULL) OR "
        "(revoked_at IS NOT NULL AND revocation_reason IS NOT NULL)",
    )
    op.create_index(
        "ix_auth_sessions_idle_expires_at",
        "auth_sessions",
        ["idle_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_auth_sessions_revoked_at",
        "auth_sessions",
        ["revoked_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_auth_sessions_revoked_at", table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_idle_expires_at", table_name="auth_sessions")
    op.drop_constraint(
        op.f("ck_auth_sessions_auth_sessions_revocation_reason_consistent"),
        "auth_sessions",
        type_="check",
    )
    op.alter_column(
        "auth_sessions",
        "last_seen_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )
    op.drop_column("auth_sessions", "revocation_reason")
    op.drop_column("auth_sessions", "idle_expires_at")
    op.drop_constraint(
        op.f(
            "fk_email_outbox_messages_password_token_id_"
            "auth_hub_password_setup_tokens"
        ),
        "email_outbox_messages",
        type_="foreignkey",
    )
    op.create_foreign_key(
        op.f(
            "fk_email_outbox_messages_password_token_id_"
            "auth_hub_password_setup_tokens"
        ),
        "email_outbox_messages",
        "auth_hub_password_setup_tokens",
        ["password_token_id"],
        ["id"],
        ondelete="CASCADE",
    )
