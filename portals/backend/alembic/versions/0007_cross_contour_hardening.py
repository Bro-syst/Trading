"""Cross-contour hardening.

Revision ID: 0007_cross_contour_hardening
Revises: 0004_admin_contour
Create Date: 2026-05-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007_cross_contour_hardening"
down_revision: str | None = "0004_admin_contour"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("admin_users", "totp_secret", type_=sa.String(length=512))
    op.alter_column("admin_totp_enrollments", "secret", type_=sa.String(length=512))


def downgrade() -> None:
    op.alter_column("admin_totp_enrollments", "secret", type_=sa.String(length=128))
    op.alter_column("admin_users", "totp_secret", type_=sa.String(length=128))
