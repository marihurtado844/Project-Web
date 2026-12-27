from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.auth import OptionalUser
from app.db import get_db
from app.errors import VALIDATION_RESPONSE
from app.providers.base import TravelProvider
from app.providers.demo import DemoProvider
from app.schemas import SearchRequest, SearchResultOut, TravelOptionOut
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
    response_model=SearchResultOut,
    summary="Search for trips",
    description=(
        "No account needed. When signed in, the search is linked to the account. "
        "A round trip returns the options of both directions, tagged `outbound` or `return`."
    ),
    responses=VALIDATION_RESPONSE,
)
async def create_search(
    body: SearchRequest, user: OptionalUser, db: DB, providers: Providers
) -> SearchResultOut:
    options = await collect_options(body, providers)
    # The session is synchronous, so the database work runs off the event loop.
    search = await run_in_threadpool(
        save_search, db, body, options, user.id if user is not None else None
    )
    return SearchResultOut(
        search_id=search.id,
        options=[TravelOptionOut.model_validate(option) for option in search.options],
    )
