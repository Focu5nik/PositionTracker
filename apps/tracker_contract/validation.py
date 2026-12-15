def require_unique[T](values: list[T]) -> list[T]:
    if len(set(values)) != len(values):
        raise ValueError("Items must be unique")
    return values
