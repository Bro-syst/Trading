"""Enforce a single internal workspace for Trading staff.

Revision ID: 0016_trading_workspace
Revises: 0015_session_lifecycle
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "0016_trading_workspace"
down_revision: str | None = "0015_session_lifecycle"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "uq_client_accounts_trading_workspace"


def upgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("The Trading workspace requires an online data migration.")
    connection = op.get_bind()
    connection.execute(sa.text("LOCK TABLE client_accounts IN ACCESS EXCLUSIVE MODE"))
    statuses = connection.execute(
        sa.text("SELECT status FROM client_accounts LIMIT 2")
    ).scalars().all()
    if len(statuses) > 1 or (statuses and statuses[0] != "active"):
        raise RuntimeError(
            "Trading requires zero accounts or one active account. "
            "Use a clean database or reconcile existing accounts before migrating."
        )
    if not statuses:
        connection.execute(sa.text("INSERT INTO client_accounts DEFAULT VALUES"))
    connection.execute(
        sa.text(f"CREATE UNIQUE INDEX {_INDEX} ON client_accounts ((1))")
    )


def downgrade() -> None:
    # The workspace and its users belong to the previous schema as well.
    op.drop_index(_INDEX, table_name="client_accounts")
