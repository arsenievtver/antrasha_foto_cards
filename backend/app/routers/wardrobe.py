import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_optional_user, get_session_or_404, parse_session_id
from app.schemas.wardrobe import WardrobeResponse
from app.services.wardrobe import load_wardrobe
from app.services.weights import touch_session

router = APIRouter(prefix="/wardrobe", tags=["wardrobe"])


@router.get("", response_model=WardrobeResponse)
def get_wardrobe(
    db: Session = Depends(get_db),
    session_id: uuid.UUID = Depends(parse_session_id),
    user=Depends(get_optional_user),
) -> WardrobeResponse:
    get_session_or_404(db, session_id)
    touch_session(db, session_id)
    db.commit()
    data = load_wardrobe(
        db,
        user_id=user.id if user else None,
        session_id=session_id,
    )
    return WardrobeResponse(**data)
