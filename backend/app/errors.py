"""Standard API error exception and error code helpers."""


class AppError(Exception):
    """Application exception rendered with the uniform {"error": {"code", "message"}} shape."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
