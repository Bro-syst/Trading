from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.infrastructure.security.contours import PortalContour
from app.modules.client_iam.application.dto import (
    AddClientUserCommand,
    ClientAccount,
    ClientUser,
    CreateClientAccountCommand,
    OperatorContext,
    ReplaceClientPasswordCommand,
)
from app.modules.client_iam.application.errors import (
    ClientIAMError,
    ClientUserEmailConflict,
    ClientWorkspaceConflict,
)
from app.modules.client_iam.application.service import (
    ClientIAMService,
    _validate_transition,
)

NOW = datetime(2026, 8, 27, 10, 0, tzinfo=UTC)
CONTEXT = OperatorContext(env="test", correlation_id="test-correlation")


class FakeHasher:
    def __init__(self) -> None:
        self.values: list[str] = []

    def hash(self, plain_password: str) -> str:
        self.values.append(plain_password)
        return f"hashed:{plain_password}"


class FakeUoW:
    def __init__(self, *, fail_commit: bool = False) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.fail_commit = fail_commit

    async def commit(self) -> None:
        self.commits += 1
        if self.fail_commit:
            raise RuntimeError("commit failed")

    async def rollback(self) -> None:
        self.rollbacks += 1


class FakeAuditWriter:
    def __init__(self, *, fail: bool = False) -> None:
        self.events = []
        self.fail = fail

    async def write(self, event):
        if self.fail:
            raise RuntimeError("audit failed")
        self.events.append(event)
        return object()


class FakeRepository:
    def __init__(self) -> None:
        self.account = _account()
        self.user = _user(account_id=self.account.id)
        self.email_exists = False
        self.fail_at: str | None = None
        self.auth_password_hash: str | None = None
        self.auth_active: bool | None = None
        self.account_auth_status: str | None = None
        self.validated_account_statuses: list[str] = []
        self.revoked_account = 3
        self.revoked_user = 2
        self.calls: list[str] = []

    def _fail(self, name: str) -> None:
        self.calls.append(name)
        if self.fail_at == name:
            raise RuntimeError(f"{name} failed")

    async def create_account(self, *, now):
        self._fail("create_account")
        self.account = replace(self.account, created_at=now, updated_at=now)
        return self.account

    async def create_user(self, **kwargs):
        self._fail("create_user")
        self.user = _user(
            account_id=kwargs["client_account_id"],
            email=kwargs["email"],
            role=kwargs["role_code"],
        )
        return self.user

    async def create_auth_account(self, *, user, password_hash, now):
        self._fail("create_auth_account")
        self.auth_password_hash = password_hash

    async def get_account(self, account_id, *, for_update=False):
        self.calls.append(f"get_account:{for_update}")
        return self.account if account_id == self.account.id else None

    async def get_user(self, user_id, *, account_id=None, for_update=False):
        self.calls.append(f"get_user:{account_id is not None}:{for_update}")
        if user_id != self.user.id:
            return None
        if account_id is not None and account_id != self.user.client_account_id:
            return None
        return self.user

    async def get_user_by_email(self, email_normalized):
        self._fail("get_user_by_email")
        return self.user if self.email_exists else None

    async def list_accounts(self):
        return [self.account]

    async def list_users(self, account_id):
        return [self.user] if account_id == self.account.id else []

    async def set_account_status(self, *, account_id, status, now):
        self._fail("set_account_status")
        self.account = replace(self.account, status=status, updated_at=now)
        return self.account

    async def validate_account_auth_aggregate(self, *, account_id, account_status):
        self._fail("validate_account_auth_aggregate")
        self.validated_account_statuses.append(account_status)

    async def synchronize_account_auth_statuses(
        self,
        *,
        account_id,
        account_status,
        now,
    ):
        self._fail("synchronize_account_auth_statuses")
        self.account_auth_status = account_status

    async def set_user_status_and_auth(self, *, user_id, status, auth_active, now):
        self._fail("set_user_status_and_auth")
        self.user = replace(self.user, status=status, updated_at=now)
        self.auth_active = auth_active
        return self.user

    async def replace_user_password(self, *, user_id, password_hash, now):
        self._fail("replace_user_password")
        self.auth_password_hash = password_hash
        self.user = replace(
            self.user,
            failed_login_attempts=0,
            locked_until=None,
            updated_at=now,
        )
        return self.user

    async def revoke_account_sessions(self, *, account_id, now, reason):
        self._fail("revoke_account_sessions")
        return self.revoked_account

    async def revoke_user_sessions(self, *, user_id, now, reason):
        self._fail("revoke_user_sessions")
        return self.revoked_user


def _account(*, status: str = "active", account_id: UUID | None = None) -> ClientAccount:
    return ClientAccount(
        id=account_id or uuid4(),
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


def _user(
    *,
    account_id: UUID,
    status: str = "active",
    email: str = "client@example.test",
    role: str = "client_admin",
) -> ClientUser:
    return ClientUser(
        id=uuid4(),
        client_account_id=account_id,
        email=email,
        email_normalized=email.lower(),
        role_code=role,
        status=status,
        failed_login_attempts=4,
        locked_until=NOW,
        last_login_at=None,
        created_at=NOW,
        updated_at=NOW,
    )


def _service(
    repository: FakeRepository | None = None,
    *,
    audit: FakeAuditWriter | None = None,
    uow: FakeUoW | None = None,
    hasher: FakeHasher | None = None,
):
    repository = repository or FakeRepository()
    audit = audit or FakeAuditWriter()
    uow = uow or FakeUoW()
    hasher = hasher or FakeHasher()
    return (
        ClientIAMService(
            repository=repository,
            unit_of_work=uow,
            audit_writer=audit,
            password_hasher=hasher,
            clock=lambda: NOW,
        ),
        repository,
        audit,
        uow,
        hasher,
    )


def _assert_error(exc_info: pytest.ExceptionInfo[ClientIAMError], code: str) -> None:
    assert exc_info.value.code == code


@pytest.mark.asyncio
async def test_create_account_hashes_secret_and_commits_all_four_facts() -> None:
    service, repository, audit, uow, hasher = _service()
    command = CreateClientAccountCommand(
        email="  Owner@Example.Test ",
        password="StrongPass1",
        context=CONTEXT,
    )

    result = await service.create_account(command)

    assert result.account.id == repository.account.id
    assert result.first_user.role_code == "client_admin"
    assert result.first_user.email_normalized == "owner@example.test"
    assert repository.auth_password_hash == "hashed:StrongPass1"
    assert hasher.values == ["StrongPass1"]
    assert uow.commits == 1 and uow.rollbacks == 0
    assert audit.events[0].event_type == "ops.client_account.created"
    assert audit.events[0].contour == PortalContour.CLIENT_PANEL
    assert "StrongPass1" not in repr(command)
    assert "StrongPass1" not in repr(audit.events[0])
    assert "owner@example.test" not in repr(audit.events[0])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    ["create_account", "create_user", "create_auth_account"],
)
async def test_create_account_rolls_back_every_repository_step(failure: str) -> None:
    repository = FakeRepository()
    repository.fail_at = failure
    service, _, _, uow, _ = _service(repository)

    with pytest.raises(RuntimeError, match=failure):
        await service.create_account(
            CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
        )

    assert uow.commits == 0
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_create_account_rolls_back_audit_and_commit_failures() -> None:
    audit = FakeAuditWriter(fail=True)
    service, _, _, uow, _ = _service(audit=audit)
    with pytest.raises(RuntimeError, match="audit"):
        await service.create_account(
            CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
        )
    assert uow.rollbacks == 1

    failed_uow = FakeUoW(fail_commit=True)
    service, _, _, _, _ = _service(uow=failed_uow)
    with pytest.raises(RuntimeError, match="commit"):
        await service.create_account(
            CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
        )
    assert failed_uow.rollbacks == 1


@pytest.mark.asyncio
async def test_duplicate_create_maps_to_stable_conflict_and_rolls_back() -> None:
    repository = FakeRepository()
    repository.email_exists = True
    service, _, _, uow, _ = _service(repository)

    with pytest.raises(ClientIAMError) as exc_info:
        await service.create_account(
            CreateClientAccountCommand("client@example.test", "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_user_email_exists")
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_integrity_race_maps_to_stable_duplicate_error() -> None:
    repository = FakeRepository()

    async def fail_create_user(**kwargs):
        raise ClientUserEmailConflict from Exception("driver detail")

    repository.create_user = fail_create_user  # type: ignore[method-assign]
    service, _, _, uow, _ = _service(repository)
    with pytest.raises(ClientIAMError) as exc_info:
        await service.create_account(
            CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_user_email_exists")
    assert "driver detail" not in exc_info.value.message
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_single_workspace_conflict_maps_to_actionable_error_and_rolls_back() -> None:
    repository = FakeRepository()

    async def fail_create_account(*, now):
        repository.calls.append("create_account")
        raise ClientWorkspaceConflict from Exception("uq_client_accounts_trading_workspace")

    repository.create_account = fail_create_account  # type: ignore[method-assign]
    service, _, audit, uow, _ = _service(repository)
    with pytest.raises(ClientIAMError) as exc_info:
        await service.create_account(
            CreateClientAccountCommand("owner@example.test", "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_workspace_exists")
    assert "list-accounts" in exc_info.value.message
    assert "add-user" in exc_info.value.message
    assert "uq_client_accounts" not in exc_info.value.message
    assert "create_user" not in repository.calls
    assert audit.events == []
    assert uow.commits == 0
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_add_user_enforces_role_active_account_and_global_client_email() -> None:
    service, repository, audit, uow, _ = _service()
    user = await service.add_user(
        AddClientUserCommand(
            repository.account.id,
            "staff@example.test",
            "client_user",
            "StrongPass1",
            CONTEXT,
        )
    )
    assert user.role_code == "client_user"
    assert audit.events[0].event_type == "ops.client_user.created"
    assert uow.commits == 1

    with pytest.raises(ClientIAMError) as exc_info:
        await service.add_user(
            AddClientUserCommand(
                repository.account.id,
                "second@example.test",
                "owner",
                "StrongPass1",
                CONTEXT,
            )
        )
    _assert_error(exc_info, "client_invalid_role")

    repository.account = replace(repository.account, status="blocked")
    with pytest.raises(ClientIAMError) as exc_info:
        await service.add_user(
            AddClientUserCommand(
                repository.account.id,
                "second@example.test",
                "client_user",
                "StrongPass1",
                CONTEXT,
            )
        )
    _assert_error(exc_info, "client_account_inactive")


@pytest.mark.asyncio
async def test_add_user_maps_missing_duplicate_and_racing_duplicate() -> None:
    repository = FakeRepository()
    missing_account_id = uuid4()
    service, _, _, uow, _ = _service(repository)
    with pytest.raises(ClientIAMError) as exc_info:
        await service.add_user(
            AddClientUserCommand(
                missing_account_id,
                "new@example.test",
                "client_user",
                "StrongPass1",
                CONTEXT,
            )
        )
    _assert_error(exc_info, "client_account_not_found")

    repository.email_exists = True
    with pytest.raises(ClientIAMError) as exc_info:
        await service.add_user(
            AddClientUserCommand(
                repository.account.id,
                "client@example.test",
                "client_user",
                "StrongPass1",
                CONTEXT,
            )
        )
    _assert_error(exc_info, "client_user_email_exists")

    repository.email_exists = False

    async def conflict_create_user(**kwargs):
        raise ClientUserEmailConflict

    repository.create_user = conflict_create_user  # type: ignore[method-assign]
    with pytest.raises(ClientIAMError) as exc_info:
        await service.add_user(
            AddClientUserCommand(
                repository.account.id,
                "race@example.test",
                "client_user",
                "StrongPass1",
                CONTEXT,
            )
        )
    _assert_error(exc_info, "client_user_email_exists")
    assert uow.rollbacks == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("current", "action", "expected", "changed"),
    [
        ("active", "block", "blocked", True),
        ("blocked", "block", "blocked", False),
        ("blocked", "unblock", "active", True),
        ("active", "unblock", "active", False),
        ("active", "archive", "archived", True),
        ("blocked", "archive", "archived", True),
        ("archived", "archive", "archived", False),
    ],
)
async def test_account_lifecycle_matrix_and_replays(
    current: str,
    action: str,
    expected: str,
    changed: bool,
) -> None:
    repository = FakeRepository()
    repository.account = replace(repository.account, status=current)
    service, _, audit, uow, _ = _service(repository)

    result = await service.transition_account(
        account_id=repository.account.id,
        action=action,
        context=CONTEXT,
    )

    assert result.status == expected
    assert result.changed is changed
    assert uow.commits == 1
    assert len(audit.events) == int(changed)
    assert repository.validated_account_statuses == (
        [current, expected] if changed else [current]
    )
    if changed:
        assert repository.account_auth_status == expected
    if expected in {"blocked", "archived"} and changed:
        assert result.revoked_sessions == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["block", "unblock"])
async def test_archived_account_rejects_non_archive_transitions(action: str) -> None:
    repository = FakeRepository()
    repository.account = replace(repository.account, status="archived")
    service, _, audit, uow, _ = _service(repository)
    with pytest.raises(ClientIAMError) as exc_info:
        await service.transition_account(
            account_id=repository.account.id,
            action=action,
            context=CONTEXT,
        )
    _assert_error(exc_info, "client_invalid_status_transition")
    assert not audit.events
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_missing_account_lifecycle_rolls_back_with_stable_error() -> None:
    service, _, _, uow, _ = _service()
    with pytest.raises(ClientIAMError) as exc_info:
        await service.transition_account(
            account_id=uuid4(),
            action="block",
            context=CONTEXT,
        )
    _assert_error(exc_info, "client_account_not_found")
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_account_auth_aggregate_invariant_failure_rolls_back_before_mutation() -> None:
    repository = FakeRepository()
    repository.fail_at = "validate_account_auth_aggregate"
    service, _, audit, uow, _ = _service(repository)

    with pytest.raises(RuntimeError, match="validate_account_auth_aggregate"):
        await service.transition_account(
            account_id=repository.account.id,
            action="block",
            context=CONTEXT,
        )

    assert repository.account.status == "active"
    assert "revoke_account_sessions" not in repository.calls
    assert not audit.events
    assert uow.commits == 0 and uow.rollbacks == 1


@pytest.mark.asyncio
async def test_user_unblock_under_blocked_account_keeps_auth_inactive() -> None:
    repository = FakeRepository()
    repository.account = replace(repository.account, status="blocked")
    repository.user = replace(repository.user, status="blocked")
    service, _, audit, uow, _ = _service(repository)

    result = await service.transition_user(
        user_id=repository.user.id,
        action="unblock",
        context=CONTEXT,
    )

    assert result.status == "active"
    assert repository.auth_active is False
    assert audit.events[0].event_type == "ops.client_user.unblocked"
    assert uow.commits == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("current", "action", "expected", "changed"),
    [
        ("active", "block", "blocked", True),
        ("blocked", "block", "blocked", False),
        ("blocked", "unblock", "active", True),
        ("active", "archive", "archived", True),
        ("blocked", "archive", "archived", True),
        ("archived", "archive", "archived", False),
    ],
)
async def test_user_lifecycle_matrix(
    current: str,
    action: str,
    expected: str,
    changed: bool,
) -> None:
    repository = FakeRepository()
    repository.user = replace(repository.user, status=current)
    service, _, audit, _, _ = _service(repository)
    result = await service.transition_user(
        user_id=repository.user.id,
        action=action,
        context=CONTEXT,
    )
    assert result.status == expected
    assert result.changed is changed
    assert len(audit.events) == int(changed)
    assert repository.validated_account_statuses == (
        [repository.account.status, repository.account.status]
        if changed
        else [repository.account.status]
    )
    if changed and expected in {"blocked", "archived"}:
        assert result.revoked_sessions == 2
        assert repository.auth_active is False


@pytest.mark.asyncio
async def test_user_lifecycle_missing_identity_edges_roll_back() -> None:
    service, repository, _, uow, _ = _service()
    with pytest.raises(ClientIAMError) as exc_info:
        await service.transition_user(user_id=uuid4(), action="block", context=CONTEXT)
    _assert_error(exc_info, "client_user_not_found")

    original_account = repository.account
    repository.account = _account()
    with pytest.raises(ClientIAMError) as exc_info:
        await service.transition_user(
            user_id=repository.user.id,
            action="block",
            context=CONTEXT,
        )
    _assert_error(exc_info, "client_account_not_found")

    repository.account = original_account
    original_get_user = repository.get_user

    async def lose_scoped_user(user_id, *, account_id=None, for_update=False):
        if account_id is not None:
            return None
        return await original_get_user(
            user_id,
            account_id=account_id,
            for_update=for_update,
        )

    repository.get_user = lose_scoped_user  # type: ignore[method-assign]
    with pytest.raises(ClientIAMError) as exc_info:
        await service.transition_user(
            user_id=repository.user.id,
            action="block",
            context=CONTEXT,
        )
    _assert_error(exc_info, "client_user_not_found")
    assert uow.rollbacks == 3


@pytest.mark.asyncio
async def test_password_replacement_clears_lock_revokes_and_redacts() -> None:
    service, repository, audit, uow, hasher = _service()
    command = ReplaceClientPasswordCommand(
        repository.user.id,
        "Replacement1",
        CONTEXT,
    )
    result = await service.replace_password(command)
    assert hasher.values == ["Replacement1"]
    assert result.user.failed_login_attempts == 0
    assert result.user.locked_until is None
    assert result.revoked_sessions == 2
    assert uow.commits == 1
    assert repository.validated_account_statuses == [repository.account.status]
    assert audit.events[0].event_type == "ops.client_user.password_replaced"
    assert "Replacement1" not in repr(command)
    assert "Replacement1" not in repr(audit.events[0])


@pytest.mark.asyncio
async def test_password_replacement_rejects_invalid_and_archived_users() -> None:
    service, repository, _, uow, hasher = _service()
    for password in ("short", "alllowercase1"):
        with pytest.raises(ClientIAMError) as exc_info:
            await service.replace_password(
                ReplaceClientPasswordCommand(repository.user.id, password, CONTEXT)
            )
        _assert_error(exc_info, "client_password_invalid")
    assert not hasher.values

    repository.user = replace(repository.user, status="archived")
    with pytest.raises(ClientIAMError) as exc_info:
        await service.replace_password(
            ReplaceClientPasswordCommand(repository.user.id, "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_invalid_status_transition")
    assert uow.rollbacks == 1

    with pytest.raises(ClientIAMError) as exc_info:
        await service.replace_password(
            ReplaceClientPasswordCommand(uuid4(), "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_user_not_found")
    assert uow.rollbacks == 2


@pytest.mark.asyncio
async def test_password_replacement_rejects_missing_locked_identity_edges() -> None:
    repository = FakeRepository()
    service, _, audit, uow, hasher = _service(repository)
    original_account = repository.account
    repository.account = _account()

    with pytest.raises(ClientIAMError) as exc_info:
        await service.replace_password(
            ReplaceClientPasswordCommand(repository.user.id, "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_account_not_found")

    repository.account = original_account
    original_get_user = repository.get_user

    async def lose_scoped_user(user_id, *, account_id=None, for_update=False):
        if account_id is not None:
            return None
        return await original_get_user(
            user_id,
            account_id=account_id,
            for_update=for_update,
        )

    repository.get_user = lose_scoped_user  # type: ignore[method-assign]
    with pytest.raises(ClientIAMError) as exc_info:
        await service.replace_password(
            ReplaceClientPasswordCommand(repository.user.id, "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_user_not_found")
    assert not audit.events
    assert not hasher.values
    assert uow.commits == 0 and uow.rollbacks == 2


@pytest.mark.asyncio
async def test_password_aggregate_failure_rolls_back_before_hash_or_mutation() -> None:
    repository = FakeRepository()
    repository.fail_at = "validate_account_auth_aggregate"
    service, _, audit, uow, hasher = _service(repository)

    with pytest.raises(RuntimeError, match="validate_account_auth_aggregate"):
        await service.replace_password(
            ReplaceClientPasswordCommand(repository.user.id, "StrongPass1", CONTEXT)
        )

    assert not hasher.values
    assert "replace_user_password" not in repository.calls
    assert "revoke_user_sessions" not in repository.calls
    assert not audit.events
    assert uow.commits == 0 and uow.rollbacks == 1


@pytest.mark.asyncio
async def test_explicit_session_revocation_is_repeatable_and_audited() -> None:
    service, repository, audit, uow, _ = _service()
    first = await service.revoke_account_sessions(
        account_id=repository.account.id,
        context=CONTEXT,
    )
    repository.revoked_user = 0
    second = await service.revoke_user_sessions(
        user_id=repository.user.id,
        context=CONTEXT,
    )
    assert first.revoked_sessions == 3
    assert second.revoked_sessions == 0
    assert [event.event_type for event in audit.events] == [
        "ops.client_account.sessions_revoked",
        "ops.client_user.sessions_revoked",
    ]
    assert uow.commits == 2


@pytest.mark.asyncio
async def test_session_revocation_missing_targets_roll_back_safely() -> None:
    service, _, _, uow, _ = _service()
    with pytest.raises(ClientIAMError) as exc_info:
        await service.revoke_account_sessions(account_id=uuid4(), context=CONTEXT)
    _assert_error(exc_info, "client_account_not_found")
    with pytest.raises(ClientIAMError) as exc_info:
        await service.revoke_user_sessions(user_id=uuid4(), context=CONTEXT)
    _assert_error(exc_info, "client_user_not_found")
    assert uow.rollbacks == 2


@pytest.mark.asyncio
async def test_list_queries_are_scoped_and_missing_account_is_stable() -> None:
    service, repository, _, _, _ = _service()
    assert await service.list_accounts() == [repository.account]
    assert await service.list_users(repository.account.id) == [repository.user]
    with pytest.raises(ClientIAMError) as exc_info:
        await service.list_users(uuid4())
    _assert_error(exc_info, "client_account_not_found")


@pytest.mark.asyncio
async def test_invalid_email_and_operator_context_are_rejected_safely() -> None:
    service, _, _, _, _ = _service()
    with pytest.raises(ClientIAMError) as exc_info:
        await service.create_account(
            CreateClientAccountCommand("invalid", "StrongPass1", CONTEXT)
        )
    _assert_error(exc_info, "client_user_email_invalid")

    with pytest.raises(ClientIAMError) as exc_info:
        await service.create_account(
            CreateClientAccountCommand(
                "owner@example.test",
                "StrongPass1",
                OperatorContext(env="prod", correlation_id="unsafe\nvalue"),
            )
        )
    _assert_error(exc_info, "client_operation_context_invalid")

    with pytest.raises(ClientIAMError) as exc_info:
        await service.transition_account(
            account_id=uuid4(),
            action="delete",
            context=CONTEXT,
        )
    _assert_error(exc_info, "client_invalid_status_transition")


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("blocked", "blocked"),
        ("active", "active"),
        ("invalid", "archived"),
    ],
)
def test_transition_validator_rejects_impossible_internal_pairs(
    current: str,
    target: str,
) -> None:
    with pytest.raises(ClientIAMError) as exc_info:
        _validate_transition(current, target)
    _assert_error(exc_info, "client_invalid_status_transition")
