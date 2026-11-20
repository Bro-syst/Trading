import base64
import hashlib
import hmac
import secrets


class ScryptPasswordHasher:
    def __init__(
        self,
        *,
        n: int = 2**14,
        r: int = 8,
        p: int = 1,
        salt_bytes: int = 16,
        dklen: int = 64,
    ) -> None:
        self.n = n
        self.r = r
        self.p = p
        self.salt_bytes = salt_bytes
        self.dklen = dklen

    def hash(self, plain_password: str) -> str:
        salt = secrets.token_bytes(self.salt_bytes)
        digest = hashlib.scrypt(
            plain_password.encode("utf-8"),
            salt=salt,
            n=self.n,
            r=self.r,
            p=self.p,
            dklen=self.dklen,
        )
        salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
        digest_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
        return f"scrypt${self.n}${self.r}${self.p}${salt_b64}${digest_b64}"

    def verify(self, plain_password: str, hashed_password: str) -> bool:
        try:
            algorithm, n, r, p, salt_b64, digest_b64 = hashed_password.split("$", maxsplit=5)
        except ValueError:
            return False

        if algorithm != "scrypt":
            return False

        try:
            salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
            expected = base64.urlsafe_b64decode(digest_b64.encode("ascii"))
            actual = hashlib.scrypt(
                plain_password.encode("utf-8"),
                salt=salt,
                n=int(n),
                r=int(r),
                p=int(p),
                dklen=len(expected),
            )
        except (ValueError, TypeError):
            return False
        return hmac.compare_digest(actual, expected)
