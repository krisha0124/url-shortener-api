"""Short-code generation.

Codes are random base62 strings drawn from a CSPRNG, so they are not guessable
or enumerable the way sequential IDs would be. With 7 characters there are
62**7 = 3.5e12 possible codes; collisions are rare but possible, so the caller
retries on a unique-constraint violation.
"""
import re
import secrets

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
BASE = len(ALPHABET)
_INDEX = {ch: i for i, ch in enumerate(ALPHABET)}

ALIAS_RE = re.compile(r"^[A-Za-z0-9_-]{3,32}$")
RESERVED = {"api", "docs", "redoc", "openapi.json", "health", "metrics", "static", "admin", "favicon.ico"}


def encode(n: int) -> str:
    if n < 0:
        raise ValueError("cannot encode negative numbers")
    if n == 0:
        return ALPHABET[0]
    out = []
    while n:
        n, r = divmod(n, BASE)
        out.append(ALPHABET[r])
    return "".join(reversed(out))


def decode(s: str) -> int:
    n = 0
    for ch in s:
        try:
            n = n * BASE + _INDEX[ch]
        except KeyError:
            raise ValueError(f"invalid base62 character: {ch!r}") from None
    return n


def random_code(length: int = 7) -> str:
    """Uniform random base62 string of exactly ``length`` characters."""
    n = secrets.randbelow(BASE ** length)
    return encode(n).rjust(length, ALPHABET[0])


def is_valid_alias(alias: str) -> bool:
    return bool(ALIAS_RE.fullmatch(alias)) and alias.lower() not in RESERVED
