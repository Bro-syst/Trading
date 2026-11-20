def validate_migration_environment(*, app_env: str, selected_environment: str | None) -> str:
    if selected_environment not in {"dev", "test", "prod"}:
        raise RuntimeError(
            "OTC_MIGRATION_ENVIRONMENT must explicitly select dev, "
            "test or prod."
        )
    if selected_environment != app_env:
        raise RuntimeError(
            "OTC_MIGRATION_ENVIRONMENT must match OTC_APP_ENV."
        )
    return selected_environment
