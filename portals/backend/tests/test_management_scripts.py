import importlib.util
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    script_path = PROJECT_ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.removesuffix(".py"), script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_platform_admin_cli_parser_matches_source_management_surface() -> None:
    module = _load_script("platform_admin_cli.py")

    create_args = module.build_parser().parse_args(
        ["create", "--env", "dev", "--email", "admin@example.test"]
    )
    list_args = module.build_parser().parse_args(["list", "--env", "test"])
    set_password_args = module.build_parser().parse_args(
        ["set-password", "--env", "prod", "--email", "admin@example.test"]
    )
    block_args = module.build_parser().parse_args(
        ["block", "--env", "dev", "--email", "admin@example.test"]
    )
    unblock_args = module.build_parser().parse_args(
        ["unblock", "--env", "dev", "--email", "admin@example.test"]
    )
    archive_args = module.build_parser().parse_args(
        ["archive", "--env", "dev", "--email", "admin@example.test"]
    )
    revoke_args = module.build_parser().parse_args(
        ["revoke-sessions", "--env", "dev", "--email", "admin@example.test"]
    )
    reset_totp_args = module.build_parser().parse_args(
        ["reset-totp", "--env", "dev", "--email", "admin@example.test"]
    )

    assert create_args.command == "create"
    assert create_args.email == "admin@example.test"
    assert create_args.password_stdin is False
    assert create_args.role == "platform_admin"
    assert create_args.env == "dev"
    assert list_args.command == "list"
    assert set_password_args.command == "set-password"
    assert block_args.command == "block"
    assert unblock_args.command == "unblock"
    assert archive_args.command == "archive"
    assert revoke_args.command == "revoke-sessions"
    assert reset_totp_args.command == "reset-totp"

    with pytest.raises(SystemExit) as missing_environment:
        module.build_parser().parse_args(["list"])
    assert missing_environment.value.code == 2


def test_platform_admin_cli_is_a_thin_application_service_adapter() -> None:
    source = (PROJECT_ROOT / "scripts" / "platform_admin_cli.py").read_text()

    assert "PlatformAdminManagementService" in source
    assert "SQLAlchemyUnitOfWork" in source
    assert "SecurityAuditEventWriter" in source
    assert "AdminUserModel" not in source
    assert "AuthHubAccountModel" not in source
    assert "session.commit" not in source


def test_platform_admin_cli_does_not_forbid_same_email_in_another_contour() -> None:
    source = (PROJECT_ROOT / "scripts" / "platform_admin_cli.py").read_text()

    assert "ensure_no_active_cross_contour_account" not in source
    assert "AuthHubAccountModel.email_normalized == email_normalized" not in source


def test_create_admin_shortcuts_forward_to_platform_admin_cli_create() -> None:
    create_admin_source = (PROJECT_ROOT / "scripts" / "create_admin.py").read_text()
    create_platform_admin_source = (
        PROJECT_ROOT / "scripts" / "create_platform_admin.py"
    ).read_text()

    assert 'forwarded_args = ["create"' in create_admin_source
    assert 'forwarded_args = ["create"' in create_platform_admin_source


def test_reset_db_parser_keeps_destructive_confirmation_by_default() -> None:
    module = _load_script("reset_db.py")

    args = module.build_parser().parse_args(["--env", "dev"])

    assert args.yes is False
    assert args.seed is False
    assert args.env == "dev"
    assert module.RESET_CONFIRMATION_TOKEN == "RESET"

    with pytest.raises(SystemExit) as missing_environment:
        module.build_parser().parse_args([])
    assert missing_environment.value.code == 2


def test_reset_db_masks_database_password_in_warnings() -> None:
    module = _load_script("reset_db.py")

    safe_url = module._safe_database_url(
        "postgresql+asyncpg://dc_user:secret@127.0.0.1:5432/dc_back"
    )

    assert "secret" not in safe_url
    assert "***" in safe_url


@pytest.mark.asyncio
async def test_reset_db_rejects_environment_mismatch_before_engine_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script("reset_db.py")
    engine_created = False

    class Settings:
        app_env = "test"

    class SettingsProvider:
        @staticmethod
        def cache_clear() -> None:
            pass

        def __call__(self):
            return Settings()

    async def dispose() -> None:
        pass

    def forbidden_engine(*args, **kwargs):
        nonlocal engine_created
        engine_created = True
        raise AssertionError("Engine creation must follow environment validation.")

    monkeypatch.setattr(module, "reset_lock", lambda: _NullContext())
    monkeypatch.setattr(module, "get_settings", SettingsProvider())
    monkeypatch.setattr(module, "clear_session_factory", lambda: None)
    monkeypatch.setattr(module, "dispose_engine", dispose)
    monkeypatch.setattr(module, "create_database_engine", forbidden_engine)

    with pytest.raises(RuntimeError, match="must match OTC_APP_ENV"):
        await module.reset_database(env_name="dev")

    assert not engine_created


class _NullContext:
    def __enter__(self):
        return None

    def __exit__(self, exc_type, exc_value, traceback):
        return False
