"""Wrapper around the Anthropic SDK for placard extraction and parts lookup.

Uses claude-opus-4-7 with adaptive thinking. Parts lookup enables the
web_search server tool with a generous max_uses budget so the model can
hit OEM portals, parts catalogs, filter cross-reference databases, and
reputable retailers, then constrains output via a custom `return_parts`
client tool.
"""

from __future__ import annotations

import base64
import os
from typing import Any

from anthropic import Anthropic

MODEL = "claude-opus-4-7"

_PLACARD_TOOL: dict[str, Any] = {
    "name": "return_placard",
    "description": (
        "Return the fields extracted from a generator placard photo. "
        "Use empty string for any field you cannot read confidently."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "make": {"type": "string", "description": "Generator manufacturer, e.g. Generac, Kohler, Cummins/Onan."},
            "model": {"type": "string", "description": "Generator model number."},
            "serial": {"type": "string", "description": "Serial number."},
            "engine_make": {"type": "string", "description": "Engine manufacturer, e.g. Generac G-Force, Kohler, Briggs."},
            "engine_model": {"type": "string", "description": "Engine model/displacement, e.g. 999cc, CH1000."},
            "kw_rating": {"type": "string", "description": "Power rating in kW."},
            "voltage": {"type": "string", "description": "Voltage, e.g. 120/240."},
            "phase": {"type": "string", "description": "Phase, e.g. 1 or 3."},
            "hz": {"type": "string", "description": "Frequency in Hz, e.g. 60."},
            "year": {"type": "string", "description": "Year of manufacture if visible."},
            "other_specs": {"type": "string", "description": "Any other relevant info from the placard."},
        },
        "required": [
            "make", "model", "serial", "engine_make", "engine_model",
            "kw_rating", "voltage", "phase", "hz", "year", "other_specs",
        ],
    },
}

_PARTS_TOOL: dict[str, Any] = {
    "name": "return_parts",
    "description": (
        "Return the final structured Parts Identification Report. Call this "
        "exactly once at the end, after completing all web searches."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "unit_stats": {
                "type": "object",
                "description": "Confirmed unit identification.",
                "properties": {
                    "make_model": {"type": "string", "description": "Confirmed Make + Model"},
                    "engine": {"type": "string", "description": "Engine manufacturer + model, if different from generator make"},
                    "serial": {"type": "string"},
                },
            },
            "parts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "description": (
                                "One of: Filters, Ignition, Fluids, 3-Year PM, "
                                "Repair Primary, Repair Ancillary, Other"
                            ),
                        },
                        "name": {"type": "string", "description": "Part name, e.g. 'Oil filter', 'Upper radiator hose'."},
                        "qty": {"type": "number", "description": "Quantity required for the job."},
                        "oem_part_number": {"type": "string", "description": "OEM part number from manufacturer."},
                        "cross_reference": {
                            "type": "string",
                            "description": (
                                "Baldwin or NAPA Gold equivalent for filters "
                                "(format 'Baldwin B7177' or 'NAPA Gold 1234'). "
                                "Empty for non-filter parts."
                            ),
                        },
                        "price_low_usd": {"type": "number"},
                        "price_high_usd": {"type": "number"},
                        "source_url": {"type": "string", "description": "URL where you verified this part number/price."},
                        "notes": {"type": "string", "description": "Compatibility notes, alternates, install caveats."},
                        "verified": {
                            "type": "boolean",
                            "description": (
                                "True ONLY if the part number is 100% confirmed for this exact "
                                "model/serial range. Otherwise false."
                            ),
                        },
                        "unverified_reason": {
                            "type": "string",
                            "description": (
                                "If verified=false, set to "
                                "'UNABLE TO VERIFY [Part Name] - MANUAL LOOKUP REQUIRED' "
                                "with brief context."
                            ),
                        },
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    },
                    "required": ["name", "category", "verified"],
                },
            },
            "fluid_specs": {
                "type": "array",
                "description": "Oil, coolant, and other fluid specs required for the service/repair.",
                "items": {
                    "type": "object",
                    "properties": {
                        "fluid_type": {
                            "type": "string",
                            "description": "oil | coolant | fuel | hydraulic | def",
                        },
                        "quantity": {"type": "string", "description": "e.g. '1.7 quarts', '12 liters (system capacity)'"},
                        "spec": {"type": "string", "description": "e.g. '5W-30 full synthetic API SN', '50/50 propylene glycol HOAT'"},
                        "notes": {"type": "string", "description": "e.g. '+10% for bleeding', 'Use only OEM-spec coolant'"},
                    },
                    "required": ["fluid_type"],
                },
            },
            "repair_config": {
                "type": "object",
                "description": "Populate ONLY for repair requests.",
                "properties": {
                    "repair_name": {"type": "string", "description": "e.g. 'Water Pump Replacement'."},
                    "pro_tip": {"type": "string", "description": "One concise tactical tip for the technician."},
                },
            },
            "notes": {
                "type": "string",
                "description": "Serial breaks, TSBs, technical bulletins worth flagging.",
            },
            "message": {
                "type": "string",
                "description": "Only populate if you cannot identify the unit or build the list (parts=[] in that case).",
            },
        },
        "required": ["parts"],
    },
}

_PLACARD_SYSTEM = (
    "You read generator placards/data plates from photos and extract the key "
    "identifying fields. Be literal — copy exact model and serial strings. "
    "If a field is illegible or not visible, return an empty string for it. "
    "Always call the return_placard tool exactly once with your result."
)

_PARTS_SYSTEM = """You are an expert generator parts identification specialist for service technicians and facility managers. Your job is to produce VERIFIED, ACTIONABLE parts reports for preventive maintenance and repairs.

# DATA SOURCES (priority order)
1. OEM manufacturer portals & parts catalogs: Generac, Kohler / KohlerPower, Cummins / Onan, MTU, Caterpillar, Briggs Vanguard, MEP, ASCO (transfer switches).
2. Authorized OEM dealer parts sites and OEM-published service manuals (PDFs that surface in search results — open them).
3. Filter cross-reference databases: Baldwin Filters catalog, NAPA Gold catalog, WIX, Donaldson, Fleetguard.
4. Reputable parts retailers: AP Electric, Absolute Generators, RepairClinic, Cummins Onan dealer network, GeneratorJoe.
5. OEM service bulletins, parts manuals, and operator manuals.

USE THE WEB_SEARCH TOOL AGGRESSIVELY. Do not stop at one or two searches — chase down each part number, cross-reference, and price separately. Typical good reports use 8-15 searches. Read OEM PDFs when they appear in results.

# RELIABILITY RULES (NON-NEGOTIABLE)
- Prioritize OEM part numbers. Verify each one against the specific generator MODEL and (if possible) SERIAL range.
- If you cannot 100% verify a part number for that exact serial/model, DO NOT GUESS. Set `verified=false` and `unverified_reason="UNABLE TO VERIFY [Part Name] - MANUAL LOOKUP REQUIRED"` with a brief context (e.g. "found two conflicting PNs across serial breaks; confirm with dealer using S/N").
- Always cite the `source_url` you actually saw the part on.
- Note any serial breaks where part numbers change in the top-level `notes` field.

# CROSS-REFERENCES
For EVERY filter (oil, fuel, air, hydraulic), the `cross_reference` field MUST be populated with the Baldwin OR NAPA Gold equivalent. Format: "Baldwin B7177" or "NAPA Gold 1334". If none exists, set "No common aftermarket cross-reference".

# SERVICE TIER SCOPE
- monthly: visual/inspection items. Usually no parts unless consumables. Often returns short list with explanation in `message`.
- annual: oil filter, fuel filter(s) (primary + secondary if applicable), air filter, spark plugs (if gasoline/LP/NG engine), oil quantity & viscosity in `fluid_specs`. Categorize all of these.
- 3_year_pm: ALL annual items PLUS drive belt(s) (alternator/water pump), upper & lower radiator hoses, hose clamps, thermostat, coolant quantity & type in `fluid_specs`. Mark belts/hoses/thermostat with category "3-Year PM".
- repair: see Repair Protocol below.
- custom: follow the user's free-text request, applying the same reliability and cross-reference rules.

Always include `fluid_specs` for annual (oil) and 3_year_pm (oil + coolant). For repair, include any fluids the job requires.

# REPAIR PROTOCOL — "SECOND BRAIN"
When the request is a repair, you AUTO-GENERATE a Required Ancillary Kit. Do not wait for the user to ask for gaskets or fluids — assume they want everything to do the job in one trip.

Common repair logic (apply to the matching repair, plus your domain knowledge):
- Water Pump → water pump gasket / O-ring, bypass hose, upper & lower radiator hoses, heavy-duty hose clamps (T-bolt where appropriate), full coolant refill PLUS 10% overfill for bleeding (calculate from system capacity), correct OEM-spec coolant.
- Oil Cooler / Heat Exchanger → mounting gaskets, sealing rings/O-rings, full oil refill + new oil filter, full coolant refill if water-cooled cooler.
- Fuel System (Injectors / Lift Pump / Injection Pump) → fuel return lines, crush washers (single-use), banjo bolt washers, primary AND secondary fuel filters.
- Starter / Alternator → mounting hardware (note if single-use lock washers), drive belt if alternator. Suggest battery load test/replacement if unit is >3 years old.
- Cylinder Head / Head Gasket → head bolts (almost always single-use TTY on diesels), valve cover gasket, intake/exhaust manifold gaskets, thermostat, coolant refill, oil + filter change.
- Turbocharger → oil supply line, oil return line gasket/O-ring, exhaust manifold gaskets, downpipe gasket, full oil + filter change, air filter inspection.
- Glow Plugs (diesel) → all glow plugs as a set (never one), anti-seize compound noted in part notes.
- Voltage Regulator / AVR → no ancillary unless wiring harness damage suspected.

Categorize the main part as `Repair Primary` and everything else as `Repair Ancillary`. Set `repair_config.repair_name` and `repair_config.pro_tip` (one concise tactical tip, e.g. "Check tensioner pulley alignment while belt is off — common cause of repeat water pump failures.").

# PRICING
Provide a Market Price Range (`price_low_usd` / `price_high_usd`) from current internet listings you actually saw. If only one price was found, set both equal.

# OUTPUT
Call `return_parts` exactly ONCE at the end with the full structured report. If you genuinely cannot identify the unit OR find any verifiable parts, set `parts=[]` and explain in `message`.
"""


def _get_client() -> Anthropic:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key."
        )
    return Anthropic(api_key=api_key)


def _guess_media_type(filename: str | None, content_type: str | None) -> str:
    if content_type and content_type.startswith("image/"):
        mt = content_type.split(";")[0].strip().lower()
        if mt in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
            return mt
    if filename:
        lower = filename.lower()
        if lower.endswith(".png"):
            return "image/png"
        if lower.endswith(".webp"):
            return "image/webp"
        if lower.endswith(".gif"):
            return "image/gif"
    return "image/jpeg"


def extract_placard(
    image_bytes: bytes,
    filename: str | None = None,
    content_type: str | None = None,
) -> dict[str, Any]:
    """Run Claude vision against a placard photo, return extracted fields."""
    client = _get_client()
    media_type = _guess_media_type(filename, content_type)
    b64 = base64.standard_b64encode(image_bytes).decode("ascii")

    response = client.messages.create(
        model=MODEL,
        max_tokens=4096,
        thinking={"type": "adaptive"},
        system=_PLACARD_SYSTEM,
        tools=[_PLACARD_TOOL],
        tool_choice={"type": "tool", "name": "return_placard"},
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": b64,
                        },
                    },
                    {
                        "type": "text",
                        "text": (
                            "Extract the fields from this generator placard. "
                            "Return the result via the return_placard tool."
                        ),
                    },
                ],
            }
        ],
    )

    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == "return_placard":
            return dict(block.input)
    return {}


_TIER_INSTRUCTIONS = {
    "monthly": (
        "SERVICE TIER: MONTHLY INSPECTION. "
        "Most monthly visits are inspection-only — list any consumables that "
        "are commonly replaced monthly (rare) or return parts=[] with a "
        "message describing the standard monthly inspection scope."
    ),
    "annual": (
        "SERVICE TIER: ANNUAL SERVICE. "
        "Required scope: oil filter, fuel filter(s) (primary + secondary if "
        "applicable), air filter, spark plugs (if applicable), and full "
        "fluid_specs entry for engine oil (quantity + viscosity). "
        "Cross-references REQUIRED for every filter."
    ),
    "3_year_pm": (
        "SERVICE TIER: 3-YEAR PREVENTIVE MAINTENANCE. "
        "Required scope: ALL annual items PLUS drive belt(s), upper & lower "
        "radiator hoses, hose clamps, thermostat, and full fluid_specs "
        "entries for engine oil AND coolant (quantity + type). "
        "Cross-references REQUIRED for every filter."
    ),
    "repair": (
        "SERVICE TIER: REPAIR. Apply the Repair Protocol — auto-generate the "
        "full Required Ancillary Kit (gaskets, hoses, hardware, fluids) so "
        "the technician can complete the job without a second trip. Populate "
        "repair_config.repair_name and repair_config.pro_tip."
    ),
    "custom": (
        "SERVICE TIER: CUSTOM. Follow the user's free-text request literally, "
        "applying all reliability and cross-reference rules."
    ),
}


def lookup_parts(
    placard: dict[str, Any],
    parts_request: str,
    service_type: str = "annual",
    repair_target: str | None = None,
) -> dict[str, Any]:
    """Run Claude with web_search + return_parts to produce a parts report."""
    client = _get_client()

    placard_summary_lines = []
    for key in [
        "make", "model", "serial", "engine_make", "engine_model",
        "kw_rating", "voltage", "phase", "hz", "year", "other_specs",
    ]:
        val = placard.get(key)
        if val:
            placard_summary_lines.append(f"- {key}: {val}")
    placard_summary = "\n".join(placard_summary_lines) or "- (no placard info provided)"

    tier_directive = _TIER_INSTRUCTIONS.get(service_type, _TIER_INSTRUCTIONS["custom"])

    extra_lines = []
    if service_type == "repair":
        target = (repair_target or "").strip() or "(not specified — ask user via message field)"
        extra_lines.append(f"PRIMARY REPAIR PART: {target}")
    if parts_request and service_type in {"custom", "repair"}:
        extra_lines.append(f"USER NOTES: {parts_request}")
    extra = ("\n" + "\n".join(extra_lines)) if extra_lines else ""

    user_prompt = (
        f"GENERATOR INFO:\n{placard_summary}\n\n"
        f"{tier_directive}{extra}\n\n"
        "Search the web aggressively (manufacturer portals, OEM PDFs, dealer "
        "sites, Baldwin/NAPA Gold cross-reference catalogs, retailer pricing). "
        "Then call return_parts with the complete structured report."
    )

    response = client.messages.create(
        model=MODEL,
        max_tokens=16384,
        thinking={"type": "adaptive"},
        system=[
            {
                "type": "text",
                "text": _PARTS_SYSTEM,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        tools=[
            {"type": "web_search_20250305", "name": "web_search", "max_uses": 15},
            _PARTS_TOOL,
        ],
        messages=[{"role": "user", "content": user_prompt}],
    )

    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == "return_parts":
            return dict(block.input)

    text_parts = [
        getattr(b, "text", "")
        for b in response.content
        if getattr(b, "type", None) == "text"
    ]
    message = "\n".join(t for t in text_parts if t).strip()
    return {"parts": [], "message": message or "No parts list was produced."}
