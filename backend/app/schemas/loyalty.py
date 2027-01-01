from datetime import date, datetime

from pydantic import BaseModel, Field


class LoyaltyAccountListItem(BaseModel):
    id: str
    phone: str
    name: str | None
    last_name: str | None
    discount_percent: int | None
    sex: str | None = None
    notes: str | None = None
    purchase_profile: dict | None = None
    balance: int
    nearest_expires_on: date | None


class BonusGrantOut(BaseModel):
    id: str
    account_id: str
    amount: int
    remaining: int
    issued_on: date
    expires_on: date
    campaign: str | None
    comment: str | None
    employee: str | None
    source: str
    cancelled_at: datetime | None
    created_at: datetime | None
    status: str


class BonusOperationOut(BaseModel):
    id: str
    grant_id: str
    kind: str
    delta: int
    sale_ref: str | None
    employee: str | None
    comment: str | None
    created_at: datetime | None


class LoyaltyAccountOut(LoyaltyAccountListItem):
    created_at: datetime | None
    updated_at: datetime | None
    grants: list[BonusGrantOut] = Field(default_factory=list)
    operations: list[BonusOperationOut] = Field(default_factory=list)


class LoyaltyAccountUpdate(BaseModel):
    name: str | None = None
    last_name: str | None = None
    discount_percent: int | None = None
    sex: str | None = None
    notes: str | None = None


class BonusGrantCreate(BaseModel):
    phone: str
    amount: int = Field(ge=1, le=100_000)
    months: int = Field(default=3, ge=1, le=24)
    campaign: str | None = None
    comment: str | None = None
    name: str | None = None
    last_name: str | None = None


class BonusGrantCancel(BaseModel):
    reason: str = Field(min_length=1)


class BonusQuoteRequest(BaseModel):
    account_id: str
    list_amount: float
    discount_percent: int | None = None
    bonus_requested: int | None = None


class BonusQuoteOut(BaseModel):
    account_id: str
    list_amount: float
    discount_percent: int | None
    discount_amount: float
    after: float
    cap: int
    balance: int
    bonus_requested: int | None
    spend: int
    to_pay: float
    quote_only: bool = True
