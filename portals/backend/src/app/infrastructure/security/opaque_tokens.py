import hashlib
import hmac
import secrets
from dataclasses import dataclass, field


@dataclass(frozen=True)
class GeneratedOpaqueToken:
    raw: str = field(repr=False)
    token_hash: str = field(repr=False)


class OpaqueTokenService:
    def __init__(self, *, token_bytes: int = 48) -> None:
        self.token_bytes = token_bytes

    def generate(self) -> GeneratedOpaqueToken:
        raw = secrets.token_urlsafe(self.token_bytes)
        return GeneratedOpaqueToken(raw=raw, token_hash=self.hash(raw))

    def hash(self, token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def verify(self, token: str, token_hash: str) -> bool:
        return hmac.compare_digest(self.hash(token), token_hash)
