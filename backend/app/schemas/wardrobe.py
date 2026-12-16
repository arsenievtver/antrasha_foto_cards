import uuid

from pydantic import BaseModel, Field


class WardrobePhoto(BaseModel):
    id: uuid.UUID
    url: str
    gender: str
    brand: str | None = None
    product_type: str | None = None
    card_caption: str | None = None
    handed_over: bool = False


class WardrobeResponse(BaseModel):
    saved: list[WardrobePhoto] = Field(default_factory=list)
    liked: list[WardrobePhoto] = Field(default_factory=list)
    disliked_ids: list[uuid.UUID] = Field(default_factory=list)
