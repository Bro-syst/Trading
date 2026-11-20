"""Admin Client-management idempotency records.

Revision ID: 0011_client_admin_idempotency
Revises: 0010_client_totp_challenge
Create Date: 2026-08-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011_client_admin_idempotency"
down_revision: str | None = "0010_client_totp_challenge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DOWNGRADE_ERROR = (
    "Cannot downgrade 0011_client_admin_idempotency while Client Admin "
    "idempotency records exist."
)


def upgrade() -> None:
    op.create_table(
        "client_admin_idempotency_records",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("admin_actor_id", sa.Uuid(), nullable=False),
        sa.Column("operation_code", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(length=64), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("success_http_status", sa.Integer(), nullable=False),
        sa.Column("response_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "operation_code IN ('create_client_account', 'add_client_user')",
            name=op.f(
                "ck_client_admin_idempotency_records_"
                "client_admin_idempotency_operation_allowed"
            ),
        ),
        sa.CheckConstraint(
            "idempotency_key_hash ~ '^[0-9a-f]{64}$'",
            name=op.f(
                "ck_client_admin_idempotency_records_"
                "client_admin_idempotency_key_hash_sha256"
            ),
        ),
        sa.CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f(
                "ck_client_admin_idempotency_records_"
                "client_admin_idempotency_fingerprint_hmac_sha256"
            ),
        ),
        sa.CheckConstraint(
            "success_http_status = 201",
            name=op.f(
                "ck_client_admin_idempotency_records_"
                "client_admin_idempotency_success_status_created"
            ),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(response_json) = 'object'",
            name=op.f(
                "ck_client_admin_idempotency_records_"
                "client_admin_idempotency_response_object"
            ),
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name=op.f(
                "ck_client_admin_idempotency_records_"
                "client_admin_idempotency_expiry_after_creation"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["admin_actor_id"],
            ["admin_users.id"],
            name=op.f(
                "fk_client_admin_idempotency_records_admin_actor_id_admin_users"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_client_admin_idempotency_records"),
        ),
        sa.UniqueConstraint(
            "admin_actor_id",
            "operation_code",
            "idempotency_key_hash",
            name="uq_client_admin_idempotency_actor_operation_key",
        ),
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM client_admin_idempotency_records)")
    ).scalar_one():
        raise RuntimeError(_DOWNGRADE_ERROR)
    op.drop_table("client_admin_idempotency_records")
