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
    serial: Optional[str] = None
    engine_make: Optional[str] = None
    engine_model: Optional[str] = None
    kw_rating: Optional[str] = None
    voltage: Optional[str] = None
    phase: Optional[str] = None
    hz: Optional[str] = None
    year: Optional[str] = None
    other_specs: Optional[str] = None
    service_type: str = Field(
        default="annual",
        description="monthly | annual | 3_year_pm | repair | custom",
    )
    repair_target: Optional[str] = Field(
        default=None,
        description="Required when service_type=repair, e.g. 'water pump'.",
    )
    parts_request: str = Field(
        default="",
        description="Free-text override / extra context, used directly when service_type=custom.",
    )


class Part(BaseModel):
    category: Optional[str] = None
    name: str
    qty: Optional[float] = None
    oem_part_number: Optional[str] = None
    cross_reference: Optional[str] = None
    price_low_usd: Optional[float] = None
    price_high_usd: Optional[float] = None
    source_url: Optional[str] = None
    notes: Optional[str] = None
    verified: Optional[bool] = None
    unverified_reason: Optional[str] = None
    confidence: Optional[str] = None


class FluidSpec(BaseModel):
    fluid_type: str
    quantity: Optional[str] = None
    spec: Optional[str] = None
    notes: Optional[str] = None


class UnitStats(BaseModel):
    make_model: Optional[str] = None
    engine: Optional[str] = None
    serial: Optional[str] = None


class RepairConfig(BaseModel):
    repair_name: Optional[str] = None
    pro_tip: Optional[str] = None


class PartsLookupResponse(BaseModel):
    unit_stats: Optional[UnitStats] = None
    service_summary: Optional[str] = None
    total_price_low_usd: Optional[float] = None
    total_price_high_usd: Optional[float] = None
    coolant_filter_required: Optional[bool] = None
    coolant_filter_note: Optional[str] = None
    parts: list[Part] = Field(default_factory=list)
    fluid_specs: list[FluidSpec] = Field(default_factory=list)
    repair_config: Optional[RepairConfig] = None
    notes: Optional[str] = None
    message: Optional[str] = None
