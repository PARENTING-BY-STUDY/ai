from secrets import compare_digest


def valid_token(value: str | None, expected: str) -> bool:
    return bool(expected and value and compare_digest(value.encode(), expected.encode()))
