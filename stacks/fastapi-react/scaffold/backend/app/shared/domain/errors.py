# @trace scaffold
class DomainError(Exception):
    """A rule of the domain was broken. `code` is stable and safe to show to API clients."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
