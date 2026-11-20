"""auth hub

Revision ID: 0003_auth_hub
Revises: 0002_security_foundation
Create Date: 2026-05-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_auth_hub"
down_revision: str | None = "0002_security_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auth_hub_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("email_normalized", sa.String(length=320), nullable=False),
        sa.Column("contour", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("password_hash", sa.String(length=512), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "contour IN ('admin_panel')",
            name=op.f("ck_auth_hub_accounts_auth_hub_accounts_contour_allowed"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'pending_setup', 'inactive')",
            name=op.f("ck_auth_hub_accounts_auth_hub_accounts_status_allowed"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_hub_accounts")),
    )
    op.create_index("ix_auth_hub_accounts_email", "auth_hub_accounts", ["email_normalized"])
    op.create_index(
        "ix_auth_hub_accounts_email_contour",
        "auth_hub_accounts",
        ["email_normalized", "contour"],
        unique=True,
    )

    op.create_table(
        "auth_hub_password_setup_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("contour", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "contour IN ('admin_panel')",
            name=op.f(
                "ck_auth_hub_password_setup_tokens_auth_hub_password_setup_tokens_contour_allowed"
            ),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_hub_password_setup_tokens")),
    )
    op.create_index(
        "ix_auth_hub_password_setup_tokens_token_hash",
        "auth_hub_password_setup_tokens",
        ["token_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_auth_hub_password_setup_tokens_token_hash",
        table_name="auth_hub_password_setup_tokens",
    )
    op.drop_table("auth_hub_password_setup_tokens")
    op.drop_index("ix_auth_hub_accounts_email_contour", table_name="auth_hub_accounts")
    op.drop_index("ix_auth_hub_accounts_email", table_name="auth_hub_accounts")
    op.drop_table("auth_hub_accounts")
