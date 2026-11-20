from collections.abc import Mapping
from dataclasses import dataclass

from app.infrastructure.security.safe_metadata import UnsafeMetadataError, safe_metadata_copy


class UnsafeEmailTemplateContextError(UnsafeMetadataError):
    pass


@dataclass(frozen=True)
class EmailOutboxMessage:
    recipient_email: str
    subject: str
    body_text: str | None = None
    body_html: str | None = None
    template_key: str | None = None
    template_context: Mapping[str, object] | None = None

    def sanitized_template_context(self) -> dict[str, object]:
        try:
            return safe_metadata_copy(self.template_context, path="template_context")
        except UnsafeMetadataError as exc:
            raise UnsafeEmailTemplateContextError(str(exc)) from exc
