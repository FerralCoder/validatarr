"""The admin password: hashing and verification only (no routes here —
see docs: login/session enforcement is a later stacked PR, this one
just needs the setup page's password box to store something real).

Modeled on Jellyfin's own scheme (confirmed via its
`CryptographyProvider.cs`), which is the better-documented of the three
services this project integrates with: PBKDF2-HMAC-SHA512, a per-user
random salt, and the algorithm/iteration count serialized alongside the
hash so a weaker/older hash can be transparently upgraded later without
invalidating it outright. Stdlib only (hashlib/hmac/secrets/base64) —
no new dependency, same precedent as `config.py`'s token generation.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_ALGORITHM = "pbkdf2_sha512"
_DEFAULT_ITERATIONS = 210_000  # NIST/OWASP-aligned for PBKDF2-SHA512, as of this writing.
_SALT_BYTES = 16


def hash_password(password: str, iterations: int = _DEFAULT_ITERATIONS) -> str:
    """A self-describing hash: `pbkdf2_sha512$<iterations>$<salt>$<hash>`,
    both salt and hash base64-encoded. The iteration count travels with
    the hash so `needs_rehash` can later compare it against whatever the
    current default is, without needing to know what it was when this
    particular hash was created.
    """
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, iterations)
    return "$".join(
        [
            _ALGORITHM,
            str(iterations),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        ]
    )


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time comparison against a hash `hash_password` produced.

    Returns False (never raises) for a malformed/foreign-format hash —
    an unreadable stored value should fail closed, not 500.
    """
    try:
        algorithm, iterations_str, salt_b64, hash_b64 = encoded.split("$")
        if algorithm != _ALGORITHM:
            return False
        iterations = int(iterations_str)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
    except (ValueError, TypeError):
        return False

    actual = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def needs_rehash(encoded: str, iterations: int = _DEFAULT_ITERATIONS) -> bool:
    """True if `encoded` was hashed at a weaker iteration count than the
    current default — the login flow rehashes in that case, the same
    way Jellyfin migrates an existing password's hash on successful
    login.
    """
    try:
        algorithm, iterations_str, _salt_b64, _hash_b64 = encoded.split("$")
        if algorithm != _ALGORITHM:
            return True
        return int(iterations_str) < iterations
    except ValueError:
        return True
