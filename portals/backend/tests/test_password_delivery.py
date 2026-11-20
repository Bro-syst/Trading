from __future__ import annotations

import asyncio
import base64
import smtplib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.infrastructure.config.settings import Settings
from app.infrastructure.email.capability_protector import (
    PasswordDeliveryCapabilityProtector,
    PasswordDeliveryProtectionError,
)
from app.infrastructure.email.contracts import (
    ClaimedEmailDelivery,
    EmailProviderError,
    OutgoingEmail,
)
from app.infrastructure.email.link_builder import build_password_delivery_link
from app.infrastructure.email.runner import (
    PasswordDeliveryBatchError,
    PasswordDeliveryRunner,
)
from app.infrastructure.email.smtp_provider import SMTPEmailProvider
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.opaque_tokens import OpaqueTokenService

DELIVERY_KEY = "password-delivery-active-key-0123456789abcdef"
OLD_DELIVERY_KEY = "password-delivery-retired-key-0123456789abcdef"


def _settings(**overrides) -> Settings:
    values = {
        "cookie_secure": False,
        "password_delivery_wrap_key": DELIVERY_KEY,
        "email_delivery_provider": "disabled",
    }
    values.update(overrides)
    return Settings(**values)


def test_capability_aead_roundtrip_tamper_binding_and_rotation() -> None:
    outbox_id = uuid4()
    token_id = uuid4()
    token = "raw-password-capability-marker"
    old = PasswordDeliveryCapabilityProtector(
        _settings(password_delivery_wrap_key=OLD_DELIVERY_KEY)
    )
    envelope = old.protect(
        token=token,
        recipient_email="client@example.test",
        outbox_id=outbox_id,
        token_id=token_id,
        contour=PortalContour.CLIENT_PANEL,
        purpose="reset",
        template_key="client_password_reset",
    )
    active = PasswordDeliveryCapabilityProtector(
        _settings(password_delivery_previous_wrap_keys=(OLD_DELIVERY_KEY,))
    )
    revealed = active.reveal(
        envelope,
        outbox_id=outbox_id,
        token_id=token_id,
        contour=PortalContour.CLIENT_PANEL,
        purpose="reset",
        template_key="client_password_reset",
    )
    assert revealed.token == token
    assert revealed.recipient_email == "client@example.test"
    assert token not in envelope
    assert token not in repr(revealed)

    for changed in (
        {"outbox_id": uuid4()},
        {"token_id": uuid4()},
        {"contour": PortalContour.ADMIN_PANEL},
        {"purpose": "setup"},
        {"template_key": "other"},
    ):
        arguments = {
            "outbox_id": outbox_id,
            "token_id": token_id,
            "contour": PortalContour.CLIENT_PANEL,
            "purpose": "reset",
            "template_key": "client_password_reset",
            **changed,
        }
        with pytest.raises(PasswordDeliveryProtectionError):
            active.reveal(envelope, **arguments)

    tampered = f"{envelope[:-1]}{'A' if envelope[-1] != 'A' else 'B'}"
    with pytest.raises(PasswordDeliveryProtectionError):
        active.reveal(
            tampered,
            outbox_id=outbox_id,
            token_id=token_id,
            contour=PortalContour.CLIENT_PANEL,
            purpose="reset",
            template_key="client_password_reset",
        )

    prefix, key_id, encoded = envelope.split(":", 2)
    encrypted = base64.urlsafe_b64decode(encoded + ("=" * (-len(encoded) % 4)))
    noncanonical_alias = next(
        candidate
        for character in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        if character != encoded[-1]
        if (
            candidate := f"{encoded[:-1]}{character}"
        )
        if base64.urlsafe_b64decode(
            candidate + ("=" * (-len(candidate) % 4))
        )
        == encrypted
    )
    with pytest.raises(PasswordDeliveryProtectionError):
        active.reveal(
            f"{prefix}:{key_id}:{noncanonical_alias}",
            outbox_id=outbox_id,
            token_id=token_id,
            contour=PortalContour.CLIENT_PANEL,
            purpose="reset",
            template_key="client_password_reset",
        )


@pytest.mark.parametrize(
    ("contour", "purpose", "expected"),
    [
        (
            PortalContour.ADMIN_PANEL,
            "setup",
            "http://localhost:5173/password-setup#setup_token=a%2Fb%3Fc",
        ),
        (
            PortalContour.ADMIN_PANEL,
            "reset",
            "http://localhost:5173/password-reset/confirm#reset_token=a%2Fb%3Fc",
        ),
        (
            PortalContour.CLIENT_PANEL,
            "setup",
            "http://localhost:5174/password/setup#setup_token=a%2Fb%3Fc",
        ),
        (
            PortalContour.CLIENT_PANEL,
            "reset",
            "http://localhost:5174/password/reset/confirm#reset_token=a%2Fb%3Fc",
        ),
    ],
)
def test_link_builder_uses_only_contour_specific_fragments(
    contour: PortalContour,
    purpose: str,
    expected: str,
) -> None:
    link = build_password_delivery_link(
        settings=_settings(),
        contour=contour,
        purpose=purpose,
        token="a/b?c",
    )
    assert link == expected
    assert "?token=" not in link
    assert link.index("#") < link.index("token=")


class _Context:
    async def __aenter__(self):
        return self.owner

    async def __aexit__(self, *_args):
        return False

    def __init__(self, owner) -> None:
        self.owner = owner


class _Session:
    def __init__(self) -> None:
        self.events = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def begin(self):
        return _Context(self)

    def add(self, value):
        self.events.append(value)

    async def flush(self):
        return None


class _Factory:
    def __call__(self):
        return _Session()


class _Provider:
    def __init__(self, failure: EmailProviderError | None = None) -> None:
        self.failure = failure
        self.messages = []

    async def send(self, message) -> None:
        if self.failure:
            raise self.failure
        self.messages.append(message)


@pytest.mark.asyncio
async def test_runner_maps_unexpected_batch_exception_to_safe_boundary(
    monkeypatch,
) -> None:
    marker = "unexpected-delivery-secret-marker"

    class Repository:
        def __init__(self, _session) -> None:
            pass

        async def claim_batch(self, **_kwargs):
            return [object()]

    monkeypatch.setattr(
        "app.infrastructure.email.runner.SQLAlchemyEmailDeliveryRepository",
        Repository,
    )
    runner = PasswordDeliveryRunner(
        settings=_settings(),
        session_factory=_Factory(),  # type: ignore[arg-type]
        provider=_Provider(),
        worker_id="failure-worker",
    )

    async def fail_delivery(_claim):
        raise RuntimeError(marker)

    monkeypatch.setattr(runner, "_deliver", fail_delivery)
    with pytest.raises(PasswordDeliveryBatchError) as exc_info:
        await runner.run_once()

    assert str(exc_info.value) == "Password delivery batch failed."
    assert marker not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


class _SMTPClient:
    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs
        self.logged_in = None
        self.started_tls = False
        self.message = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def starttls(self, *, context) -> None:
        assert context is not None
        self.started_tls = True

    def login(self, username, password) -> None:
        self.logged_in = (username, password)

    def send_message(self, message) -> None:
        self.message = message


@pytest.mark.parametrize(
    ("security", "uses_ssl", "starts_tls"),
    [("tls", True, False), ("starttls", False, True), ("none", False, False)],
)
def test_smtp_provider_constructs_expected_transport_and_safe_idempotency_headers(
    monkeypatch,
    security: str,
    uses_ssl: bool,
    starts_tls: bool,
) -> None:
    clients = []

    def client_factory(*args, **kwargs):
        client = _SMTPClient(*args, **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(smtplib, "SMTP_SSL" if uses_ssl else "SMTP", client_factory)
    settings = _settings(
        email_delivery_provider="smtp",
        smtp_host="smtp.example.test",
        smtp_port=2525,
        smtp_username="mailer",
        smtp_password="smtp-password-marker",
        smtp_from_address="portal@example.test",
        smtp_security=security,
    )
    provider = SMTPEmailProvider(settings)
    message_id = uuid4()
    provider._send_sync(
        OutgoingEmail(
            message_id=message_id,
            recipient_email="user@example.test",
            subject="Password reset",
            body_text="Safe body",
            idempotency_key=str(message_id),
        )
    )

    assert len(clients) == 1
    client = clients[0]
    assert client.args[:2] == ("smtp.example.test", 2525)
    assert client.started_tls is starts_tls
    assert client.logged_in == ("mailer", "smtp-password-marker")
    assert client.message["Message-ID"] == f"<{message_id}@otc>"
    assert client.message["X-Idempotency-Key"] == str(message_id)
    assert client.message["To"] == "user@example.test"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "error_code", "retryable"),
    [
        (TimeoutError(), "PROVIDER_TIMEOUT", True),
        (smtplib.SMTPAuthenticationError(535, b"rejected"), "PROVIDER_AUTH_FAILED", False),
        (smtplib.SMTPRecipientsRefused({}), "RECIPIENT_REJECTED", False),
        (smtplib.SMTPServerDisconnected("down"), "PROVIDER_UNAVAILABLE", True),
        (OSError("network marker"), "PROVIDER_UNAVAILABLE", True),
    ],
)
async def test_smtp_provider_maps_failures_to_bounded_safe_classes(
    monkeypatch,
    failure: Exception,
    error_code: str,
    retryable: bool,
) -> None:
    async def fail_to_thread(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr("app.infrastructure.email.smtp_provider.asyncio.to_thread", fail_to_thread)
    provider = SMTPEmailProvider(
        _settings(
            email_delivery_provider="smtp",
            smtp_host="smtp.example.test",
            smtp_username="mailer",
            smtp_password="smtp-password-marker",
            smtp_from_address="portal@example.test",
        )
    )
    with pytest.raises(EmailProviderError) as exc_info:
        await provider.send(
            OutgoingEmail(
                message_id=uuid4(),
                recipient_email="user@example.test",
                subject="Password reset",
                body_text="Safe body",
                idempotency_key="stable-id",
            )
        )
    assert exc_info.value.error_code == error_code
    assert exc_info.value.retryable is retryable
    assert "smtp-password-marker" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_runner_decrypts_only_for_send_and_records_safe_outcomes(monkeypatch) -> None:
    token = "worker-raw-token-marker"
    token_record = OpaqueTokenService().generate()
    token = token_record.raw
    outbox_id = uuid4()
    token_id = uuid4()
    protector = PasswordDeliveryCapabilityProtector(_settings())
    envelope = protector.protect(
        token=token,
        recipient_email="client@example.test",
        outbox_id=outbox_id,
        token_id=token_id,
        contour=PortalContour.CLIENT_PANEL,
        purpose="reset",
        template_key="client_password_reset",
    )
    claim = ClaimedEmailDelivery(
        outbox_id=outbox_id,
        token_id=token_id,
        contour=PortalContour.CLIENT_PANEL,
        purpose="reset",
        recipient_email="client@example.test",
        template_key="client_password_reset",
        protected_capability=envelope,
        claim_token=uuid4(),
        dispatch_attempts=1,
        token_hash=token_record.token_hash,
        token_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    class Repository:
        marked = []

        def __init__(self, _session) -> None:
            pass

        async def claim_batch(self, **_kwargs):
            return [claim]

        async def mark_sent(self, value):
            self.marked.append(("sent", value.outbox_id))

        async def mark_failed(self, value, **kwargs):
            status = "retry" if kwargs["retryable"] else "dead_letter"
            self.marked.append((status, value.outbox_id, kwargs["error_code"]))
            return status

    monkeypatch.setattr(
        "app.infrastructure.email.runner.SQLAlchemyEmailDeliveryRepository",
        Repository,
    )
    provider = _Provider()
    runner = PasswordDeliveryRunner(
        settings=_settings(),
        session_factory=_Factory(),  # type: ignore[arg-type]
        provider=provider,
        worker_id="test-worker",
    )
    result = await runner.run_once()
    assert (
        result.claimed,
        result.sent,
        result.retried,
        result.dead_lettered,
    ) == (1, 1, 0, 0)
    assert Repository.marked == [("sent", outbox_id)]
    assert len(provider.messages) == 1
    assert token in provider.messages[0].body_text
    assert token not in repr(provider.messages[0])
    assert "client@example.test" not in repr(provider.messages[0])
    assert token not in repr(claim)
    assert "client@example.test" not in repr(claim)
    assert "#reset_token=" in provider.messages[0].body_text

    Repository.marked.clear()
    failing = _Provider(EmailProviderError("PROVIDER_TIMEOUT", retryable=True))
    retry_runner = PasswordDeliveryRunner(
        settings=_settings(),
        session_factory=_Factory(),  # type: ignore[arg-type]
        provider=failing,
        worker_id="test-worker",
    )
    retry_result = await retry_runner.run_once()
    assert retry_result.retried == 1
    assert Repository.marked == [("retry", outbox_id, "PROVIDER_TIMEOUT")]
    assert token not in repr(Repository.marked)


@pytest.mark.asyncio
async def test_runner_starts_entire_claimed_batch_within_one_lease_window_and_rejects_expiry(
    monkeypatch,
) -> None:
    settings = _settings(email_delivery_batch_size=3)
    protector = PasswordDeliveryCapabilityProtector(settings)

    def build_claim(*, expired: bool = False) -> ClaimedEmailDelivery:
        token = OpaqueTokenService().generate()
        outbox_id = uuid4()
        token_id = uuid4()
        envelope = protector.protect(
            token=token.raw,
            recipient_email="batch@example.test",
            outbox_id=outbox_id,
            token_id=token_id,
            contour=PortalContour.CLIENT_PANEL,
            purpose="reset",
            template_key="client_password_reset",
        )
        return ClaimedEmailDelivery(
            outbox_id=outbox_id,
            token_id=token_id,
            contour=PortalContour.CLIENT_PANEL,
            purpose="reset",
            recipient_email="batch@example.test",
            template_key="client_password_reset",
            protected_capability=envelope,
            claim_token=uuid4(),
            dispatch_attempts=1,
            token_hash=token.token_hash,
            token_expires_at=datetime.now(UTC)
            + (-timedelta(seconds=1) if expired else timedelta(minutes=5)),
        )

    class Repository:
        claims = []
        marked = []

        def __init__(self, _session) -> None:
            pass

        async def claim_batch(self, **_kwargs):
            return self.claims

        async def mark_sent(self, claim):
            self.marked.append(("sent", claim.outbox_id))

        async def mark_failed(self, claim, **kwargs):
            status = "retry" if kwargs["retryable"] else "dead_letter"
            self.marked.append((status, claim.outbox_id, kwargs["error_code"]))
            return status

    class BatchBarrierProvider:
        def __init__(self, expected: int) -> None:
            self.expected = expected
            self.messages = []
            self.all_started = asyncio.Event()

        async def send(self, message) -> None:
            self.messages.append(message)
            if len(self.messages) == self.expected:
                self.all_started.set()
            await asyncio.wait_for(self.all_started.wait(), timeout=1)

    monkeypatch.setattr(
        "app.infrastructure.email.runner.SQLAlchemyEmailDeliveryRepository",
        Repository,
    )
    Repository.claims = [build_claim(), build_claim(), build_claim()]
    Repository.marked = []
    provider = BatchBarrierProvider(expected=3)
    result = await asyncio.wait_for(
        PasswordDeliveryRunner(
            settings=settings,
            session_factory=_Factory(),  # type: ignore[arg-type]
            provider=provider,
            worker_id="batch-worker",
        ).run_once(),
        timeout=2,
    )
    assert (result.claimed, result.sent) == (3, 3)
    assert len(provider.messages) == 3
    assert len(Repository.marked) == 3

    expired_claim = build_claim(expired=True)
    Repository.claims = [expired_claim]
    Repository.marked = []
    expired_provider = _Provider()
    expired_result = await PasswordDeliveryRunner(
        settings=settings,
        session_factory=_Factory(),  # type: ignore[arg-type]
        provider=expired_provider,
        worker_id="expiry-worker",
    ).run_once()
    assert (expired_result.claimed, expired_result.dead_lettered) == (1, 1)
    assert expired_provider.messages == []
    assert Repository.marked == [
        ("dead_letter", expired_claim.outbox_id, "TOKEN_UNAVAILABLE")
    ]
