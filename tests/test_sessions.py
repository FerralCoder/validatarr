"""Tests for validatarr.engine.sessions."""

from __future__ import annotations

from datetime import timedelta

from validatarr.engine.sessions import LoginLockout, SessionStore


def test_a_freshly_created_session_validates() -> None:
    store = SessionStore()
    session_id = store.create()
    assert store.validate(session_id) is True


def test_an_unknown_session_does_not_validate() -> None:
    store = SessionStore()
    assert store.validate("not-a-real-session") is False
    assert store.validate(None) is False
    assert store.validate("") is False


def test_an_expired_session_does_not_validate() -> None:
    store = SessionStore(expiry=timedelta(seconds=-1))
    session_id = store.create()
    assert store.validate(session_id) is False


def test_dropping_a_session_invalidates_it() -> None:
    store = SessionStore()
    session_id = store.create()
    store.drop(session_id)
    assert store.validate(session_id) is False


def test_dropping_an_unknown_session_is_a_no_op() -> None:
    store = SessionStore()
    store.drop("not-a-real-session")
    store.drop(None)


def test_two_different_stores_do_not_share_sessions() -> None:
    store_a = SessionStore()
    store_b = SessionStore()
    session_id = store_a.create()
    assert store_b.validate(session_id) is False


def test_lockout_allows_attempts_under_the_threshold() -> None:
    lockout = LoginLockout()
    for _ in range(4):
        lockout.record_failure("1.2.3.4")
    assert lockout.is_locked("1.2.3.4") is False


def test_lockout_blocks_at_the_threshold() -> None:
    lockout = LoginLockout()
    for _ in range(5):
        lockout.record_failure("1.2.3.4")
    assert lockout.is_locked("1.2.3.4") is True


def test_lockout_is_per_key() -> None:
    lockout = LoginLockout()
    for _ in range(5):
        lockout.record_failure("1.2.3.4")
    assert lockout.is_locked("5.6.7.8") is False


def test_a_success_clears_the_failure_count() -> None:
    lockout = LoginLockout()
    for _ in range(5):
        lockout.record_failure("1.2.3.4")
    lockout.record_success("1.2.3.4")
    assert lockout.is_locked("1.2.3.4") is False
