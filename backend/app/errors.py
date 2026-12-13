"""Every error leaves this API as {"error": <short code>, "message": <text>}."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)

_CODES = {
    400: "badRequest",
    404: "notFound",
    405: "methodNotAllowed",
    413: "tooLarge",
    422: "invalidRequest",
    429: "rateLimited",
    500: "serverError",
    503: "unavailable",
}


class DatabaseError(Exception):
    """The database refused a request or could not be reached.

    [code] is the Postgres or PostgREST error code when there is one, such as
    "23505" for a unique violation.
    """

    def __init__(self, message: str, code: str | None = None) -> None:
        self.code = code
        super().__init__(message)


def error_response(
    status: int,
    message: str,
    *,
    error: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """[error] is for a reason the app tells apart, such as a full pool."""
    return JSONResponse(
        status_code=status,
        content={"error": error or _CODES.get(status, "error"), "message": message},
        headers=headers,
    )


async def _http_error(_request: Request, exc: HTTPException) -> JSONResponse:
    return error_response(exc.status_code, str(exc.detail), headers=exc.headers)


async def _invalid_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Only where and what. The value sent can be long or private.
    problems = [
        f"{'.'.join(str(part) for part in e['loc'][1:]) or e['loc'][0]}: {e['msg']}"
        for e in exc.errors()
    ]
    return error_response(422, "; ".join(problems))


async def _database_error(_request: Request, exc: DatabaseError) -> JSONResponse:
    logger.error("database error %s: %s", exc.code, exc)
    return error_response(503, "Database unavailable")


async def _unexpected(_request: Request, _exc: Exception) -> JSONResponse:
    # The server logs the traceback itself.
    return error_response(500, "Something went wrong on the server")


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(DatabaseError, _database_error)
    app.add_exception_handler(Exception, _unexpected)
