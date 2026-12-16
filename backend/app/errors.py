from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def error_response(request: Request, exc: ApiError) -> JSONResponse:
    headers = {"X-Request-Id": request.state.request_id}
    if exc.status == 429:
        headers["Retry-After"] = "60"
    return JSONResponse(
        {"error": {"code": exc.code, "message": exc.message,
                   "retryable": exc.status in (429, 503) or exc.code == "IN_PROGRESS",
                   "details": {}},
         "request_id": request.state.request_id},
        status_code=exc.status,
        headers=headers,
    )


def install_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, error_response)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, _exc: RequestValidationError):
        return error_response(request, ApiError(400, "INVALID_INPUT", "请求格式不正确"))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if exc.status_code == 404:
            return error_response(request, ApiError(404, "NOT_FOUND", "资源不存在"))
        return error_response(request, ApiError(exc.status_code, "HTTP_ERROR", "请求无法处理"))
