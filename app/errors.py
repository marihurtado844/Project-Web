"""One error format for the whole API: {"error": {"code": "...", "message": "..."}}.

Raise an AppError subclass for expected errors. The handlers below also turn FastAPI's own
errors (HTTPException, 404 for unknown routes, 422 validation) and unexpected crashes into
the same shape, so the front end only has to read error.code and error.message.
"""

import logging
import math
from http import HTTPStatus
from typing import Any, ClassVar

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.rate_limit import wait_text

logger = logging.getLogger(__name__)


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class AppError(Exception):
    """Base class for errors the API returns on purpose. Subclasses set the three class vars."""

    status_code: ClassVar[int] = status.HTTP_400_BAD_REQUEST
    code: ClassVar[str] = "bad_request"
    message: ClassVar[str] = "Bad request."

    def __init__(self, message: str | None = None, headers: dict[str, str] | None = None) -> None:
        if message is not None:
            self.message = message  # type: ignore[misc]
        self.headers = headers
        super().__init__(self.message)


class EmailTakenError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "email_taken"
    message = "An account with this email already exists."


class WrongCredentialsError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "wrong_credentials"
    message = "Wrong email or password."


class NotLoggedInError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "not_logged_in"
    message = "Not logged in."


class TooManySearchesError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "too_many_searches"
    message = "Too many searches. Please try again later."

    def __init__(self, retry_after: float) -> None:
        seconds = max(1, math.ceil(retry_after))
        super().__init__(
            f"You have reached the limit of searches for this hour. "
            f"Please try again in {wait_text(retry_after)}.",
            headers={"Retry-After": str(seconds)},
        )


class TooManyRecommendationsError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "too_many_recommendations"
    message = "Too many recommendations. Please try again later."

    def __init__(self, retry_after: float) -> None:
        super().__init__(
            f"You have asked the trip assistant too often this hour. "
            f"Please try again in {wait_text(retry_after)}.",
            headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
        )


class AssistantBusyError(AppError):
    """Groq's own free limit is reached."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "assistant_busy"
    message = "The trip assistant has reached its free limit. Please try again in a minute."

    def __init__(self, retry_after: float | None = None) -> None:
        seconds = max(1, math.ceil(retry_after)) if retry_after else 60
        super().__init__(headers={"Retry-After": str(seconds)})


class AssistantUnavailableError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "assistant_unavailable"
    message = "The trip assistant is not available right now. Please try again later."


class NoOptionsError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "no_options"
    message = "This search has no options for the trip assistant to explain."


class SearchNotFoundError(AppError):
    # Also for another user's search, so nobody can tell which ids exist.
    status_code = status.HTTP_404_NOT_FOUND
    code = "search_not_found"
    message = "Search not found."


def error_response(
    status_code: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message))
    return JSONResponse(status_code=status_code, content=body.model_dump(), headers=headers)


def error_responses(*errors: type[AppError]) -> dict[int | str, dict[str, Any]]:
    """OpenAPI `responses=` for a route: documents each error with the shared schema."""
    responses: dict[int | str, dict[str, Any]] = {}
    for error in errors:
        entry = responses.setdefault(error.status_code, {"model": ErrorResponse, "description": ""})
        entry["description"] = " · ".join(filter(None, [entry["description"], f"`{error.code}`: {error.message}"]))
    return responses


VALIDATION_RESPONSE: dict[int | str, dict[str, Any]] = {
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": ErrorResponse,
        "description": "`validation_error`: the request body is invalid; the message says which field and why.",
    }
}


def _status_code_name(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase.lower().replace(" ", "_").replace("-", "_")
    except ValueError:
        return "error"


def _sentence(text: str) -> str:
    return text if text.endswith(".") else text + "."


def _validation_message(exc: RequestValidationError) -> str:
    problems = []
    for error in exc.errors():
        if error["type"] == "json_invalid":
            return "The request body is not valid JSON."
        # Never use error["input"]: it may be a password.
        field = ".".join(str(part) for part in error["loc"] if part != "body")
        if error["type"] == "missing":
            problems.append(f"{field} is required." if field else "The request body is required.")
        else:
            problems.append(_sentence(f"{field}: {error['msg']}" if field else error["msg"]))
    return " ".join(problems) or "Invalid request."


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.headers)


async def http_exception_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    message = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
    return error_response(
        exc.status_code, _status_code_name(exc.status_code), _sentence(message), exc.headers
    )


async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return error_response(
        status.HTTP_422_UNPROCESSABLE_CONTENT, "validation_error", _validation_message(exc)
    )


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return error_response(
        status.HTTP_500_INTERNAL_SERVER_ERROR, "internal_error", "Something went wrong. Please try again."
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
