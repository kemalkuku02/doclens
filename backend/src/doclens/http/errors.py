from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from doclens.application.errors import Problem


def register_errors(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def problem(request: Request, exc: Problem) -> JSONResponse:
        request.state.error_code = exc.code
        return JSONResponse(
            exc.payload(request.state.request_id), status_code=exc.status
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return await problem(
            request,
            Problem(
                422, "INVALID_INPUT", "Проверьте обязательные поля и формат значений"
            ),
        )

    @app.exception_handler(SQLAlchemyError)
    async def unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        return await problem(
            request,
            Problem(
                503, "DATABASE_UNAVAILABLE", "Не удалось завершить запрос к базе данных"
            ),
        )
