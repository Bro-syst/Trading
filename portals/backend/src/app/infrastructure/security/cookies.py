from dataclasses import dataclass

from starlette.responses import Response

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour


@dataclass(frozen=True)
class PortalCookieConfig:
    access_cookie_name: str
    refresh_cookie_name: str
    csrf_cookie_name: str
    access_cookie_path: str
    refresh_cookie_path: str
    csrf_cookie_path: str


def cookie_config_for(settings: Settings, contour: PortalContour) -> PortalCookieConfig:
    if not isinstance(contour, PortalContour):
        raise ValueError(f"Unsupported contour: {contour}")
    if contour == PortalContour.ADMIN_PANEL:
        return PortalCookieConfig(
            access_cookie_name=settings.admin_access_cookie_name,
            refresh_cookie_name=settings.admin_refresh_cookie_name,
            csrf_cookie_name=settings.admin_csrf_cookie_name,
            access_cookie_path=settings.admin_access_cookie_path,
            refresh_cookie_path=settings.admin_refresh_cookie_path,
            csrf_cookie_path=settings.admin_csrf_cookie_path,
        )
    if contour == PortalContour.CLIENT_PANEL:
        return PortalCookieConfig(
            access_cookie_name=settings.client_access_cookie_name,
            refresh_cookie_name=settings.client_refresh_cookie_name,
            csrf_cookie_name=settings.client_csrf_cookie_name,
            access_cookie_path=settings.client_access_cookie_path,
            refresh_cookie_path=settings.client_refresh_cookie_path,
            csrf_cookie_path=settings.client_csrf_cookie_path,
        )
    raise ValueError(f"Unsupported contour: {contour}")


def set_auth_cookies(
    response: Response,
    *,
    settings: Settings,
    contour: PortalContour,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
    access_max_age: int,
    refresh_max_age: int,
) -> None:
    config = cookie_config_for(settings, contour)
    _set_http_only_cookie(
        response,
        settings=settings,
        key=config.access_cookie_name,
        value=access_token,
        max_age=access_max_age,
        path=config.access_cookie_path,
    )
    _set_http_only_cookie(
        response,
        settings=settings,
        key=config.refresh_cookie_name,
        value=refresh_token,
        max_age=refresh_max_age,
        path=config.refresh_cookie_path,
    )
    response.set_cookie(
        key=config.csrf_cookie_name,
        value=csrf_token,
        max_age=refresh_max_age,
        secure=settings.cookie_secure,
        httponly=False,
        samesite=settings.cookie_samesite,
        path=config.csrf_cookie_path,
        domain=settings.cookie_domain,
    )


def clear_auth_cookies(
    response: Response,
    *,
    settings: Settings,
    contour: PortalContour,
) -> None:
    config = cookie_config_for(settings, contour)
    for key, path in (
        (config.access_cookie_name, config.access_cookie_path),
        (config.refresh_cookie_name, config.refresh_cookie_path),
        (config.csrf_cookie_name, config.csrf_cookie_path),
    ):
        response.delete_cookie(
            key=key,
            path=path,
            domain=settings.cookie_domain,
            secure=settings.cookie_secure,
            httponly=key != config.csrf_cookie_name,
            samesite=settings.cookie_samesite,
        )


def _set_http_only_cookie(
    response: Response,
    *,
    settings: Settings,
    key: str,
    value: str,
    max_age: int,
    path: str,
) -> None:
    response.set_cookie(
        key=key,
        value=value,
        max_age=max_age,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=settings.cookie_samesite,
        path=path,
        domain=settings.cookie_domain,
    )
