from typing import Annotated

from fastapi import Depends

from app.infrastructure.config.settings import Settings, get_settings


def get_settings_dependency() -> Settings:
    return get_settings()


SettingsDep = Annotated[Settings, Depends(get_settings_dependency)]
