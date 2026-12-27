from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.routers.auth import router as auth_router
from app.api.routers.conversations import router as conversations_router
from app.api.routers.extraction import router as extraction_router
from app.api.routers.memory import router as memory_router
from app.api.routers.memory_capture import router as memory_capture_router
from app.core.auth_settings import get_auth_settings

# Fail fast: refuse to start without a valid AUTH_SECRET_KEY.
get_auth_settings()

app = FastAPI(title="Axiom Cortex")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """
    Same 422 status as FastAPI's default, but without echoing the rejected
    input (it can contain a password) or internal error context.
    """
    errors = [
        {key: value for key, value in error.items() if key not in ("input", "ctx", "url")}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


app.include_router(auth_router)
app.include_router(memory_router)
app.include_router(memory_capture_router)
app.include_router(conversations_router)
app.include_router(extraction_router)


@app.get("/health")
def health_check() -> dict:
    return {
        "status": "healthy",
        "service": "Axiom Cortex",
    }