"""admin contour

Revision ID: 0004_admin_contour
Revises: 0003_auth_hub
Create Date: 2026-05-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_admin_contour"
down_revision: str | None = "0003_auth_hub"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("email_normalized", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("totp_secret", sa.String(length=128), nullable=True),
        sa.Column("totp_enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'blocked', 'archived')",
            name=op.f("ck_admin_users_admin_users_status_allowed"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_users")),
    )
    op.create_index(
        "ix_admin_users_email_normalized",
        "admin_users",
        ["email_normalized"],
        unique=True,
    )

    op.create_table(
        "admin_totp_enrollments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("secret", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["admin_users.id"],
            name=op.f("fk_admin_totp_enrollments_admin_id_admin_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_totp_enrollments")),
    )
    op.create_index(
        "ix_admin_totp_enrollments_admin_id",
        "admin_totp_enrollments",
        ["admin_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_admin_totp_enrollments_admin_id", table_name="admin_totp_enrollments")
    op.drop_table("admin_totp_enrollments")
    op.drop_index("ix_admin_users_email_normalized", table_name="admin_users")
    op.drop_table("admin_users")
