"""Client account and user identity.

Revision ID: 0009_client_identity
Revises: 0008_client_contour_foundation
Create Date: 2026-08-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009_client_identity"
down_revision: str | None = "0008_client_contour_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CLIENT_DATA_DOWNGRADE_ERROR = (
    "Cannot downgrade 0009_client_identity while client account data exists."
)


def upgrade() -> None:
    op.create_table(
        "client_accounts",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'blocked', 'archived')",
            name=op.f("ck_client_accounts_client_accounts_status_allowed"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_client_accounts")),
    )
    op.create_index(
        "ix_client_accounts_status_created_id",
        "client_accounts",
        ["status", "created_at", "id"],
        unique=False,
    )

    op.create_table(
        "client_users",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("client_account_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("email_normalized", sa.String(length=320), nullable=False),
        sa.Column("role_code", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "failed_login_attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role_code IN ('client_admin', 'client_user')",
            name=op.f("ck_client_users_client_users_role_allowed"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'blocked', 'archived')",
            name=op.f("ck_client_users_client_users_status_allowed"),
        ),
        sa.CheckConstraint(
            "failed_login_attempts >= 0",
            name=op.f("ck_client_users_client_users_failed_login_attempts_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            ["client_account_id"],
            ["client_accounts.id"],
            name=op.f("fk_client_users_client_account_id_client_accounts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_client_users")),
    )
    op.create_index(
        "ix_client_users_email_normalized",
        "client_users",
        ["email_normalized"],
        unique=True,
    )
    op.create_index(
        "ix_client_users_account_status_created_id",
        "client_users",
        ["client_account_id", "status", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    connection = op.get_bind()
    client_data_exists = connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM client_accounts)")
    ).scalar_one()
    if client_data_exists:
        raise RuntimeError(_CLIENT_DATA_DOWNGRADE_ERROR)

    op.drop_index(
        "ix_client_users_account_status_created_id",
        table_name="client_users",
    )
    op.drop_index("ix_client_users_email_normalized", table_name="client_users")
    op.drop_table("client_users")
    op.drop_index(
        "ix_client_accounts_status_created_id",
        table_name="client_accounts",
    )
    op.drop_table("client_accounts")
