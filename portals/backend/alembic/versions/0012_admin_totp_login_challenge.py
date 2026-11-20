"""Admin TOTP login challenges.

Revision ID: 0012_admin_totp_challenge
Revises: 0011_client_admin_idempotency
Create Date: 2026-08-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012_admin_totp_challenge"
down_revision: str | None = "0011_client_admin_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DOWNGRADE_ERROR = (
    "Cannot downgrade 0012_admin_totp_challenge while Admin TOTP login "
    "challenge data exists."
)


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_admin_users_admin_users_totp_enabled_requires_secret"),
        "admin_users",
        "totp_enabled = false OR totp_secret IS NOT NULL",
    )
    op.create_table(
        "admin_totp_login_challenges",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "expires_at > created_at",
            name=op.f(
                "ck_admin_totp_login_challenges_"
                "admin_totp_login_challenges_expiry_after_creation"
            ),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name=op.f(
                "ck_admin_totp_login_challenges_"
                "admin_totp_login_challenges_attempts_nonnegative"
            ),
        ),
        sa.CheckConstraint(
            "max_attempts > 0",
            name=op.f(
                "ck_admin_totp_login_challenges_"
                "admin_totp_login_challenges_max_attempts_positive"
            ),
        ),
        sa.CheckConstraint(
            "attempt_count <= max_attempts",
            name=op.f(
                "ck_admin_totp_login_challenges_"
                "admin_totp_login_challenges_attempts_bounded"
            ),
        ),
        sa.CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND invalidated_at IS NOT NULL)",
            name=op.f(
                "ck_admin_totp_login_challenges_"
                "admin_totp_login_challenges_one_terminal_state"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["admin_users.id"],
            name=op.f(
                "fk_admin_totp_login_challenges_admin_id_admin_users"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "id", name=op.f("pk_admin_totp_login_challenges")
        ),
        sa.UniqueConstraint(
            "token_hash",
            name=op.f("uq_admin_totp_login_challenges_token_hash"),
        ),
    )
    op.create_index(
        "uq_admin_totp_login_challenges_current_admin",
        "admin_totp_login_challenges",
        ["admin_id"],
        unique=True,
        postgresql_where=sa.text(
            "consumed_at IS NULL AND invalidated_at IS NULL"
        ),
    )
    op.create_index(
        "ix_admin_totp_login_challenges_admin_expires",
        "admin_totp_login_challenges",
        ["admin_id", "expires_at"],
        unique=False,
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM admin_totp_login_challenges)")
    ).scalar_one():
        raise RuntimeError(_DOWNGRADE_ERROR)
    op.drop_index(
        "ix_admin_totp_login_challenges_admin_expires",
        table_name="admin_totp_login_challenges",
    )
    op.drop_index(
        "uq_admin_totp_login_challenges_current_admin",
        table_name="admin_totp_login_challenges",
        postgresql_where=sa.text(
            "consumed_at IS NULL AND invalidated_at IS NULL"
        ),
    )
    op.drop_table("admin_totp_login_challenges")
    op.drop_constraint(
        op.f("ck_admin_users_admin_users_totp_enabled_requires_secret"),
        "admin_users",
        type_="check",
    )
