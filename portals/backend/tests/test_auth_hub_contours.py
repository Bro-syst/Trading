from __future__ import annotations

import inspect
from uuid import uuid4

import pytest

from app.common.api_errors import APIError
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.modules.auth_hub.application.service import (
    AuthHubAccount,
    AuthHubService,
    mask_email,
)
from app.modules.auth_hub.infrastructure.db.repository import SQLAlchemyAuthHubRepository


class ContourAccountRepository:
    def __init__(self, accounts: list[AuthHubAccount]) -> None:
        self.accounts = {
            (account.email_normalized, account.contour): account for account in accounts
        }
        self.lookups: list[tuple[str, PortalContour]] = []

    async def get_account_by_email_and_contour(
        self,
        *,
        email_normalized: str,
        contour: PortalContour,
    ) -> AuthHubAccount | None:
        self.lookups.append((email_normalized, contour))
        return self.accounts.get((email_normalized, contour))


def _account(
    *,
    contour: PortalContour,
    password_hash: str,
    status: str = "active",
) -> AuthHubAccount:
    return AuthHubAccount(
        id=uuid4(),
        email="shared@example.test",
        email_normalized="shared@example.test",
        contour=contour,
        subject_id=uuid4(),
        password_hash=password_hash,
        status=status,
    )


@pytest.mark.asyncio
async def test_auth_hub_allows_same_email_in_both_contours_and_looks_up_explicitly() -> None:
    hasher = ScryptPasswordHasher(n=2**12)
    admin = _account(
        contour=PortalContour.ADMIN_PANEL,
        password_hash=hasher.hash("AdminPass1"),
    )
    client = _account(
        contour=PortalContour.CLIENT_PANEL,
        password_hash=hasher.hash("ClientPass1"),
    )
    repository = ContourAccountRepository([admin, client])
    service = AuthHubService(
        settings=Settings(),
        repository=repository,
        password_hasher=hasher,
    )

    admin_result = await service.authenticate_for_contour(
        email=" Shared@Example.Test ",
        password="AdminPass1",
        expected_contour=PortalContour.ADMIN_PANEL,
    )
    client_result = await service.authenticate_for_contour(
        email="shared@example.test",
        password="ClientPass1",
        expected_contour=PortalContour.CLIENT_PANEL,
    )

    assert admin_result.subject_id == admin.subject_id
    assert client_result.subject_id == client.subject_id
    assert repository.lookups == [
        ("shared@example.test", PortalContour.ADMIN_PANEL),
        ("shared@example.test", PortalContour.CLIENT_PANEL),
    ]


@pytest.mark.asyncio
async def test_auth_hub_never_falls_back_to_opposite_contour_credentials() -> None:
    hasher = ScryptPasswordHasher(n=2**12)
    repository = ContourAccountRepository(
        [
            _account(
                contour=PortalContour.ADMIN_PANEL,
                password_hash=hasher.hash("AdminPass1"),
            ),
            _account(
                contour=PortalContour.CLIENT_PANEL,
                password_hash=hasher.hash("ClientPass1"),
            ),
        ]
    )
    service = AuthHubService(
        settings=Settings(),
        repository=repository,
        password_hasher=hasher,
    )

    with pytest.raises(APIError) as exc_info:
        await service.authenticate_for_contour(
            email="shared@example.test",
            password="ClientPass1",
            expected_contour=PortalContour.ADMIN_PANEL,
        )

    assert exc_info.value.code == "invalid_credentials"


@pytest.mark.asyncio
async def test_auth_hub_rejects_inactive_account_in_selected_contour() -> None:
    hasher = ScryptPasswordHasher(n=2**12)
    repository = ContourAccountRepository(
        [
            _account(
                contour=PortalContour.CLIENT_PANEL,
                password_hash=hasher.hash("ClientPass1"),
                status="inactive",
            )
        ]
    )
    service = AuthHubService(
        settings=Settings(),
        repository=repository,
        password_hasher=hasher,
    )

    with pytest.raises(APIError) as exc_info:
        await service.authenticate_for_contour(
            email="shared@example.test",
            password="ClientPass1",
            expected_contour=PortalContour.CLIENT_PANEL,
        )

    assert exc_info.value.code == "account_inactive"


def test_sqlalchemy_auth_hub_lookup_filters_email_and_contour_in_sql() -> None:
    source = inspect.getsource(SQLAlchemyAuthHubRepository.get_account_by_email_and_contour)

    assert "AuthHubAccountModel.email_normalized == email_normalized" in source
    assert "AuthHubAccountModel.contour == contour.value" in source
    assert "list_accounts_by_email" not in source


@pytest.mark.asyncio
async def test_auth_hub_rejects_untyped_contour_without_repository_lookup() -> None:
    repository = ContourAccountRepository([])
    service = AuthHubService(settings=Settings(), repository=repository)

    with pytest.raises(APIError) as exc_info:
        await service.authenticate_for_contour(
            email="shared@example.test",
            password="Password1",
            expected_contour="client_panel",  # type: ignore[arg-type]
        )

    assert exc_info.value.code == "unsupported_portal_contour"
    assert repository.lookups == []


@pytest.mark.asyncio
async def test_auth_hub_runs_dummy_password_verification_for_unknown_admin() -> None:
    class RecordingHasher:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []

        def verify(self, password: str, encoded: str) -> bool:
            self.calls.append((password, encoded))
            return False

    repository = ContourAccountRepository([])
    hasher = RecordingHasher()
    service = AuthHubService(
        settings=Settings(),
        repository=repository,
        password_hasher=hasher,  # type: ignore[arg-type]
    )

    with pytest.raises(APIError) as exc_info:
        await service.authenticate_for_contour(
            email="missing-admin@example.test",
            password="Password1",
            expected_contour=PortalContour.ADMIN_PANEL,
        )

    assert exc_info.value.code == "invalid_credentials"
    assert len(hasher.calls) == 1
    assert hasher.calls[0][0] == "Password1"
    assert hasher.calls[0][1].startswith("scrypt$")


@pytest.mark.parametrize(
    ("email", "masked"),
    [
        ("invalid", "***"),
        ("@example.test", "***@example.test"),
        ("user@example.test", "u***@example.test"),
    ],
)
def test_mask_email_has_safe_outputs(email: str, masked: str) -> None:
    assert mask_email(email) == masked
