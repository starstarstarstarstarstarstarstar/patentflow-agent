"""Passwords and tokens: the two kinds of secret, and why they are stored differently.

A PASSWORD is chosen by a person, so it is guessable. It is stored with argon2id, a hash
made to be slow and to need a lot of memory, so that someone who steals the table can try
only a few guesses a second for each account.

A TOKEN is 32 random bytes made by this server. Nobody can guess it, so slowness buys
nothing. It is stored as plain SHA-256, which is fast: a token is checked on every request.
"""

from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# A fixed word in front of each token says what it is when one turns up in a log or in a
# public repository (secret scanners look for such prefixes).
ACCESS_PREFIX = "pla_"
REFRESH_PREFIX = "plr_"


class Passwords:
    def __init__(self, *, memory_kib: int, time_cost: int, parallelism: int) -> None:
        self._hasher = PasswordHasher(
            memory_cost=memory_kib, time_cost=time_cost, parallelism=parallelism
        )
        # Checked when somebody signs in with an email that has no account. Without it,
        # "no such account" would answer in a millisecond and "wrong password" in tens of
        # milliseconds, and the difference would tell an attacker which emails exist.
        self._decoy = self._hasher.hash(secrets.token_urlsafe(16))

    def hash(self, password: str) -> str:
        # The result holds the salt and the cost settings, so `verify` needs nothing else.
        return self._hasher.hash(password)

    def verify(self, stored_hash: str | None, password: str) -> bool:
        """True when the password matches. `None` (no such account) costs the same time."""
        try:
            self._hasher.verify(stored_hash or self._decoy, password)
        except (VerificationError, InvalidHashError):
            return False
        return stored_hash is not None

    def needs_rehash(self, stored_hash: str) -> bool:
        """True when the hash was made with weaker settings than today's."""
        return self._hasher.check_needs_rehash(stored_hash)


def new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)  # 32 random bytes = 256 bits


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def email_key(email: str) -> str:
    """A short fixed-length stand-in for an email, for the rate-limit table."""
    return hashlib.sha256(email.encode("utf-8")).hexdigest()[:32]
