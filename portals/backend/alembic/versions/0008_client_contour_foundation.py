"""Client contour foundation.

Revision ID: 0008_client_contour_foundation
Revises: 0007_cross_contour_hardening
Create Date: 2026-08-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008_client_contour_foundation"
down_revision: str | None = "0007_cross_contour_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONTOUR_CONSTRAINTS = (
    (
        "auth_hub_accounts",
        "ck_auth_hub_accounts_auth_hub_accounts_contour_allowed",
    ),
    (
        "auth_hub_password_setup_tokens",
        "ck_auth_hub_password_setup_tokens_auth_hub_password_setup_tokens_contour_allowed",
    ),
    (
        "auth_sessions",
        "ck_auth_sessions_auth_sessions_contour_allowed",
    ),
)
_ADMIN_ONLY_CONTOUR_CHECK = "contour IN ('admin_panel')"
_PORTAL_CONTOUR_CHECK = "contour IN ('admin_panel', 'client_panel')"
_CLIENT_ROWS_DOWNGRADE_ERROR = (
    "Cannot downgrade 0008_client_contour_foundation while client_panel rows exist."
)


def upgrade() -> None:
    _replace_contour_constraints(_PORTAL_CONTOUR_CHECK)


def downgrade() -> None:
    connection = op.get_bind()
    for table_name, _ in _CONTOUR_CONSTRAINTS:
        client_row_exists = connection.execute(
            sa.text(
                f"SELECT EXISTS (SELECT 1 FROM {table_name} "
                "WHERE contour = 'client_panel')"
            )
        ).scalar_one()
        if client_row_exists:
            raise RuntimeError(_CLIENT_ROWS_DOWNGRADE_ERROR)

    _replace_contour_constraints(_ADMIN_ONLY_CONTOUR_CHECK)


def _replace_contour_constraints(expression: str) -> None:
    for table_name, constraint_name in _CONTOUR_CONSTRAINTS:
        op.drop_constraint(op.f(constraint_name), table_name, type_="check")
        op.create_check_constraint(op.f(constraint_name), table_name, expression)
