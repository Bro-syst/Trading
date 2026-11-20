from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientTOTPEnrollmentModel,
    ClientTOTPLoginChallengeModel,
    ClientUserModel,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_client_identity_models_match_frozen_schema_contract() -> None:
    account_table = ClientAccountModel.__table__
    user_table = ClientUserModel.__table__

    assert account_table.c.id.server_default is not None
    assert account_table.c.status.type.length == 32
    assert account_table.c.status.nullable is False
    assert account_table.c.created_at.nullable is False
    assert account_table.c.updated_at.nullable is False

    assert user_table.c.id.server_default is not None
    assert user_table.c.client_account_id.nullable is False
    assert user_table.c.email.type.length == 320
    assert user_table.c.email_normalized.type.length == 320
    assert user_table.c.role_code.type.length == 32
    assert user_table.c.status.type.length == 32
    assert user_table.c.failed_login_attempts.nullable is False
    assert user_table.c.locked_until.nullable is True
    assert user_table.c.last_login_at.nullable is True

    foreign_key = next(iter(user_table.c.client_account_id.foreign_keys))
    assert foreign_key.target_fullname == "client_accounts.id"
    assert foreign_key.ondelete == "RESTRICT"

    account_checks = {
        str(item.sqltext)
        for item in account_table.constraints
        if hasattr(item, "sqltext")
    }
    user_checks = {str(item.sqltext) for item in user_table.constraints if hasattr(item, "sqltext")}
    assert "status IN ('active', 'blocked', 'archived')" in account_checks
    assert "role_code IN ('client_admin', 'client_user')" in user_checks
    assert "status IN ('active', 'blocked', 'archived')" in user_checks
    assert "failed_login_attempts >= 0" in user_checks
    assert "totp_enabled = false OR totp_secret IS NOT NULL" in user_checks
    assert user_table.c.totp_secret.type.length == 512
    assert user_table.c.totp_enabled.nullable is False

    account_indexes = {tuple(index.columns.keys()): index.unique for index in account_table.indexes}
    user_indexes = {tuple(index.columns.keys()): index.unique for index in user_table.indexes}
    assert account_indexes[("status", "created_at", "id")] is False
    assert user_indexes[("email_normalized",)] is True
    assert user_indexes[("client_account_id", "status", "created_at", "id")] is False


def test_client_totp_models_match_constraints_partial_indexes_and_restrict_fks() -> None:
    enrollment = ClientTOTPEnrollmentModel.__table__
    challenge = ClientTOTPLoginChallengeModel.__table__
    assert enrollment.c.id.server_default is not None
    assert enrollment.c.secret.type.length == 512
    assert enrollment.c.created_at.server_default is not None
    assert challenge.c.id.server_default is not None
    assert challenge.c.token_hash.type.length == 64
    assert challenge.c.attempt_count.server_default is not None
    assert challenge.c.max_attempts.nullable is False
    assert next(iter(enrollment.c.client_user_id.foreign_keys)).ondelete == "RESTRICT"
    assert next(iter(challenge.c.client_user_id.foreign_keys)).ondelete == "RESTRICT"

    enrollment_checks = {
        str(item.sqltext) for item in enrollment.constraints if hasattr(item, "sqltext")
    }
    challenge_checks = {
        str(item.sqltext) for item in challenge.constraints if hasattr(item, "sqltext")
    }
    assert "expires_at > created_at" in enrollment_checks
    assert "NOT (confirmed_at IS NOT NULL AND invalidated_at IS NOT NULL)" in enrollment_checks
    assert "attempt_count >= 0" in challenge_checks
    assert "max_attempts > 0" in challenge_checks
    assert "attempt_count <= max_attempts" in challenge_checks
    assert "NOT (consumed_at IS NOT NULL AND invalidated_at IS NOT NULL)" in challenge_checks

    enrollment_index = next(
        index
        for index in enrollment.indexes
        if index.name == "uq_client_totp_enrollments_pending_user"
    )
    challenge_index = next(
        index
        for index in challenge.indexes
        if index.name == "uq_client_totp_login_challenges_current_user"
    )
    assert enrollment_index.unique
    assert enrollment_index.dialect_options["postgresql"]["where"] is not None
    assert challenge_index.unique
    assert challenge_index.dialect_options["postgresql"]["where"] is not None


def test_alembic_head_follows_client_admin_idempotency_revision() -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    script_directory = ScriptDirectory.from_config(config)

    assert script_directory.get_current_head() == "0016_trading_workspace"
