from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool

from app.models.enums import CropSeason, PastHarvestSource
from app.schemas.expense import Money

# A month as "YYYY-MM"; the service stores it as the month's first day.
Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
Hectares = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=4)]


def _blank_to_none(value: str | None) -> str | None:
    value = value.strip() if value is not None else None
    return value or None


class PastHarvestIn(BaseModel):
    """POST /farms/{farm_id}/past-harvests and PATCH /past-harvests/{id} body (the whole
    record). variety_id null means "Other or not sure". kg_per_sack goes with sacks only.
    confirm true saves even when the record has warnings."""

    model_config = ConfigDict(extra="forbid")

    field_id: int
    crop_id: int
    variety_id: int | None = None
    area_planted_ha: Hectares
    planted_month: Month
    harvested_month: Month
    amount: Money
    amount_unit: Literal["kg", "sack"]
    kg_per_sack: Annotated[Decimal | None, Field(gt=0, max_digits=6, decimal_places=2)] = None
    data_source: PastHarvestSource
    fertilizer_bags: Annotated[int | None, Field(ge=0, le=999)] = None
    total_cost_php: Annotated[Decimal | None, Field(gt=0, max_digits=12, decimal_places=2)] = None
    notes: Annotated[str | None, Field(max_length=500), AfterValidator(_blank_to_none)] = None
    confirm: StrictBool = False


class PastHarvestItem(BaseModel):
    """A past harvest as the list shows it; months are "YYYY-MM"."""

    past_harvest_id: int
    field_id: int
    field_name: str
    crop_id: int
    crop_name: str
    variety_id: int | None
    variety_name: str | None
    area_planted_ha: float
    planted_month: str
    harvested_month: str
    season: CropSeason
    season_year: int
    amount: float
    amount_unit: Literal["kg", "sack"]
    kg_per_sack: float | None
    quantity_kg: float
    yield_t_ha: float
    data_source: PastHarvestSource
    fertilizer_bags: int | None
    total_cost_php: float | None
    notes: str | None
    recorded_by_me: bool


class NameCount(BaseModel):
    name: str
    count: int


class PastHarvestCounts(BaseModel):
    """GET /admin/past-harvests/counts: all-time counts of past-harvest records."""

    total: int
    by_crop: list[NameCount]
    by_municipality: list[NameCount]
    by_data_source: list[NameCount]


def month_start(value: str) -> date:
    year, month = value.split("-")
    return date(int(year), int(month), 1)
