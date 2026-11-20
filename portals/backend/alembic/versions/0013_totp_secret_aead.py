"""Migrate every Admin and Client TOTP secret to versioned AES-GCM.

Revision ID: 0013_totp_secret_aead
Revises: 0012_admin_totp_challenge
Create Date: 2026-08-28
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from collections.abc import Sequence

import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from alembic import context, op

revision: str = "0013_totp_secret_aead"
down_revision: str | None = "0012_admin_totp_challenge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LEGACY_PREFIX = "tp1:"
_AEAD_PREFIX = "sp2:"
_LEGACY_NONCE_SIZE = 16
_LEGACY_MAC_SIZE = 32
_AEAD_NONCE_SIZE = 12
_AEAD_TAG_SIZE = 16
_KEY_ID_SIZE = 16
_HKDF_SALT = b"otc:totp-secret:aes-gcm:v2"
_HKDF_INFO = b"otc:totp-secret:key"
_AAD_PREFIX = b"otc:totp-secret:envelope:v2:"
_AEAD_SQL_PATTERN = r"^sp2:[0-9a-f]{16}:[A-Za-z0-9_-]{39,}$"
_ONLINE_ONLY_ERROR = (
    "0013_totp_secret_aead is an online data migration and cannot be rendered "
    "as offline SQL."
)
_SECRET_LOCATIONS = (
    ("admin_users", "totp_secret"),
    ("admin_totp_enrollments", "secret"),
    ("client_users", "totp_secret"),
    ("client_totp_enrollments", "secret"),
)
_CONSTRAINTS = (
    (
        "admin_users",
        "admin_users_totp_secret_aead",
        f"totp_secret IS NULL OR totp_secret ~ '{_AEAD_SQL_PATTERN}'",
    ),
    (
        "admin_totp_enrollments",
        "admin_totp_enrollments_secret_aead",
        f"secret ~ '{_AEAD_SQL_PATTERN}'",
    ),
    (
        "client_users",
        "client_users_totp_secret_aead",
        f"totp_secret IS NULL OR totp_secret ~ '{_AEAD_SQL_PATTERN}'",
    ),
    (
        "client_totp_enrollments",
        "client_totp_enrollments_secret_aead",
        f"secret ~ '{_AEAD_SQL_PATTERN}'",
    ),
)


def upgrade() -> None:
    _require_online_migration()
    connection = op.get_bind()
    wrap_key = _active_wrap_key()
    aead_key = _derive_aead_key(wrap_key)
    key_id = hashlib.sha256(aead_key).hexdigest()[:_KEY_ID_SIZE]

    connection.execute(
        sa.text(
            "LOCK TABLE admin_users, admin_totp_enrollments, client_users, "
            "client_totp_enrollments IN ACCESS EXCLUSIVE MODE"
        )
    )

    for table_name, column_name in _SECRET_LOCATIONS:
        rows = connection.execute(
            sa.text(
                f"SELECT id, {column_name} AS protected_secret "
                f"FROM {table_name} WHERE {column_name} IS NOT NULL FOR UPDATE"
            )
        ).mappings()
        for row in rows:
            try:
                plaintext = _reveal_pre_migration_value(
                    row["protected_secret"],
                    wrap_key=wrap_key,
                    aead_key=aead_key,
                    key_id=key_id,
                )
                protected = _protect_aead(
                    plaintext,
                    aead_key=aead_key,
                    key_id=key_id,
                )
            except (UnicodeError, ValueError) as exc:
                raise RuntimeError(
                    f"Cannot migrate TOTP secret in {table_name} row {row['id']}."
                ) from exc
            connection.execute(
                sa.text(
                    f"UPDATE {table_name} SET {column_name} = :protected "
                    "WHERE id = :row_id"
                ),
                {"protected": protected, "row_id": row["id"]},
            )

    for table_name, column_name in _SECRET_LOCATIONS:
        invalid_count = connection.execute(
            sa.text(
                f"SELECT count(*) FROM {table_name} "
                f"WHERE {column_name} IS NOT NULL "
                f"AND {column_name} !~ '{_AEAD_SQL_PATTERN}'"
            )
        ).scalar_one()
        if invalid_count:
            raise RuntimeError(
                f"TOTP AEAD postcondition failed for {table_name}."
            )

    for table_name, constraint_name, condition in _CONSTRAINTS:
        op.create_check_constraint(
            op.f(f"ck_{table_name}_{constraint_name}"),
            table_name,
            condition,
        )


def downgrade() -> None:
    _require_online_migration()
    connection = op.get_bind()
    for table_name, column_name in _SECRET_LOCATIONS:
        has_secret = connection.execute(
            sa.text(
                f"SELECT EXISTS (SELECT 1 FROM {table_name} "
                f"WHERE {column_name} IS NOT NULL)"
            )
        ).scalar_one()
        if has_secret:
            raise RuntimeError(
                "Cannot downgrade 0013_totp_secret_aead while TOTP secrets exist."
            )
    for table_name, constraint_name, _ in reversed(_CONSTRAINTS):
        op.drop_constraint(
            op.f(f"ck_{table_name}_{constraint_name}"),
            table_name,
            type_="check",
        )


def _require_online_migration() -> None:
    if context.is_offline_mode():
        raise RuntimeError(_ONLINE_ONLY_ERROR)


def _active_wrap_key() -> str:
    settings = context.config.attributes.get("otc_settings")
    wrap_key = getattr(settings, "totp_secret_wrap_key", None)
    if not isinstance(wrap_key, str) or len(wrap_key) < 32:
        raise RuntimeError("TOTP encryption settings are unavailable for migration.")
    return wrap_key


def _reveal_pre_migration_value(
    value: object,
    *,
    wrap_key: str,
    aead_key: bytes,
    key_id: str,
) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("TOTP secret value is invalid.")
    if value.startswith(_AEAD_PREFIX):
        return _reveal_aead(value, aead_key=aead_key, key_id=key_id)
    if value.startswith(_LEGACY_PREFIX):
        return _reveal_legacy(value, wrap_key=wrap_key)
    return value


def _reveal_legacy(value: str, *, wrap_key: str) -> str:
    legacy_key = hashlib.sha256(wrap_key.encode("utf-8")).digest()
    payload = _decode_payload(value.removeprefix(_LEGACY_PREFIX))
    minimum_size = _LEGACY_NONCE_SIZE + _LEGACY_MAC_SIZE + 1
    if len(payload) < minimum_size:
        raise ValueError("Legacy protected secret is too short.")
    nonce = payload[:_LEGACY_NONCE_SIZE]
    mac = payload[_LEGACY_NONCE_SIZE : _LEGACY_NONCE_SIZE + _LEGACY_MAC_SIZE]
    ciphertext = payload[_LEGACY_NONCE_SIZE + _LEGACY_MAC_SIZE :]
    expected_mac = hmac.new(
        legacy_key,
        b"totp-v1" + nonce + ciphertext,
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("Legacy protected secret authentication failed.")
    plaintext = _legacy_xor(ciphertext, nonce=nonce, key=legacy_key)
    return plaintext.decode("utf-8")


def _reveal_aead(value: str, *, aead_key: bytes, key_id: str) -> str:
    envelope_key_id, separator, encoded = value.removeprefix(_AEAD_PREFIX).partition(":")
    if not separator or envelope_key_id != key_id:
        raise ValueError("AEAD protected secret key is unavailable.")
    payload = _decode_payload(encoded)
    if len(payload) < _AEAD_NONCE_SIZE + _AEAD_TAG_SIZE + 1:
        raise ValueError("AEAD protected secret is too short.")
    try:
        plaintext = AESGCM(aead_key).decrypt(
            payload[:_AEAD_NONCE_SIZE],
            payload[_AEAD_NONCE_SIZE:],
            _AAD_PREFIX + key_id.encode("ascii"),
        )
    except InvalidTag as exc:
        raise ValueError("AEAD protected secret authentication failed.") from exc
    return plaintext.decode("utf-8")


def _protect_aead(value: str, *, aead_key: bytes, key_id: str) -> str:
    nonce = secrets.token_bytes(_AEAD_NONCE_SIZE)
    ciphertext = AESGCM(aead_key).encrypt(
        nonce,
        value.encode("utf-8"),
        _AAD_PREFIX + key_id.encode("ascii"),
    )
    encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii").rstrip("=")
    return f"{_AEAD_PREFIX}{key_id}:{encoded}"


def _derive_aead_key(value: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=_HKDF_INFO,
    ).derive(value.encode("utf-8"))


def _decode_payload(value: str) -> bytes:
    padded = value + ("=" * (-len(value) % 4))
    try:
        return base64.b64decode(
            padded.encode("ascii"),
            altchars=b"-_",
            validate=True,
        )
    except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
        raise ValueError("Protected secret payload is malformed.") from exc


def _legacy_xor(value: bytes, *, nonce: bytes, key: bytes) -> bytes:
    output = bytearray()
    counter = 0
    while len(output) < len(value):
        output.extend(
            hmac.new(
                key,
                b"totp-stream" + nonce + counter.to_bytes(4, "big"),
                hashlib.sha256,
            ).digest()
        )
        counter += 1
    return bytes(source ^ mask for source, mask in zip(value, output, strict=False))
