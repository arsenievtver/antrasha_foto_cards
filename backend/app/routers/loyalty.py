from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AdminPrincipal, require_permission
from app.schemas.loyalty import (
    BonusGrantCancel,
    BonusGrantCreate,
    BonusQuoteOut,
    BonusQuoteRequest,
    LoyaltyAccountListItem,
    LoyaltyAccountOut,
    LoyaltyAccountUpdate,
)
from app.config import settings
from app.services.loyalty import (
    SOURCE_GIFTCARD,
    LoyaltyError,
    account_detail,
    cancel_grant,
    get_account,
    issue_grant,
    list_accounts,
    quote_account,
    update_account,
)
from app.services.loyalty_client_sync import run_client_sync

router = APIRouter(prefix="/loyalty", tags=["loyalty"])


def _employee(principal: AdminPrincipal) -> str:
    if principal.user is not None:
        return (principal.user.display_name or "").strip() or "Сотрудник"
    return "Сотрудник"


def _raise(exc: LoyaltyError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/sync")
def sync_loyalty_clients(
    db: Session = Depends(get_db),
    _: AdminPrincipal = Depends(require_permission("giftcards")),
) -> dict:
    if not settings.moysklad_configured:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Не задан токен МойСклад")
    try:
        return run_client_sync(db, settings)
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Не удалось синхронизировать клиентов",
        ) from exc


@router.get("/accounts", response_model=list[LoyaltyAccountListItem])
def list_loyalty_accounts(
    query: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: AdminPrincipal = Depends(require_permission("giftcards")),
) -> list[LoyaltyAccountListItem]:
    try:
        rows = list_accounts(db, query=query, limit=limit)
    except LoyaltyError as exc:
        _raise(exc)
    return [LoyaltyAccountListItem(**row) for row in rows]


@router.get("/accounts/{account_id}", response_model=LoyaltyAccountOut)
def get_loyalty_account(
    account_id: str,
    db: Session = Depends(get_db),
    _: AdminPrincipal = Depends(require_permission("giftcards")),
) -> LoyaltyAccountOut:
    try:
        account = get_account(db, account_id)
    except LoyaltyError as exc:
        _raise(exc)
    return LoyaltyAccountOut(**account_detail(account))


@router.patch("/accounts/{account_id}", response_model=LoyaltyAccountOut)
def patch_loyalty_account(
    account_id: str,
    body: LoyaltyAccountUpdate,
    db: Session = Depends(get_db),
    _: AdminPrincipal = Depends(require_permission("giftcards")),
) -> LoyaltyAccountOut:
    data = body.model_dump(exclude_unset=True)
    try:
        account = update_account(
            db,
            account_id,
            name=data.get("name"),
            last_name=data.get("last_name"),
            discount_percent=data.get("discount_percent"),
            sex=data.get("sex"),
            notes=data.get("notes"),
            fields=set(data),
        )
        db.commit()
    except LoyaltyError as exc:
        db.rollback()
        _raise(exc)
    db.refresh(account)
    return LoyaltyAccountOut(**account_detail(get_account(db, account_id)))


@router.post("/grants", response_model=LoyaltyAccountOut, status_code=status.HTTP_201_CREATED)
def create_loyalty_grant(
    body: BonusGrantCreate,
    db: Session = Depends(get_db),
    principal: AdminPrincipal = Depends(require_permission("giftcards")),
) -> LoyaltyAccountOut:
    try:
        account, _grant = issue_grant(
            db,
            phone=body.phone,
            amount=body.amount,
            months=body.months,
            campaign=body.campaign,
            comment=body.comment,
            name=body.name,
            last_name=body.last_name,
            employee=_employee(principal),
            source=SOURCE_GIFTCARD,
        )
        db.commit()
    except LoyaltyError as exc:
        db.rollback()
        _raise(exc)
    return LoyaltyAccountOut(**account_detail(get_account(db, account.id)))


@router.post("/grants/{grant_id}/cancel", response_model=LoyaltyAccountOut)
def cancel_loyalty_grant(
    grant_id: str,
    body: BonusGrantCancel,
    db: Session = Depends(get_db),
    principal: AdminPrincipal = Depends(require_permission("giftcards")),
) -> LoyaltyAccountOut:
    try:
        grant = cancel_grant(
            db,
            grant_id,
            reason=body.reason,
            employee=_employee(principal),
        )
        db.commit()
    except LoyaltyError as exc:
        db.rollback()
        _raise(exc)
    return LoyaltyAccountOut(**account_detail(get_account(db, grant.account_id)))


@router.post("/quote", response_model=BonusQuoteOut)
def quote_loyalty_check(
    body: BonusQuoteRequest,
    db: Session = Depends(get_db),
    _: AdminPrincipal = Depends(require_permission("giftcards")),
) -> BonusQuoteOut:
    data = body.model_dump(exclude_unset=True)
    try:
        payload = quote_account(
            db,
            account_id=body.account_id,
            list_amount=body.list_amount,
            discount_percent=body.discount_percent,
            bonus_requested=body.bonus_requested,
            discount_set="discount_percent" in data,
        )
    except LoyaltyError as exc:
        _raise(exc)
    return BonusQuoteOut(**payload)
