import asyncio
import inspect
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.infrastructure.security.contours import PortalContour
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository


class _ScalarResult:
    def __init__(self, model) -> None:
        self.model = model

    def scalar_one_or_none(self):
        return self.model


class _AtomicClaimSession:
    def __init__(self, model) -> None:
        self.model = model
        self.lock = asyncio.Lock()
        self.ready = asyncio.Event()
        self.waiting = 0

    async def execute(self, statement):
        self.waiting += 1
        if self.waiting == 2:
            self.ready.set()
        await self.ready.wait()
        async with self.lock:
            if self.model.consumed_at is not None:
                return _ScalarResult(None)
            self.model.consumed_at = datetime.now(UTC)
            return _ScalarResult(self.model)


def _password_token_model(*, contour: PortalContour = PortalContour.ADMIN_PANEL):
    return SimpleNamespace(
        id=uuid4(),
        token_hash="hash",
        contour=contour.value,
        subject_id=uuid4(),
        email="user@example.test",
        purpose="setup",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        consumed_at=None,
    )


def test_admin_password_token_claim_uses_atomic_update_returning() -> None:
    source = inspect.getsource(SQLAlchemyAdminRepository.claim_admin_password_token)

    assert "update(AuthHubPasswordSetupTokenModel)" in source
    assert "consumed_at.is_(None)" in source
    assert "expires_at > now" in source
    assert ".returning(AuthHubPasswordSetupTokenModel)" in source


@pytest.mark.asyncio
async def test_admin_password_token_claim_race_allows_only_one_success() -> None:
    session = _AtomicClaimSession(_password_token_model())
    repository = SQLAlchemyAdminRepository(session)  # type: ignore[arg-type]

    async def claim_once():
        return await repository.claim_admin_password_token(
            token_hash="hash",
            purpose="setup",
            now=datetime.now(UTC),
        )

    results = await asyncio.gather(claim_once(), claim_once())

    assert sum(result is not None for result in results) == 1
    assert sum(result is None for result in results) == 1
