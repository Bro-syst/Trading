from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.modules.admin.infrastructure.db.models import AdminTOTPLoginChallengeModel

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_admin_totp_challenge_model_has_terminal_and_attempt_invariants() -> None:
    table = AdminTOTPLoginChallengeModel.__table__
    checks = {
        str(constraint.sqltext)
        for constraint in table.constraints
        if hasattr(constraint, "sqltext")
    }

    assert "expires_at > created_at" in checks
    assert "attempt_count >= 0" in checks
    assert "max_attempts > 0" in checks
    assert "attempt_count <= max_attempts" in checks
    assert "NOT (consumed_at IS NOT NULL AND invalidated_at IS NOT NULL)" in checks
    assert table.c.token_hash.unique is True

    current_index = next(
        index
        for index in table.indexes
        if index.name == "uq_admin_totp_login_challenges_current_admin"
    )
    assert current_index.unique
    assert current_index.dialect_options["postgresql"]["where"] is not None
    assert next(iter(table.c.admin_id.foreign_keys)).ondelete == "RESTRICT"
    admin_checks = {
        str(constraint.sqltext)
        for constraint in AdminTOTPLoginChallengeModel.metadata.tables[
            "admin_users"
        ].constraints
        if hasattr(constraint, "sqltext")
    }
    assert "totp_enabled = false OR totp_secret IS NOT NULL" in admin_checks


def test_alembic_head_follows_password_delivery_revision() -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    script_directory = ScriptDirectory.from_config(config)

    assert script_directory.get_current_head() == "0016_trading_workspace"
    revision = script_directory.get_revision("0013_totp_secret_aead")
    assert revision is not None
    assert revision.down_revision == "0012_admin_totp_challenge"


def test_totp_secret_aead_migration_is_explicitly_online_only(
    monkeypatch,
) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    script_directory = ScriptDirectory.from_config(config)
    revision = script_directory.get_revision("0013_totp_secret_aead")
    assert revision is not None
    migration_module = revision.module
    monkeypatch.setattr(migration_module.context, "is_offline_mode", lambda: True)

    with pytest.raises(RuntimeError, match="online data migration"):
        migration_module.upgrade()
