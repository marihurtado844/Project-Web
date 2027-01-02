from datetime import timedelta

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import Settings, get_settings
from app.errors import register_error_handlers
from app.rate_limit import RateLimiter
from app.routers import auth, cities, health, pages, searches
from app.routers.pages import STATIC_DIR
from app.security import SecurityHeadersMiddleware

SESSION_COOKIE = "session"
SESSION_MAX_AGE = 14 * 24 * 60 * 60  # 14 days, in seconds


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Project-Web")
    app.state.search_limiter = RateLimiter(settings.search_limit_per_hour)
    app.state.provider_cache_ttl = timedelta(minutes=settings.provider_cache_ttl_minutes)
    app.state.providers = searches.build_providers(settings)
    app.state.provider_timeout = settings.provider_timeout_seconds
    app.state.recommendation_limiter = RateLimiter(settings.recommendation_limit_per_hour)
    app.state.assistant = searches.build_assistant(settings)
    app.state.provider_budgets = settings.provider_monthly_budgets
    app.state.estimate_rules = settings.price_estimate_rules if settings.price_estimates_enabled else None

    # Signed (not encrypted) cookie holding only {"user_id": ...}; see docs/decisions.md.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie=SESSION_COOKIE,
        max_age=SESSION_MAX_AGE,
        same_site="lax",
        https_only=settings.env == "production",
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.env == "production")
    register_error_handlers(app)

    app.include_router(health.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(cities.router, prefix="/api")
    app.include_router(searches.router, prefix="/api")
    app.include_router(pages.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app(get_settings())
