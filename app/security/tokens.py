"""Signed, expiring identity tokens.

The prototype has no passwords and collects no phone numbers: a visitor picks a
demo persona (a farmer, an FPO officer or a buyer) and the server issues a
signed token for it.  That is a deliberate scope decision — a hackathon
prototype that stores real credentials or sends real OTPs is a liability, and
nothing in the problem statement needs one.

What *is* real is the token mechanism, because a toy one would teach the wrong
pattern:

* HMAC-SHA256 over ``subject|role|expiry`` with a server-side secret;
* :func:`hmac.compare_digest` for verification, so signature checking does not
  leak information through timing;
* explicit expiry, checked server-side;
* no secret, and no personal data, inside the token payload.

Swapping this for a real identity provider means replacing :func:`issue` and
:func:`verify`; nothing else changes.
"""

from __future__ import annotations

import base64
import hmac
import time
from dataclasses import dataclass
from hashlib import sha256

__all__ = ["Identity", "TokenError", "issue", "verify", "DEFAULT_TTL_SECONDS"]

DEFAULT_TTL_SECONDS = 12 * 60 * 60
_SEPARATOR = "|"
_VALID_ROLES = frozenset({"farmer", "fpo", "buyer"})


class TokenError(Exception):
    """Raised when a token is malformed, altered or expired."""


@dataclass(frozen=True, slots=True)
class Identity:
    subject: str
    role: str
    expires_at: int

    @property
    def seconds_remaining(self) -> int:
        return max(0, self.expires_at - int(time.time()))


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(payload: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), sha256).digest()
    return _b64(digest)


def issue(
    *, subject: str, role: str, secret: str, ttl_seconds: int = DEFAULT_TTL_SECONDS,
    now: int | None = None,
) -> str:
    """Create a token for ``subject`` acting as ``role``.

    Raises:
        TokenError: on an unknown role, an empty subject, or a subject
            containing the field separator.
    """
    if role not in _VALID_ROLES:
        raise TokenError(f"Unknown role '{role}'.")
    if not subject or _SEPARATOR in subject:
        raise TokenError("Subject must be non-empty and must not contain '|'.")
    if ttl_seconds <= 0:
        raise TokenError("ttl_seconds must be positive.")

    expires_at = (now if now is not None else int(time.time())) + ttl_seconds
    payload = _SEPARATOR.join((subject, role, str(expires_at)))
    return f"{_b64(payload.encode('utf-8'))}.{_sign(payload, secret)}"


def verify(token: str, *, secret: str, now: int | None = None) -> Identity:
    """Validate a token and return the identity it carries.

    Raises:
        TokenError: if the token is malformed, the signature does not match, or
            it has expired.
    """
    try:
        encoded_payload, signature = token.split(".", 1)
        payload = _unb64(encoded_payload).decode("utf-8")
        subject, role, expiry_text = payload.split(_SEPARATOR)
        expires_at = int(expiry_text)
    except (ValueError, UnicodeDecodeError, base64.binascii.Error) as exc:  # type: ignore[attr-defined]
        raise TokenError("Malformed token.") from exc

    # Constant-time comparison: a short-circuiting '==' would let an attacker
    # recover a valid signature byte by byte from response timing.
    if not hmac.compare_digest(signature, _sign(payload, secret)):
        raise TokenError("Token signature did not match.")

    current = now if now is not None else int(time.time())
    if expires_at <= current:
        raise TokenError("Token has expired.")
    if role not in _VALID_ROLES:
        raise TokenError(f"Unknown role '{role}'.")

    return Identity(subject=subject, role=role, expires_at=expires_at)
