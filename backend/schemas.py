from typing import Optional

from pydantic import BaseModel, Field


class PlacardInfo(BaseModel):
    make: Optional[str] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    engine_make: Optional[str] = None
    engine_model: Optional[str] = None
    kw_rating: Optional[str] = None
    voltage: Optional[str] = None
    phase: Optional[str] = None
    hz: Optional[str] = None
    year: Optional[str] = None
    other_specs: Optional[str] = None


class PartsLookupRequest(BaseModel):
    make: Optional[str] = None
    model: Optional[str] = None
    engine_make: Optional[str] = None
    engine_model: Optional[str] = None
    kw_rating: Optional[str] = None
    voltage: Optional[str] = None
    phase: Optional[str] = None
    hz: Optional[str] = None
    year: Optional[str] = None
    other_specs: Optional[str] = None
    parts_request: str = Field(
        default="all common maintenance parts",
        description="Free-text description of what parts the user is looking for.",
    )


class Part(BaseModel):
    name: str
    part_number: Optional[str] = None
    oem_or_aftermarket: Optional[str] = None
    price_low_usd: Optional[float] = None
    price_high_usd: Optional[float] = None
    source_url: Optional[str] = None
    notes: Optional[str] = None
    confidence: Optional[str] = None


class PartsLookupResponse(BaseModel):
    parts: list[Part] = Field(default_factory=list)
    message: Optional[str] = None
