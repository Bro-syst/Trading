from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.infrastructure.config.settings import Settings
from app.modules.client_iam.api.admin_schemas import (
    AdminClientCreationResponseValidator,
)
from app.modules.client_iam.application.admin_management_dto import (
    AddAdminClientUserCommand,
    AdminClientAccount,
    AdminClientUser,
    CreateAdminClientAccountCommand,
    ReplaceAdminClientPasswordCommand,
)
from app.modules.client_iam.application.admin_management_service import (
    AdminClientManagementService,
)
from app.modules.client_iam.application.errors import (
    ClientManagementError,
    ClientUserEmailConflict,
)

NOW = datetime(2026, 8, 27, 16, 0, tzinfo=UTC)
ACTOR = uuid4()
KEY = "idempotency-key-0001"


class FakeUoW:
    def __init__(self, *, fail_commit: bool = False) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.fail_commit = fail_commit

    async def commit(self) -> None:
        self.commits += 1
        if self.fail_commit:
            raise RuntimeError("commit failure")

    async def rollback(self) -> None:
        self.rollbacks += 1


class FakeAudit:
    def __init__(self, *, fail: bool = False) -> None:
        self.events = []
        self.fail = fail

    async def write(self, event):
        if self.fail:
            raise RuntimeError("audit failure")
        self.events.append(event)
        return object()


class FakeHasher:
    def __init__(self) -> None:
        self.values: list[str] = []

    def hash(self, value: str) -> str:
        self.values.append(value)
        return f"hashed:{value}"


class FakeRepository:
    def __init__(self) -> None:
        self.now = NOW
        self.account = AdminClientAccount(uuid4(), "active", NOW, NOW)
        self.user = AdminClientUser(
            uuid4(),
            self.account.id,
            "existing@example.test",
            "client_admin",
            "active",
            True,
            None,
            NOW,
            NOW,
        )
        self.records = {}
        self.created_accounts = 0
        self.created_users = 0
        self.revoked_account = 3
        self.revoked_user = 2
        self.reset_counts = (1, 2)
        self.aggregate_statuses: list[str] = []
        self.auth_status: bool | None = None
        self.password_hash: str | None = None
        self.fail_email_conflict = False
        self.force_idempotency_conflict_without_record = False
        self.locked_idempotency_record = None
        self.missing_locked_account = False
        self.missing_locked_user = False
        self.calls: list[str] = []

    async def database_now(self):
        self.calls.append("database_now")
        return self.now

    def _record_key(self, record):
        return (
            record.admin_actor_id,
            record.operation_code,
            record.idempotency_key_hash,
        )

    async def insert_idempotency_record(self, record):
        self.calls.append("insert_idempotency_record")
        if self.force_idempotency_conflict_without_record:
            return False
        key = self._record_key(record)
        if key in self.records:
            return False
        self.records[key] = record
        return True

    async def get_idempotency_record(self, **kwargs):
        self.calls.append(f"get_idempotency_record:{kwargs.get('for_update', False)}")
        if kwargs.get("for_update") and self.locked_idempotency_record is not None:
            return self.locked_idempotency_record
        return self.records.get(
            (
                kwargs["admin_actor_id"],
                kwargs["operation_code"],
                kwargs["idempotency_key_hash"],
            )
        )

    async def replace_idempotency_record(self, **kwargs):
        self.calls.append("replace_idempotency_record")
        key, existing = next(
            (key, value)
            for key, value in self.records.items()
            if value.id == kwargs["record_id"]
        )
        self.records[key] = replace(
            existing,
            request_fingerprint=kwargs["request_fingerprint"],
            response_json=dict(kwargs["response_json"]),
            created_at=kwargs["created_at"],
            expires_at=kwargs["expires_at"],
        )

    async def list_accounts(self, *, limit, offset):
        return [self.account][offset : offset + limit], 1

    async def get_account(self, account_id, *, for_update=False):
        self.calls.append(f"get_account:{for_update}")
        if for_update and self.missing_locked_account:
            return None
        return self.account if account_id == self.account.id else None

    async def list_users(self, *, account_id, limit, offset):
        items = [self.user] if account_id == self.account.id else []
        return items[offset : offset + limit], len(items)

    async def get_user(self, user_id, *, account_id=None, for_update=False):
        self.calls.append(f"get_user:{for_update}")
        if for_update and self.missing_locked_user:
            return None
        if user_id != self.user.id:
            return None
        if account_id is not None and account_id != self.user.client_account_id:
            return None
        return self.user

    async def get_user_by_email(self, email_normalized):
        self.calls.append("get_user_by_email")
        if email_normalized == self.user.email.lower():
            return self.user
        return None

    async def create_account_with_primary_user(self, **kwargs):
        self.calls.append("create_account_with_primary_user")
        if self.fail_email_conflict:
            raise ClientUserEmailConflict
        self.account = kwargs["account"]
        self.user = kwargs["user"]
        self.password_hash = kwargs["password_hash"]
        self.created_accounts += 1
        self.created_users += 1

    async def create_user(self, **kwargs):
        self.calls.append("create_user")
        if self.fail_email_conflict:
            raise ClientUserEmailConflict
        self.user = kwargs["user"]
        self.password_hash = kwargs["password_hash"]
        self.created_users += 1

    async def validate_account_auth_aggregate(self, *, account_id, account_status):
        self.calls.append("validate_account_auth_aggregate")
        self.aggregate_statuses.append(account_status)

    async def set_account_status(self, *, account_id, status, now):
        self.calls.append("set_account_status")
        self.account = replace(self.account, status=status, updated_at=now)
        return self.account

    async def synchronize_account_auth_statuses(self, **kwargs):
        self.calls.append("synchronize_account_auth_statuses")

    async def set_user_status_and_auth(self, *, user_id, status, auth_active, now):
        self.calls.append("set_user_status_and_auth")
        self.auth_status = auth_active
        self.user = replace(self.user, status=status, updated_at=now)
        return self.user

    async def replace_user_password(self, *, user_id, password_hash, now):
        self.calls.append("replace_user_password")
        self.password_hash = password_hash
        return self.user

    async def revoke_account_sessions(self, *, account_id, now, reason):
        self.calls.append("revoke_account_sessions")
        return self.revoked_account

    async def revoke_user_sessions(self, *, user_id, now, reason):
        self.calls.append("revoke_user_sessions")
        return self.revoked_user

    async def reset_user_totp(self, *, user_id, now):
        self.calls.append("reset_user_totp")
        self.user = replace(self.user, totp_enabled=False)
        return self.reset_counts


def _service(
    repository: FakeRepository | None = None,
    *,
    uow: FakeUoW | None = None,
    audit: FakeAudit | None = None,
    hasher: FakeHasher | None = None,
):
    repository = repository or FakeRepository()
    uow = uow or FakeUoW()
    audit = audit or FakeAudit()
    hasher = hasher or FakeHasher()
    service = AdminClientManagementService(
        settings=Settings(app_env="test"),
        repository=repository,
        unit_of_work=uow,
        audit_writer=audit,
        response_validator=AdminClientCreationResponseValidator(),
        password_hasher=hasher,
    )
    return service, repository, uow, audit, hasher


def _create_command(**kwargs) -> CreateAdminClientAccountCommand:
    return CreateAdminClientAccountCommand(
        actor_id=kwargs.get("actor_id", ACTOR),
        idempotency_key=kwargs.get("key", KEY),
        email=kwargs.get("email", "new@example.test"),
        password=kwargs.get("password", "StrongPass1"),
    )


@pytest.mark.asyncio
async def test_create_account_claims_before_target_and_persists_safe_response() -> None:
    service, repository, uow, audit, hasher = _service()

    result = await service.create_account(_create_command())

    assert result.primary_user.client_account_id == result.account.id
    assert result.primary_user.role_code == "client_admin"
    assert repository.created_accounts == repository.created_users == 1
    assert repository.calls.index("insert_idempotency_record") < repository.calls.index(
        "create_account_with_primary_user"
    )
    record = next(iter(repository.records.values()))
    assert record.success_http_status == 201
    assert record.expires_at - record.created_at == timedelta(hours=24)
    assert len(record.idempotency_key_hash) == len(record.request_fingerprint) == 64
    assert KEY not in repr(record)
    assert "StrongPass1" not in repr(record)
    assert "password" not in str(record.response_json).lower()
    assert hasher.values == ["StrongPass1"]
    assert repository.password_hash == "hashed:StrongPass1"
    assert uow.commits == 1 and uow.rollbacks == 0
    event = audit.events[0]
    assert event.event_type == "admin.client_account.created"
    assert event.subject_id == ACTOR
    assert event.metadata["actor_id"] == str(ACTOR)


@pytest.mark.asyncio
async def test_same_key_same_normalized_intent_replays_identical_response() -> None:
    service, repository, uow, audit, _ = _service()
    first = await service.create_account(_create_command(email="New@Example.Test"))
    calls_after_first = repository.created_accounts

    second = await service.create_account(_create_command(email="new@example.test"))

    assert second == first
    assert repository.created_accounts == calls_after_first == 1
    assert len(audit.events) == 1
    assert uow.commits == 1
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_same_key_changed_intent_conflicts_without_target_or_audit() -> None:
    service, repository, uow, audit, _ = _service()
    await service.create_account(_create_command())

    with pytest.raises(ClientManagementError) as exc:
        await service.create_account(_create_command(password="DifferentPass1"))

    assert exc.value.code == "idempotency_key_conflict"
    assert repository.created_accounts == 1
    assert len(audit.events) == 1
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_expired_key_is_locked_replaced_and_may_represent_new_intent() -> None:
    service, repository, _, audit, _ = _service()
    first = await service.create_account(_create_command())
    key, record = next(iter(repository.records.items()))
    repository.records[key] = replace(record, expires_at=NOW - timedelta(seconds=1))
    repository.now = NOW + timedelta(days=2)

    second = await service.create_account(
        _create_command(email="second@example.test", password="SecondPass1")
    )

    assert second != first
    assert repository.created_accounts == 2
    assert "get_idempotency_record:True" in repository.calls
    assert "replace_idempotency_record" in repository.calls
    assert len(audit.events) == 2


@pytest.mark.asyncio
async def test_idempotency_is_scoped_by_actor_operation_and_key() -> None:
    service, repository, _, _, _ = _service()
    await service.create_account(_create_command())
    second_actor = uuid4()
    await service.create_account(
        _create_command(actor_id=second_actor, email="other@example.test")
    )
    account_id = repository.account.id
    await service.add_user(
        AddAdminClientUserCommand(
            actor_id=ACTOR,
            client_account_id=account_id,
            idempotency_key=KEY,
            email="member@example.test",
            password="MemberPass1",
            role_code="CLIENT_USER",
        )
    )

    assert len(repository.records) == 3
    assert repository.created_accounts == 2
    assert repository.created_users == 3


@pytest.mark.asyncio
async def test_add_user_replay_account_checks_and_inactive_failure() -> None:
    service, repository, uow, audit, _ = _service()
    command = AddAdminClientUserCommand(
        ACTOR,
        repository.account.id,
        KEY,
        "member@example.test",
        "MemberPass1",
        "client_user",
    )

    first = await service.add_user(command)
    replay = await service.add_user(command)

    assert replay == first
    assert repository.created_users == 1
    assert len(audit.events) == 1
    assert uow.rollbacks == 1

    other_repository = FakeRepository()
    other_repository.account = replace(other_repository.account, status="blocked")
    other_service, _, other_uow, _, _ = _service(other_repository)
    with pytest.raises(ClientManagementError) as exc:
        await other_service.add_user(
            replace(command, client_account_id=other_repository.account.id)
        )
    assert exc.value.code == "client_account_inactive"
    assert other_uow.rollbacks == 1


@pytest.mark.asyncio
async def test_creation_email_conflict_rolls_back_idempotency_claim() -> None:
    repository = FakeRepository()
    repository.fail_email_conflict = True
    service, _, uow, audit, _ = _service(repository)

    with pytest.raises(ClientManagementError) as exc:
        await service.create_account(_create_command())

    assert exc.value.code == "client_user_email_exists"
    assert uow.rollbacks == 1
    assert audit.events == []


@pytest.mark.asyncio
async def test_read_queries_return_frozen_pages_and_not_found_errors() -> None:
    service, repository, _, _, _ = _service()

    accounts = await service.list_accounts(limit=50, offset=0)
    account = await service.get_account(repository.account.id)
    users = await service.list_users(
        account_id=repository.account.id,
        limit=10,
        offset=0,
    )
    user = await service.get_user(repository.user.id)

    assert accounts.items == [account]
    assert users.items == [user]
    for invalid in ((0, 0), (201, 0), (50, -1)):
        with pytest.raises(ClientManagementError, match="validation_error"):
            await service.list_accounts(limit=invalid[0], offset=invalid[1])
    with pytest.raises(ClientManagementError, match="client_account_not_found"):
        await service.get_account(uuid4())
    with pytest.raises(ClientManagementError, match="client_user_not_found"):
        await service.get_user(uuid4())
    with pytest.raises(ClientManagementError, match="client_account_not_found"):
        await service.list_users(account_id=uuid4(), limit=50, offset=0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target", "action", "expected_status", "expected_revoked"),
    [
        ("account", "block", "blocked", 3),
        ("account", "archive", "archived", 3),
        ("user", "block", "blocked", 2),
        ("user", "archive", "archived", 2),
    ],
)
async def test_lifecycle_transitions_revoke_and_audit(
    target: str,
    action: str,
    expected_status: str,
    expected_revoked: int,
) -> None:
    service, repository, uow, audit, _ = _service()

    if target == "account":
        result = await service.transition_account(
            actor_id=ACTOR,
            account_id=repository.account.id,
            action=action,
        )
    else:
        result = await service.transition_user(
            actor_id=ACTOR,
            user_id=repository.user.id,
            action=action,
        )

    assert result.status == expected_status
    assert result.revoked_sessions == expected_revoked
    assert uow.commits == 1
    assert audit.events[0].event_type.endswith(
        "blocked" if expected_status == "blocked" else "archived"
    )
    assert "password" not in str(audit.events[0].metadata).lower()


@pytest.mark.asyncio
async def test_lifecycle_repeat_unblock_and_terminal_matrix() -> None:
    service, repository, uow, audit, _ = _service()
    blocked = await service.transition_account(
        actor_id=ACTOR,
        account_id=repository.account.id,
        action="block",
    )
    repeated = await service.transition_account(
        actor_id=ACTOR,
        account_id=repository.account.id,
        action="block",
    )
    active = await service.transition_account(
        actor_id=ACTOR,
        account_id=repository.account.id,
        action="unblock",
    )
    repeated_active = await service.transition_account(
        actor_id=ACTOR,
        account_id=repository.account.id,
        action="unblock",
    )

    assert blocked.status == repeated.status == "blocked"
    assert repeated.revoked_sessions == 0
    assert active.status == repeated_active.status == "active"
    assert repeated_active.revoked_sessions == 0
    assert len(audit.events) == 2
    assert uow.commits == 4

    repository.account = replace(repository.account, status="archived")
    with pytest.raises(ClientManagementError, match="client_invalid_status_transition"):
        await service.transition_account(
            actor_id=ACTOR,
            account_id=repository.account.id,
            action="unblock",
        )


@pytest.mark.asyncio
async def test_explicit_revoke_password_and_totp_reset_are_atomic_and_safe() -> None:
    service, repository, uow, audit, hasher = _service()

    account_revoke = await service.revoke_account_sessions(
        actor_id=ACTOR,
        account_id=repository.account.id,
    )
    user_revoke = await service.revoke_user_sessions(
        actor_id=ACTOR,
        user_id=repository.user.id,
    )
    password = await service.replace_password(
        ReplaceAdminClientPasswordCommand(
            ACTOR,
            repository.user.id,
            "ReplacementPass1",
        )
    )
    reset = await service.reset_totp(actor_id=ACTOR, user_id=repository.user.id)

    assert account_revoke.revoked_sessions == 3
    assert user_revoke.revoked_sessions == password.revoked_sessions == 2
    assert reset.revoked_sessions == 2
    assert reset.status == "active"
    assert repository.user.totp_enabled is False
    assert repository.password_hash == "hashed:ReplacementPass1"
    assert hasher.values == ["ReplacementPass1"]
    assert uow.commits == 4
    assert [event.event_type for event in audit.events] == [
        "admin.client_account.sessions_revoked",
        "admin.client_user.sessions_revoked",
        "admin.client_user.password_replaced",
        "admin.client_user.totp_reset",
    ]
    assert all("ReplacementPass1" not in repr(event) for event in audit.events)


@pytest.mark.asyncio
async def test_archived_password_and_totp_commands_fail_without_effects() -> None:
    repository = FakeRepository()
    repository.user = replace(repository.user, status="archived")
    service, _, uow, audit, _ = _service(repository)

    with pytest.raises(ClientManagementError, match="client_invalid_status_transition"):
        await service.replace_password(
            ReplaceAdminClientPasswordCommand(ACTOR, repository.user.id, "StrongPass1")
        )
    with pytest.raises(ClientManagementError, match="client_invalid_status_transition"):
        await service.reset_totp(actor_id=ACTOR, user_id=repository.user.id)

    assert uow.rollbacks == 2
    assert audit.events == []


@pytest.mark.asyncio
async def test_audit_and_commit_failures_rollback() -> None:
    audit = FakeAudit(fail=True)
    service, repository, uow, _, _ = _service(audit=audit)
    with pytest.raises(RuntimeError, match="audit failure"):
        await service.revoke_user_sessions(actor_id=ACTOR, user_id=repository.user.id)
    assert uow.rollbacks == 1

    failing_uow = FakeUoW(fail_commit=True)
    service, repository, _, _, _ = _service(uow=failing_uow)
    with pytest.raises(RuntimeError, match="commit failure"):
        await service.revoke_account_sessions(
            actor_id=ACTOR,
            account_id=repository.account.id,
        )
    assert failing_uow.rollbacks == 1


@pytest.mark.parametrize(
    ("command", "code"),
    [
        (_create_command(key=None), "idempotency_key_required"),
        (_create_command(key="short"), "validation_error"),
        (_create_command(key="x" * 129), "validation_error"),
        (_create_command(key="x" * 15 + "\n"), "validation_error"),
        (_create_command(password="short"), "password_policy_failed"),
        (_create_command(password="alllowercase1"), "password_policy_failed"),
        (_create_command(email="invalid"), "validation_error"),
    ],
)
@pytest.mark.asyncio
async def test_creation_input_validation_is_stable(command, code: str) -> None:
    service, repository, uow, _, _ = _service()

    with pytest.raises(ClientManagementError) as exc:
        await service.create_account(command)

    assert exc.value.code == code
    assert repository.records == {}
    assert uow.commits == uow.rollbacks == 0


@pytest.mark.asyncio
async def test_add_user_invalid_role_maps_exact_error() -> None:
    service, repository, _, _, _ = _service()
    with pytest.raises(ClientManagementError) as exc:
        await service.add_user(
            AddAdminClientUserCommand(
                ACTOR,
                repository.account.id,
                KEY,
                "member@example.test",
                "MemberPass1",
                "owner",
            )
        )
    assert exc.value.code == "client_invalid_role"


@pytest.mark.asyncio
async def test_creation_duplicate_and_add_user_failure_matrix_rolls_back() -> None:
    repository = FakeRepository()
    service, _, uow, audit, _ = _service(repository)
    with pytest.raises(ClientManagementError, match="client_user_email_exists"):
        await service.create_account(_create_command(email=repository.user.email))
    assert uow.rollbacks == 1 and audit.events == []

    repository = FakeRepository()
    service, _, uow, _, _ = _service(repository)
    missing = AddAdminClientUserCommand(
        ACTOR, uuid4(), KEY, "member@example.test", "MemberPass1", "client_user"
    )
    with pytest.raises(ClientManagementError, match="client_account_not_found"):
        await service.add_user(missing)
    assert uow.rollbacks == 1

    repository = FakeRepository()
    service, _, uow, _, _ = _service(repository)
    duplicate = AddAdminClientUserCommand(
        ACTOR,
        repository.account.id,
        KEY,
        repository.user.email,
        "MemberPass1",
        "client_user",
    )
    with pytest.raises(ClientManagementError, match="client_user_email_exists"):
        await service.add_user(duplicate)
    assert uow.rollbacks == 1

    repository = FakeRepository()
    repository.fail_email_conflict = True
    service, _, uow, _, _ = _service(repository)
    conflict = AddAdminClientUserCommand(
        ACTOR,
        repository.account.id,
        KEY,
        "member@example.test",
        "MemberPass1",
        "client_user",
    )
    with pytest.raises(ClientManagementError, match="client_user_email_exists"):
        await service.add_user(conflict)
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_lifecycle_not_found_repeat_and_corrupt_state_matrix() -> None:
    service, repository, uow, audit, _ = _service()
    with pytest.raises(ClientManagementError, match="client_account_not_found"):
        await service.transition_account(
            actor_id=ACTOR, account_id=uuid4(), action="block"
        )
    with pytest.raises(ClientManagementError, match="client_account_not_found"):
        await service.revoke_account_sessions(actor_id=ACTOR, account_id=uuid4())
    with pytest.raises(ClientManagementError, match="client_user_not_found"):
        await service.transition_user(actor_id=ACTOR, user_id=uuid4(), action="block")
    with pytest.raises(ClientManagementError, match="client_invalid_status_transition"):
        await service.transition_account(
            actor_id=ACTOR, account_id=repository.account.id, action="unknown"
        )

    blocked = await service.transition_user(
        actor_id=ACTOR, user_id=repository.user.id, action="block"
    )
    repeated = await service.transition_user(
        actor_id=ACTOR, user_id=repository.user.id, action="block"
    )
    assert blocked.status == repeated.status == "blocked"
    assert repeated.revoked_sessions == 0
    assert len(audit.events) == 1

    repository.account = replace(repository.account, status="corrupt")
    with pytest.raises(ClientManagementError, match="client_invalid_status_transition"):
        await service.transition_account(
            actor_id=ACTOR, account_id=repository.account.id, action="block"
        )
    assert uow.rollbacks == 4


@pytest.mark.asyncio
async def test_locked_user_disappearance_maps_stable_not_found_errors() -> None:
    repository = FakeRepository()
    repository.missing_locked_account = True
    service, _, uow, _, _ = _service(repository)
    with pytest.raises(ClientManagementError, match="client_account_not_found"):
        await service.revoke_user_sessions(actor_id=ACTOR, user_id=repository.user.id)
    assert uow.rollbacks == 1

    repository = FakeRepository()
    repository.missing_locked_user = True
    service, _, uow, _, _ = _service(repository)
    with pytest.raises(ClientManagementError, match="client_user_not_found"):
        await service.reset_totp(actor_id=ACTOR, user_id=repository.user.id)
    assert uow.rollbacks == 1


@pytest.mark.asyncio
async def test_idempotency_invariant_and_refresh_during_lock_are_safe() -> None:
    repository = FakeRepository()
    repository.force_idempotency_conflict_without_record = True
    service, _, uow, _, _ = _service(repository)
    with pytest.raises(RuntimeError, match="idempotency invariant"):
        await service.create_account(_create_command())
    assert uow.rollbacks == 1

    service, repository, uow, _, _ = _service()
    first = await service.create_account(_create_command())
    key, record = next(iter(repository.records.items()))
    repository.records[key] = replace(record, expires_at=NOW - timedelta(seconds=1))
    repository.now = NOW + timedelta(days=2)
    repository.locked_idempotency_record = replace(
        record,
        expires_at=repository.now + timedelta(minutes=5),
    )
    replay = await service.create_account(_create_command())
    assert replay == first
    assert "replace_idempotency_record" not in repository.calls
    assert uow.rollbacks == 1

    repository.records[key] = replace(record, expires_at=NOW - timedelta(seconds=1))
    with pytest.raises(ClientManagementError, match="idempotency_key_conflict"):
        await service.create_account(_create_command(password="DifferentPass1"))
    assert uow.rollbacks == 2
