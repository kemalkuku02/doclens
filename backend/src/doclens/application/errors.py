from typing import Any


class Problem(Exception):
    """Client-safe business or input failure. Never pass a raw parser/driver message."""

    def __init__(self, status: int, code: str, message: str, **details: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details

    def payload(self, request_id: str) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "request_id": request_id,
                "retryable": self.status == 503,
                "details": self.details,
            }
        }


def missing() -> Problem:
    return Problem(404, "NOT_FOUND", "Объект не найден")


def conflict(revision: int) -> Problem:
    return Problem(
        409,
        "VERSION_CONFLICT",
        "Данные уже изменены. Обновите страницу и сравните версии.",
        current_revision=revision,
    )


def unauthorized() -> Problem:
    return Problem(401, "SESSION_REQUIRED", "Войдите с новым одноразовым кодом")
