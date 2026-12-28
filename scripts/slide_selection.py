"""Parse original page numbers shared by the build and native audit commands."""
from typing import Sequence


def parse_slide_selection(value: str | Sequence[int]) -> list[int]:
    """Parse ``1,2`` / ``1-3`` / ``3, 1-2`` into sorted unique positive slide numbers."""
    numbers: set[int] = set()
    if not isinstance(value, str):
        for raw in value:
            try:
                number = int(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid slide number: {raw!r}") from exc
            if number < 1:
                raise ValueError("Slide numbers must be positive integers")
            numbers.add(number)
        if not numbers:
            raise ValueError("Slide selection must not be empty")
        return sorted(numbers)

    text = value.strip()
    if not text:
        raise ValueError("Slide selection must not be empty")
    for token in text.split(","):
        token = token.strip()
        if not token:
            raise ValueError(f"Invalid slide selection: {value!r}")
        if "-" in token:
            if token.count("-") != 1:
                raise ValueError(f"Invalid slide range: {token!r}")
            start_text, end_text = (part.strip() for part in token.split("-", 1))
            if not start_text.isdigit() or not end_text.isdigit():
                raise ValueError(f"Invalid slide range: {token!r}")
            start, end = int(start_text), int(end_text)
            if start < 1 or end < 1:
                raise ValueError("Slide numbers must be positive integers")
            if start > end:
                raise ValueError(f"Invalid slide range: {token!r}")
            numbers.update(range(start, end + 1))
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid slide selection: {value!r}")
            number = int(token)
            if number < 1:
                raise ValueError("Slide numbers must be positive integers")
            numbers.add(number)
    if not numbers:
        raise ValueError("Slide selection must not be empty")
    return sorted(numbers)
