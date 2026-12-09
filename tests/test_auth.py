"""Tests for validatarr.engine.auth — password hashing only (no routes
yet; login/session enforcement is a later stacked PR).
"""

from __future__ import annotations

from validatarr.engine.auth import hash_password, needs_rehash, verify_password


def test_verify_password_accepts_the_correct_password() -> None:
    encoded = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", encoded) is True


def test_verify_password_rejects_the_wrong_password() -> None:
    encoded = hash_password("correct horse battery staple")
    assert verify_password("wrong password", encoded) is False


def test_hash_password_is_salted_so_two_hashes_of_the_same_password_differ() -> None:
    assert hash_password("same password") != hash_password("same password")


def test_verify_password_fails_closed_on_a_malformed_hash() -> None:
    assert verify_password("anything", "not-a-real-hash") is False
    assert verify_password("anything", "") is False
    assert verify_password("anything", "pbkdf2_sha512$not-an-int$salt$hash") is False


def test_verify_password_rejects_a_foreign_hash_format() -> None:
    # e.g. a hash from a different algorithm/format entirely.
    assert verify_password("anything", "bcrypt$12$somesalt$somehash") is False


def test_needs_rehash_false_for_a_hash_at_the_current_default() -> None:
    encoded = hash_password("a password")
    assert needs_rehash(encoded) is False


def test_needs_rehash_true_for_a_weaker_iteration_count() -> None:
    encoded = hash_password("a password", iterations=1000)
    assert needs_rehash(encoded) is True


def test_needs_rehash_true_for_a_malformed_or_foreign_hash() -> None:
    assert needs_rehash("garbage") is True
    assert needs_rehash("bcrypt$12$somesalt$somehash") is True
