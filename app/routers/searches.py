from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.auth import CurrentUser, OptionalUser
from app.db import get_db
from app.errors import (
    VALIDATION_RESPONSE,
    NotLoggedInError,
    SearchNotFoundError,
    error_responses,
)
from app.providers.base import TravelProvider
from app.providers.demo import DemoProvider
from app.models import Search
from app.schemas import (
    SearchDetailOut,
    SearchOut,
    SearchRequest,
    TravelOptionOut,
)
from app.services.search import collect_options, save_search

router = APIRouter(prefix="/searches", tags=["searches"])

DB = Annotated[Session, Depends(get_db)]


def get_providers() -> Sequence[TravelProvider]:
    """The providers a search asks. Only the demo provider for now; the real ones replace it."""
    return (DemoProvider(),)


Providers = Annotated[Sequence[TravelProvider], Depends(get_providers)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SearchDetailOut,
    summary="Search for trips",
    description=(
        "No account needed. When signed in, the search is linked to the account. "
        "A round trip returns the options of both directions, tagged `outbound` or `return`. "
        "The answer has the same shape as GET /api/searches/{id}."
    ),
    responses=VALIDATION_RESPONSE,
)
async def create_search(
    body: SearchRequest, user: OptionalUser, db: DB, providers: Providers
) -> SearchDetailOut:
    options = await collect_options(body, providers)
    # The session is synchronous, so the database work runs off the event loop.
    search = await run_in_threadpool(
        save_search, db, body, options, user.id if user is not None else None
    )
    return _detail(search)


@router.get(
    "",
    response_model=list[SearchOut],
    summary="The signed-in user's searches",
    description="Newest first. Only the user's own searches; anonymous searches never appear.",
    responses=error_responses(NotLoggedInError),
)
def list_searches(user: CurrentUser, db: DB) -> list[SearchOut]:
    searches = db.scalars(
        select(Search)
        .where(Search.user_id == user.id)
        # id breaks ties: SQLite keeps created_at to the second.
        .order_by(Search.created_at.desc(), Search.id.desc())
    )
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
    search = db.get(Search, search_id)
    # Anonymous searches have no owner, so they never match a signed-in user.
    if search is None or search.user_id != user.id:
        raise SearchNotFoundError
    return _detail(search)


def _detail(search: Search) -> SearchDetailOut:
    """What both POST and GET return, so the results page reads them the same way."""
    return SearchDetailOut(
        search_id=search.id,
        search=SearchOut.model_validate(search),
        options=[TravelOptionOut.model_validate(option) for option in search.options],
    )
