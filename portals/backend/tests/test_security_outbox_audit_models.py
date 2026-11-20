import inspect
from uuid import uuid4

import pytest

import app.infrastructure.db.models  # noqa: F401
from app.infrastructure.audit.security_events import SecurityAuditEvent, SecurityAuditEventWriter
from app.infrastructure.db.base import Base
from app.infrastructure.email.outbox import EmailOutboxMessage, UnsafeEmailTemplateContextError
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.safe_metadata import UnsafeMetadataError, assert_safe_metadata_keys
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository


def test_security_foundation_tables_are_registered_in_metadata() -> None:
    assert "auth_sessions" in Base.metadata.tables
    assert "email_outbox_messages" in Base.metadata.tables
    assert "security_audit_events" in Base.metadata.tables


def test_email_template_context_rejects_raw_token_fields() -> None:
    message = EmailOutboxMessage(
        recipient_email="user@example.test",
        subject="Setup",
        body_text="Use https://example.test/setup#token-value as delivery artifact.",
        template_context={"user": {"token": "raw-token"}},
    )

    with pytest.raises(UnsafeEmailTemplateContextError):
        message.sanitized_template_context()


@pytest.mark.parametrize(
    "unsafe_key",
    [
        "setup_token",
        "password_reset_token",
        "verification_code",
        "invite-token",
        "totp_secret",
        "setupToken",
        "passwordResetToken",
        "verificationCode",
        "totpSecret",
        "rawToken",
        "PascalCaseSecret",
    ],
)
def test_metadata_sanitizer_rejects_realistic_secret_key_patterns(unsafe_key) -> None:
    with pytest.raises(UnsafeMetadataError):
        assert_safe_metadata_keys({"nested": [{unsafe_key: "secret-value"}]})


def test_email_body_and_context_stay_free_of_raw_delivery_tokens() -> None:
    message = EmailOutboxMessage(
        recipient_email="user@example.test",
        subject="Setup",
        body_text="Open the application to continue.",
        template_context={"display_name": "User"},
    )

    assert "token" not in (message.body_text or "").lower()
    assert message.sanitized_template_context() == {"display_name": "User"}


def test_email_template_context_rejects_camel_case_token_fields() -> None:
    message = EmailOutboxMessage(
        recipient_email="user@example.test",
        subject="Setup",
        template_context={"passwordResetToken": "raw-token"},
    )

    with pytest.raises(UnsafeEmailTemplateContextError):
        message.sanitized_template_context()


def test_admin_delivery_links_stay_out_of_structured_email_context() -> None:
    reset_source = inspect.getsource(SQLAlchemyAdminRepository.create_admin_password_reset_token)

    assert "body_text=f" not in reset_source
    assert 'template_context={"purpose": "admin_password_reset"}' in reset_source


def test_outbox_body_text_does_not_interpolate_raw_delivery_artifacts() -> None:
    repository_sources = (inspect.getsource(SQLAlchemyAdminRepository),)

    for source in repository_sources:
        assert "body_text=f" not in source


@pytest.mark.asyncio
async def test_audit_writer_rejects_unsafe_metadata_before_persisting() -> None:
    class FakeSession:
        def __init__(self) -> None:
            self.added = []

        def add(self, model) -> None:
            self.added.append(model)

        async def flush(self) -> None:
            pass

    session = FakeSession()
    writer = SecurityAuditEventWriter(session)

    with pytest.raises(UnsafeMetadataError):
        await writer.write(
            SecurityAuditEvent(
                event_type="auth.password_setup_link_created",
                contour=PortalContour.ADMIN_PANEL,
                subject_id=uuid4(),
                metadata={"password_setup_token": "raw-token"},
            )
        )

    assert session.added == []
