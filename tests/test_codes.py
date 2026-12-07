import pytest

from app.codes import ALPHABET, decode, encode, is_valid_alias, random_code


@pytest.mark.parametrize("n", [0, 1, 61, 62, 3843, 3844, 2**40, 62**7 - 1])
def test_roundtrip(n):
    assert decode(encode(n)) == n


def test_known_values():
    assert encode(0) == "0" and encode(61) == "z" and encode(62) == "10"


def test_decode_rejects_bad_chars():
    with pytest.raises(ValueError):
        decode("ab$")


def test_random_code_shape_and_uniqueness():
    codes = {random_code(7) for _ in range(5000)}
    assert len(codes) == 5000
    assert all(len(c) == 7 and set(c) <= set(ALPHABET) for c in codes)


@pytest.mark.parametrize("alias,ok", [
    ("my-launch", True), ("A_b-9", True), ("ab", False), ("x" * 33, False),
    ("has space", False), ("emoji😀", False), ("api", False), ("DOCS", False), ("health", False),
])
def test_alias_validation(alias, ok):
    assert is_valid_alias(alias) is ok
