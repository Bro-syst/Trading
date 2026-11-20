"""Client TOTP enrollment and login challenge.

Revision ID: 0010_client_totp_challenge
Revises: 0009_client_identity
Create Date: 2026-08-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_client_totp_challenge"
down_revision: str | None = "0009_client_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CLIENT_TOTP_DOWNGRADE_ERROR = (
    "Cannot downgrade 0010_client_totp_challenge while Client TOTP data exists."
)


def upgrade() -> None:
    op.add_column(
        "client_users",
        sa.Column("totp_secret", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "client_users",
        sa.Column(
            "totp_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_client_users_client_users_totp_enabled_requires_secret"),
        "client_users",
        "totp_enabled = false OR totp_secret IS NOT NULL",
    )

    op.create_table(
        "client_totp_enrollments",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("client_user_id", sa.Uuid(), nullable=False),
        sa.Column("secret", sa.String(length=512), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "expires_at > created_at",
            name=op.f(
                "ck_client_totp_enrollments_"
                "client_totp_enrollments_expiry_after_creation"
            ),
        ),
        sa.CheckConstraint(
            "NOT (confirmed_at IS NOT NULL AND invalidated_at IS NOT NULL)",
            name=op.f(
                "ck_client_totp_enrollments_"
                "client_totp_enrollments_one_terminal_state"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["client_user_id"],
            ["client_users.id"],
            name=op.f(
                "fk_client_totp_enrollments_client_user_id_client_users"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_client_totp_enrollments")),
    )
    op.create_index(
        "uq_client_totp_enrollments_pending_user",
        "client_totp_enrollments",
        ["client_user_id"],
        unique=True,
        postgresql_where=sa.text(
            "confirmed_at IS NULL AND invalidated_at IS NULL"
        ),
    )

    op.create_table(
        "client_totp_login_challenges",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("client_user_id", sa.Uuid(), nullable=False),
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
                "ck_client_totp_login_challenges_"
                "client_totp_login_challenges_expiry_after_creation"
            ),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name=op.f(
                "ck_client_totp_login_challenges_"
                "client_totp_login_challenges_attempts_nonnegative"
            ),
        ),
        sa.CheckConstraint(
            "max_attempts > 0",
            name=op.f(
                "ck_client_totp_login_challenges_"
                "client_totp_login_challenges_max_attempts_positive"
            ),
        ),
        sa.CheckConstraint(
            "attempt_count <= max_attempts",
            name=op.f(
                "ck_client_totp_login_challenges_"
                "client_totp_login_challenges_attempts_bounded"
            ),
        ),
        sa.CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND invalidated_at IS NOT NULL)",
            name=op.f(
                "ck_client_totp_login_challenges_"
                "client_totp_login_challenges_one_terminal_state"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["client_user_id"],
            ["client_users.id"],
            name=op.f(
                "fk_client_totp_login_challenges_client_user_id_client_users"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "id", name=op.f("pk_client_totp_login_challenges")
        ),
        sa.UniqueConstraint(
            "token_hash",
            name=op.f("uq_client_totp_login_challenges_token_hash"),
        ),
    )
    op.create_index(
        "uq_client_totp_login_challenges_current_user",
        "client_totp_login_challenges",
        ["client_user_id"],
        unique=True,
        postgresql_where=sa.text(
            "consumed_at IS NULL AND invalidated_at IS NULL"
        ),
    )
    op.create_index(
        "ix_client_totp_login_challenges_user_expires",
        "client_totp_login_challenges",
        ["client_user_id", "expires_at"],
        unique=False,
    )


def downgrade() -> None:
    connection = op.get_bind()
    has_totp_data = connection.execute(
        sa.text(
            "SELECT "
            "EXISTS (SELECT 1 FROM client_users WHERE totp_enabled = true) OR "
            "EXISTS (SELECT 1 FROM client_totp_enrollments) OR "
            "EXISTS (SELECT 1 FROM client_totp_login_challenges)"
        )
    ).scalar_one()
    if has_totp_data:
        raise RuntimeError(_CLIENT_TOTP_DOWNGRADE_ERROR)

    op.drop_index(
        "ix_client_totp_login_challenges_user_expires",
        table_name="client_totp_login_challenges",
    )
    op.drop_index(
        "uq_client_totp_login_challenges_current_user",
        table_name="client_totp_login_challenges",
        postgresql_where=sa.text(
            "consumed_at IS NULL AND invalidated_at IS NULL"
        ),
    )
    op.drop_table("client_totp_login_challenges")
    op.drop_index(
        "uq_client_totp_enrollments_pending_user",
        table_name="client_totp_enrollments",
        postgresql_where=sa.text(
            "confirmed_at IS NULL AND invalidated_at IS NULL"
        ),
    )
    op.drop_table("client_totp_enrollments")
    op.drop_constraint(
        op.f("ck_client_users_client_users_totp_enabled_requires_secret"),
        "client_users",
        type_="check",
    )
    op.drop_column("client_users", "totp_enabled")
    op.drop_column("client_users", "totp_secret")
