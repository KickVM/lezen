"""FastAPI application entry point for Lezen."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.auth.router import router as auth_router
from app.auth.sso import router as sso_router
from app.core.config import get_settings
from app.mail.router import router as mail_router
from app.reading.router import router as reading_router
from app.widget.router import router as widget_router

settings = get_settings()

app = FastAPI(
    title="Lezen API",
    version="0.1.0",
    docs_url="/api/docs" if settings.environment != "production" else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if settings.environment != "production" else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Origin", "Accept"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    # Personal answers (lists, export, settings) never end up in a shared or browser cache;
    # routes that may be cached, like the image proxy, set their own Cache-Control.
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "private, no-store")
    return response


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    message = exc.detail if isinstance(exc.detail, str) else "Verzoek mislukt."
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "error": {"message": message}},
        headers=exc.headers,
    )


@app.get("/api/health", tags=["health"])
def health():
    return {"status": "ok"}


app.include_router(auth_router, prefix="/api")
app.include_router(sso_router, prefix="/api")
app.include_router(mail_router, prefix="/api")
app.include_router(reading_router, prefix="/api")
app.include_router(widget_router, prefix="/api")
