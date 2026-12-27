from fastapi import APIRouter

from app.cities import CITIES, City
from app.schemas import CityOut

router = APIRouter(tags=["cities"])


@router.get(
    "/cities",
    response_model=list[CityOut],
    summary="List the supported cities",
    description="Closed list for the origin and destination autocomplete. No account needed.",
)
def list_cities() -> tuple[City, ...]:
    return CITIES
