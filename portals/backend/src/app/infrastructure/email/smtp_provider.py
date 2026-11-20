from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from app.infrastructure.config.settings import Settings
from app.infrastructure.email.contracts import (
    EmailProviderError,
    OutgoingEmail,
)


class SMTPEmailProvider:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        if settings.email_delivery_provider != "smtp":
            raise EmailProviderError("PROVIDER_DISABLED", retryable=False)

    async def send(self, message: OutgoingEmail) -> None:
        try:
            await asyncio.wait_for(
                asyncio.to_thread(self._send_sync, message),
                timeout=self.settings.email_provider_timeout_seconds,
            )
        except TimeoutError:
            raise EmailProviderError("PROVIDER_TIMEOUT", retryable=True) from None
        except smtplib.SMTPAuthenticationError:
            raise EmailProviderError("PROVIDER_AUTH_FAILED", retryable=False) from None
        except smtplib.SMTPRecipientsRefused:
            raise EmailProviderError("RECIPIENT_REJECTED", retryable=False) from None
        except (smtplib.SMTPException, OSError):
            raise EmailProviderError("PROVIDER_UNAVAILABLE", retryable=True) from None

    def _send_sync(self, outgoing: OutgoingEmail) -> None:
        message = EmailMessage()
        message["From"] = self.settings.smtp_from_address
        message["To"] = outgoing.recipient_email
        message["Subject"] = outgoing.subject
        message["Message-ID"] = f"<{outgoing.message_id}@otc>"
        message["X-Idempotency-Key"] = outgoing.idempotency_key
        message.set_content(outgoing.body_text)

        context = ssl.create_default_context()
        if self.settings.smtp_security == "tls":
            with smtplib.SMTP_SSL(
                self.settings.smtp_host,
                self.settings.smtp_port,
                timeout=self.settings.email_provider_timeout_seconds,
                context=context,
            ) as client:
                self._authenticate_and_send(client, message)
            return
        with smtplib.SMTP(
            self.settings.smtp_host,
            self.settings.smtp_port,
            timeout=self.settings.email_provider_timeout_seconds,
        ) as client:
            if self.settings.smtp_security == "starttls":
                client.starttls(context=context)
            self._authenticate_and_send(client, message)

    def _authenticate_and_send(
        self,
        client: smtplib.SMTP,
        message: EmailMessage,
    ) -> None:
        if self.settings.smtp_username:
            client.login(self.settings.smtp_username, self.settings.smtp_password)
        client.send_message(message)
