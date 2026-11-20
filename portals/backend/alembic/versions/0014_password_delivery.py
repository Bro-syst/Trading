"""Protected password delivery outbox.

Revision ID: 0014_password_delivery
Revises: 0013_totp_secret_aead
Create Date: 2026-08-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0014_password_delivery"
down_revision: str | None = "0013_totp_secret_aead"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "auth_hub_password_setup_tokens",
        sa.Column("purpose", sa.String(length=16), nullable=True),
    )
    op.execute(
        "UPDATE auth_hub_password_setup_tokens SET purpose = 'reset' "
        "WHERE purpose IS NULL"
    )
    op.alter_column(
        "auth_hub_password_setup_tokens",
        "purpose",
        existing_type=sa.String(length=16),
        nullable=False,
    )
    op.create_check_constraint(
        op.f("ck_auth_hub_password_setup_tokens_purpose_allowed"),
        "auth_hub_password_setup_tokens",
        "purpose IN ('setup', 'reset')",
    )

    additions = (
        sa.Column("password_token_id", sa.Uuid(), nullable=True),
        sa.Column("contour", sa.String(length=32), nullable=True),
        sa.Column("purpose", sa.String(length=16), nullable=True),
        sa.Column("protected_capability", sa.Text(), nullable=True),
        sa.Column("claim_token", sa.Uuid(), nullable=True),
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    for column in additions:
        op.add_column("email_outbox_messages", column)

    op.execute(
        "UPDATE email_outbox_messages SET status = 'dead_letter', "
        "last_error_code = 'LEGACY_CAPABILITY_UNAVAILABLE', "
        "dead_lettered_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
        "WHERE status NOT IN ('sent', 'dead_letter')"
    )
    op.execute(
        "UPDATE email_outbox_messages SET status = 'dead_letter', "
        "dead_lettered_at = COALESCE(dead_lettered_at, CURRENT_TIMESTAMP), "
        "updated_at = CURRENT_TIMESTAMP WHERE status = 'dead'"
    )
    op.create_foreign_key(
        op.f("fk_email_outbox_messages_password_token_id_auth_hub_password_setup_tokens"),
        "email_outbox_messages",
        "auth_hub_password_setup_tokens",
        ["password_token_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_status_allowed"),
        "email_outbox_messages",
        "status IN ('pending', 'retry', 'sent', 'dead_letter')",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_attempts_non_negative"),
        "email_outbox_messages",
        "dispatch_attempts >= 0",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_contour_allowed"),
        "email_outbox_messages",
        "contour IS NULL OR contour IN ('admin_panel', 'client_panel')",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_purpose_allowed"),
        "email_outbox_messages",
        "purpose IS NULL OR purpose IN ('setup', 'reset')",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_capability_envelope"),
        "email_outbox_messages",
        "protected_capability IS NULL OR "
        "protected_capability ~ '^pd1:[0-9a-f]{16}:[A-Za-z0-9_-]+$'",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_deliverable_fields"),
        "email_outbox_messages",
        "status IN ('sent', 'dead_letter') OR "
        "(password_token_id IS NOT NULL AND contour IS NOT NULL AND "
        "purpose IS NOT NULL AND template_key IS NOT NULL AND "
        "protected_capability IS NOT NULL AND next_attempt_at IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_terminal_without_lease"),
        "email_outbox_messages",
        "status NOT IN ('sent', 'dead_letter') OR "
        "(claim_token IS NULL AND claimed_by IS NULL AND claimed_at IS NULL "
        "AND claim_until IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_email_outbox_messages_email_outbox_lease_consistent"),
        "email_outbox_messages",
        "(claim_token IS NULL AND claimed_by IS NULL AND claimed_at IS NULL "
        "AND claim_until IS NULL) OR "
        "(claim_token IS NOT NULL AND claimed_by IS NOT NULL AND "
        "claimed_at IS NOT NULL AND claim_until IS NOT NULL)",
    )
    op.create_index(
        "ix_email_outbox_messages_delivery_eligible",
        "email_outbox_messages",
        ["status", "next_attempt_at", "claim_until", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    connection = op.get_bind()
    protected_count = connection.execute(
        sa.text(
            "SELECT COUNT(*) FROM email_outbox_messages "
            "WHERE protected_capability IS NOT NULL"
        )
    ).scalar_one()
    if protected_count:
        raise RuntimeError(
            "Cannot downgrade 0014_password_delivery while protected deliveries exist."
        )
    op.drop_index(
        "ix_email_outbox_messages_delivery_eligible",
        table_name="email_outbox_messages",
    )
    for name in (
        "email_outbox_lease_consistent",
        "email_outbox_terminal_without_lease",
        "email_outbox_deliverable_fields",
        "email_outbox_capability_envelope",
        "email_outbox_purpose_allowed",
        "email_outbox_contour_allowed",
        "email_outbox_attempts_non_negative",
        "email_outbox_status_allowed",
    ):
        op.drop_constraint(
            op.f(f"ck_email_outbox_messages_{name}"),
            "email_outbox_messages",
            type_="check",
        )
    op.drop_constraint(
        op.f("fk_email_outbox_messages_password_token_id_auth_hub_password_setup_tokens"),
        "email_outbox_messages",
        type_="foreignkey",
    )
    for column in (
        "updated_at",
        "dead_lettered_at",
        "last_error_code",
        "claim_until",
        "claimed_at",
        "claimed_by",
        "claim_token",
        "protected_capability",
        "purpose",
        "contour",
        "password_token_id",
    ):
        op.drop_column("email_outbox_messages", column)
    op.drop_constraint(
        op.f("ck_auth_hub_password_setup_tokens_purpose_allowed"),
        "auth_hub_password_setup_tokens",
        type_="check",
    )
    op.drop_column("auth_hub_password_setup_tokens", "purpose")
