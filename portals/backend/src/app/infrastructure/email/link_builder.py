from urllib.parse import quote

from app.infrastructure.config.settings import Settings
from app.infrastructure.email.contracts import PasswordDeliveryPurpose
from app.infrastructure.security.contours import PortalContour

_ROUTES = {
    (PortalContour.ADMIN_PANEL, "setup"): ("/password-setup", "setup_token"),
    (PortalContour.ADMIN_PANEL, "reset"): (
        "/password-reset/confirm",
        "reset_token",
    ),
    (PortalContour.CLIENT_PANEL, "setup"): ("/password/setup", "setup_token"),
    (PortalContour.CLIENT_PANEL, "reset"): (
        "/password/reset/confirm",
        "reset_token",
    ),
}


def build_password_delivery_link(
    *,
    settings: Settings,
    contour: PortalContour,
    purpose: PasswordDeliveryPurpose,
    token: str,
) -> str:
    origin = (
        settings.admin_panel_frontend_origin
        if contour is PortalContour.ADMIN_PANEL
        else settings.client_panel_frontend_origin
    )
    path, fragment_key = _ROUTES[(contour, purpose)]
    return f"{origin}{path}#{fragment_key}={quote(token, safe='')}"
