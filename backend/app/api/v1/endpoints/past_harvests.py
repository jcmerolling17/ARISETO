from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_active_user
from app.db.session import get_db
from app.models import User
from app.schemas.past_harvest import PastHarvestIn, PastHarvestItem
from app.services import past_harvest_service

router = APIRouter(tags=["past-harvests"])

_ERRORS_422 = (
    "422 field_not_in_farm, crop_not_found, variety_not_found, area_exceeds_field, "
    "month_out_of_range, harvest_in_future, harvest_not_after_planting, months_too_far_apart, "
    "kg_per_sack_required, kg_per_sack_not_allowed, kg_per_sack_out_of_range"
)


@router.get("/farms/{farm_id}/past-harvests", response_model=list[PastHarvestItem])
def list_past_harvests(
    farm_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> list[PastHarvestItem]:
    """The farm's past harvests, latest harvest month first. Farm owners only.

    Errors: 403 not_farm_member, not_farm_owner.
    """
    return past_harvest_service.list_past_harvests(db, user, farm_id)


@router.post(
    "/farms/{farm_id}/past-harvests",
    status_code=status.HTTP_201_CREATED,
    response_model=PastHarvestItem,
)
def create_past_harvest(
    farm_id: int,
    data: PastHarvestIn,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> PastHarvestItem:
    """Record a harvest from a season before the farm used ARISETO. Farm owners only. With
    unusual values the answer is 409 confirm_warnings with the warnings; send again with
    confirm true to save anyway.

    Errors: 403 not_farm_member, not_farm_owner; 409 confirm_warnings; 422 (see the list)."""
    return past_harvest_service.create_past_harvest(db, user, farm_id, data)


@router.patch("/past-harvests/{past_harvest_id}", response_model=PastHarvestItem)
def update_past_harvest(
    past_harvest_id: int,
    data: PastHarvestIn,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> PastHarvestItem:
    """Replace a past harvest with the sent record. Any current owner of its farm.

    Errors: 404 past_harvest_not_found (also for non-members); 403 not_farm_owner;
    409 confirm_warnings; 422 (as for creating)."""
    return past_harvest_service.update_past_harvest(db, user, past_harvest_id, data)


@router.delete("/past-harvests/{past_harvest_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_past_harvest(
    past_harvest_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a past harvest. Any current owner of its farm.

    Errors: 404 past_harvest_not_found (also for non-members); 403 not_farm_owner."""
    past_harvest_service.delete_past_harvest(db, user, past_harvest_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


create_past_harvest.__doc__ += f"\n\n{_ERRORS_422}."
