import pytest

from app.infrastructure.db.migration_environment import validate_migration_environment


@pytest.mark.parametrize("app_env", ["dev", "test", "prod"])
def test_migration_environment_requires_exact_explicit_match(app_env: str) -> None:
    assert (
        validate_migration_environment(
            app_env=app_env,
            selected_environment=app_env,
        )
        == app_env
    )


@pytest.mark.parametrize(
    ("app_env", "selected_environment"),
    [
        ("prod", None),
        ("prod", ""),
        ("prod", "dev"),
        ("dev", "prod"),
        ("test", "TEST"),
        ("test", " test "),
        ("dev", "development"),
    ],
)
def test_migration_environment_fails_closed(
    app_env: str,
    selected_environment: str | None,
) -> None:
    with pytest.raises(RuntimeError, match="MIGRATION_ENVIRONMENT"):
        validate_migration_environment(
            app_env=app_env,
            selected_environment=selected_environment,
        )
