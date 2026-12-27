from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.auth import CurrentUser, OptionalUser
from app.db import get_db
from app.errors import (
    VALIDATION_RESPONSE,
    NotLoggedInError,
    SearchNotFoundError,
    TooManySearchesError,
    error_responses,
)
from app.config import Settings
from app.providers.base import Mode, TravelProvider
from app.providers.demo import DemoProvider
from app.providers.blablacar_gtfs import BlaBlaCarTimetableProvider
from app.providers.serpapi import SerpApiProvider
from app.providers.transitous import TransitousProvider
from app.models import Search, User
from app.rate_limit import RateLimiter, client_ip
from app.schemas import (
    SearchDetailOut,
    SearchOut,
    SearchRequest,
    SearchUpdate,
    TravelOptionOut,
)
from app.services.provider_cache import ProviderCache
from app.services.search import RETRYABLE, collect_options, merge_retry, save_search

router = APIRouter(prefix="/searches", tags=["searches"])

DB = Annotated[Session, Depends(get_db)]


def build_providers(settings: Settings) -> tuple[TravelProvider, ...]:
    """The providers a search asks. Each real provider takes its mode from the demo
    provider, which keeps answering for the rest (decision 14)."""
    providers: list[TravelProvider] = []
    demo_modes: set[Mode] = {"flight", "coach", "train"}
    if settings.serpapi_api_key is not None:
        providers.append(SerpApiProvider(
            settings.serpapi_api_key.get_secret_value(), timeout=settings.serpapi_timeout_seconds
        ))
        demo_modes.discard("flight")
    if settings.blablacar_timetable:
        providers.append(BlaBlaCarTimetableProvider())
        demo_modes.discard("coach")
    if settings.transitous_trains:
        providers.append(TransitousProvider(contact=settings.transitous_contact))
        demo_modes.discard("train")
    return (*providers, DemoProvider(modes=sorted(demo_modes)))


def get_providers(request: Request) -> Sequence[TravelProvider]:
    return request.app.state.providers


Providers = Annotated[Sequence[TravelProvider], Depends(get_providers)]


def get_search_limiter(request: Request) -> RateLimiter:
    return request.app.state.search_limiter


Limiter = Annotated[RateLimiter, Depends(get_search_limiter)]


def get_provider_cache(request: Request, db: DB) -> ProviderCache:
    return ProviderCache(db, request.app.state.provider_cache_ttl)


Cache = Annotated[ProviderCache, Depends(get_provider_cache)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SearchDetailOut,
    summary="Search for trips",
    description=(
        "No account needed. When signed in, the search is linked to the account. "
        "A round trip returns the options of both directions, tagged `outbound` or `return`. "
        "The answer has the same shape as GET /api/searches/{id}. "
        "Each visitor (IP address), or each user when signed in, may search a limited "
        "number of times per hour; past it the answer is 429 with a `Retry-After` header."
    ),
    responses={**error_responses(TooManySearchesError), **VALIDATION_RESPONSE},
)
async def create_search(
    body: SearchRequest,
    user: OptionalUser,
    db: DB,
    providers: Providers,
    limiter: Limiter,
    cache: Cache,
    request: Request,
) -> SearchDetailOut:
    # Checked here, after the body is valid, so a mistyped form does not use up a search.
    _count_search(limiter, user, request)
    collected = await collect_options(
        body, providers, cache, timeout=request.app.state.provider_timeout
    )
    # The session is synchronous, so the database work runs off the event loop.
    search = await run_in_threadpool(
        save_search, db, body, collected, user.id if user is not None else None
    )
    return _detail(search)


@router.post(
    "/{search_id}/retry",
    response_model=SearchDetailOut,
    summary="Ask the providers that failed again",
    description=(
        "Asks again only the providers whose status is `timeout` or `error`, adds their "
        "options to the search and updates their status. Counts as a search for the hourly "
        "limit. A signed-in user's search can be retried only by that user (others get 404); "
        "a search made without an account can be retried from the results page that shows it."
    ),
    responses={
        **error_responses(SearchNotFoundError, TooManySearchesError),
        **VALIDATION_RESPONSE,
    },
)
async def retry_search(
    search_id: int,
    user: OptionalUser,
    db: DB,
    providers: Providers,
    limiter: Limiter,
    cache: Cache,
    request: Request,
) -> SearchDetailOut:
    search = await run_in_threadpool(db.get, Search, search_id)
    if search is None or (search.user_id is not None and (user is None or user.id != search.user_id)):
        raise SearchNotFoundError
    failed = {
        (s["provider"], s["direction"]) for s in search.provider_status if s["status"] in RETRYABLE
    }
    if not failed:
        return _detail(search)
    _count_search(limiter, user, request)
    # Rebuilt without validation: it was valid when saved, even if its date has passed since.
    body = SearchRequest.model_construct(
        **{name: getattr(search, name) for name in SearchRequest.model_fields}
    )
    collected = await collect_options(
        body, providers, cache, timeout=request.app.state.provider_timeout, only=failed
    )
    search = await run_in_threadpool(merge_retry, db, search, collected)
    return _detail(search)


def _count_search(limiter: RateLimiter, user: User | None, request: Request) -> None:
    """One more search for the hourly limit: per user when signed in, else per IP."""
    key = f"user:{user.id}" if user is not None else f"ip:{client_ip(request)}"
    retry_after = limiter.hit(key)
    if retry_after is not None:
        raise TooManySearchesError(retry_after)


@router.get(
    "",
    response_model=list[SearchOut],
    summary="The signed-in user's searches",
    description=(
        "Newest first. Only the user's own searches; anonymous searches never appear. "
        "`?saved=true` returns only the favourites."
    ),
    responses={**error_responses(NotLoggedInError), **VALIDATION_RESPONSE},
)
def list_searches(
    user: CurrentUser,
    db: DB,
    saved: Annotated[bool, Query(description="Only the favourites")] = False,
) -> list[SearchOut]:
    query = select(Search).where(Search.user_id == user.id)
    if saved:
        query = query.where(Search.is_saved.is_(True))
    # id breaks ties: SQLite keeps created_at to the second.
    searches = db.scalars(query.order_by(Search.created_at.desc(), Search.id.desc()))
    return [SearchOut.model_validate(search) for search in searches]


@router.get(
    "/{search_id}",
    response_model=SearchDetailOut,
    summary="Reopen a saved search",
    description="Only for its owner. Another user's search and anonymous searches are 404.",
    # 422 when the id is not a number.
    responses={**error_responses(NotLoggedInError, SearchNotFoundError), **VALIDATION_RESPONSE},
)
def get_search(search_id: int, user: CurrentUser, db: DB) -> SearchDetailOut:
    return _detail(_owned(db, search_id, user.id))


@router.patch(
    "/{search_id}",
    response_model=SearchOut,
    summary="Mark or unmark a search as a favourite",
    description='Body `{"is_saved": true}`. Only for its owner; others get 404, like GET.',
    responses={**error_responses(NotLoggedInError, SearchNotFoundError), **VALIDATION_RESPONSE},
)
def update_search(search_id: int, body: SearchUpdate, user: CurrentUser, db: DB) -> SearchOut:
    search = _owned(db, search_id, user.id)
    search.is_saved = body.is_saved
    db.commit()
    return SearchOut.model_validate(search)


def _owned(db: Session, search_id: int, user_id: int) -> Search:
    """The search if it belongs to the user. Anonymous searches have no owner, so they
    never match; a missing id and someone else's search get the same 404."""
    search = db.get(Search, search_id)
    if search is None or search.user_id != user_id:
        raise SearchNotFoundError
    return search


def _detail(search: Search) -> SearchDetailOut:
    """What both POST and GET return, so the results page reads them the same way."""
    return SearchDetailOut(
        search_id=search.id,
        search=SearchOut.model_validate(search),
        options=[TravelOptionOut.model_validate(option) for option in search.options],
        providers=search.provider_status or [],
    )
