"""Login sessions: in-memory, per-engine-instance. A restart means
re-login, same as Sonarr/Radarr/Jellyfin's own cookie behavior — no
persistence is needed or wanted here.

Deliberately a class, not module-level state: `create_app()` is called
more than once per test run, and a shared global dict would let one
app's session validate against another's, which is exactly the kind of
cross-test leakage this project's fixture policy (docs/design/
testing-ci.md) exists to avoid.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

SESSION_EXPIRY = timedelta(days=30)


class SessionStore:
    def __init__(self, expiry: timedelta = SESSION_EXPIRY) -> None:
        self._expiry = expiry
        self._expires_at: dict[str, datetime] = {}

    def create(self) -> str:
        session_id = secrets.token_urlsafe(32)
        self._expires_at[session_id] = datetime.now(UTC) + self._expiry
        return session_id

    def validate(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        expires_at = self._expires_at.get(session_id)
        if expires_at is None:
            return False
        if datetime.now(UTC) > expires_at:
            del self._expires_at[session_id]
            return False
        return True

    def drop(self, session_id: str | None) -> None:
        if session_id:
            self._expires_at.pop(session_id, None)


LOCKOUT_WINDOW = timedelta(seconds=60)
LOCKOUT_MAX_FAILURES = 5


class LoginLockout:
    """Per-client-IP failed-login tracking — cheap brute-force
    resistance for a password now reachable off the local machine.
    Also per-engine-instance, for the same test-isolation reason as
    `SessionStore` above.
    """

    def __init__(self) -> None:
        self._failures: dict[str, list[datetime]] = {}

    def is_locked(self, key: str) -> bool:
        return len(self._recent_failures(key)) >= LOCKOUT_MAX_FAILURES

    def record_failure(self, key: str) -> None:
        self._failures[key] = [*self._recent_failures(key), datetime.now(UTC)]

    def record_success(self, key: str) -> None:
        self._failures.pop(key, None)

    def _recent_failures(self, key: str) -> list[datetime]:
        cutoff = datetime.now(UTC) - LOCKOUT_WINDOW
        return [t for t in self._failures.get(key, []) if t > cutoff]
