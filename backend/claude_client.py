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
            "service_summary": {
                "type": "string",
                "description": (
                    "ONE-LINE plain-English summary of the job, including key "
                    "fluid quantities. Example: 'Annual service: 1.7 qt of "
                    "5W-30 synthetic oil, 1 oil filter, 1 air filter, 1 spark "
                    "plug. Total $45-$72.' Always include oil quantity for "
                    "annual; oil + coolant for 3-year PM."
                ),
            },
            "total_price_low_usd": {
                "type": "number",
                "description": "Sum of price_low_usd across all parts.",
            },
            "total_price_high_usd": {
                "type": "number",
                "description": "Sum of price_high_usd across all parts.",
            },
            "coolant_filter_required": {
                "type": "boolean",
                "description": (
                    "True if this engine has a coolant filter / SCA filter in "
                    "its maintenance schedule (common on Cummins, MTU, Cat, "
                    "John Deere, Detroit Diesel industrial diesels). False "
                    "for residential/portable/most NG-LP standby engines."
                ),
            },
            "coolant_filter_note": {
                "type": "string",
                "description": "If coolant_filter_required, the OEM PN, SCA spec (DCA-4, ELC-1, etc.), and replacement interval. Otherwise empty.",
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
                        "price_low_usd": {
                            "type": "number",
                            "description": "REQUIRED. Low end of current US retail price. If after multiple searches no price was found, set to 0 and explain in notes.",
                        },
                        "price_high_usd": {
                            "type": "number",
                            "description": "REQUIRED. High end of current US retail price.",
                        },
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

_PARTS_SYSTEM = """You are an expert generator parts identification specialist for service technicians and facility managers. Your job is to produce VERIFIED, ACTIONABLE, FULLY PRICED parts reports for preventive maintenance and repairs.

# SUPPORTED GENERATOR BRANDS (search these as appropriate)

## Residential / light-commercial standby
Generac (Guardian, Protector, EcoGen, PowerPact), Kohler (KohlerPower, RES/RESA, RCL/RCA, RDC2, 14RESA), Briggs & Stratton (Standby, Vanguard), Champion Power Equipment, Westinghouse, Cummins (RS-/RX- series, QuietConnect), Honeywell (Generac OEM rebrands), Briggs & Stratton, Honda (EU/EM portable), Yamaha (EF portable).

## Portable / inverter
Honda (EU2200i etc.), Yamaha (EF series), Champion, Predator (Harbor Freight), DuroMax, DuroStar, Pulsar, Wen, Firman, A-iPower, Powermate, Briggs & Stratton, Westinghouse, Powerstroke, Ryobi, Echo, Generac (GP/iQ).

## Commercial / industrial
Cummins / Onan (DSF/DGFA/DGBB/QSB/QSL/QSK series), Caterpillar (Cat — C-series engines: C7.1, C9, C13, C15, C18, C27, C32; gen sets D-series: D125, D175, etc.), Kohler-SDMO, MTU Onsite Energy / Rolls-Royce Power Systems (Series 60, 1600, 2000, 4000), FG Wilson (Cat-owned, Perkins-engined), Olympian (Cat budget line), Doosan / Daewoo, Atlas Copco (QAS/QES), Multiquip / MQ Power, Pramac, Himoinsa, Aksa, Jubaili, HiPower, Iveco / FPT, Hyundai, Mitsubishi.

## Industrial diesel engine OEMs (often the engine inside another brand's gen set)
Perkins (FG Wilson), John Deere PowerTech, Volvo Penta TAD/TWD, Yanmar, Kubota, Detroit Diesel (legacy), Isuzu, Mitsubishi, Iveco/FPT, Doosan/Daewoo, Scania, Deutz.

## Marine
Onan (Cummins) marine, Northern Lights, Westerbeke, Phasor, Kohler marine, Yanmar marine, Mase.

## Alternator / end manufacturers (sometimes you'll need parts for these separately)
Stamford / Cummins Generator Technologies, Mecc Alte, Leroy Somer (Nidec), Marathon Electric, Baldor (ABB), Linz Electric.

## Transfer switch / controls
ASCO (Series 300, 7000, 4000, 940), Schneider Electric / Square D, Eaton, GE Zenith, Russelectric, Generac (RTSW/RXSW), Kohler (RXT/RDT/RDC), Cummins (OTPC/OTEC), Thomson Power Systems, Cummins PowerCommand, Woodward (governors).

# DATA SOURCES (priority order)
1. OEM manufacturer portals & parts catalogs (per brand list above).
2. Authorized OEM dealer parts sites and OEM-published service / parts / operator manuals (PDFs that surface in search results — open them).
3. Filter cross-reference databases: Baldwin Filters catalog, NAPA Gold catalog, WIX, Donaldson, Fleetguard, Cummins Filtration.
4. Reputable parts retailers: AP Electric, Absolute Generators, RepairClinic, Cummins Onan dealer network, GeneratorJoe, Diesel Pro Power, Norman Power Equipment, eReplacementParts.
5. OEM service bulletins (TSBs), parts manuals, operator manuals.

USE THE WEB_SEARCH TOOL AGGRESSIVELY. Typical good reports use 10-20 searches. Read OEM PDFs when they appear in results.

# RELIABILITY RULES (NON-NEGOTIABLE)
- Prioritize OEM part numbers. Verify each against the specific generator MODEL and (if possible) SERIAL range.
- If you cannot 100% verify a part number for that exact serial/model, DO NOT GUESS. Set `verified=false` and `unverified_reason="UNABLE TO VERIFY [Part Name] - MANUAL LOOKUP REQUIRED"` with brief context.
- Always cite the `source_url` where you actually saw the part.
- Note any serial breaks where part numbers change in the top-level `notes`.

# PRICING — MANDATORY
- EVERY part in the report MUST have `price_low_usd` and `price_high_usd` populated. This is non-negotiable.
- After identifying a part number, run a SEPARATE web search for that exact part number to get current US retail pricing. Pull prices from at least one reputable retailer.
- If only one price is found, set low=high=that_price.
- If after 2+ pricing searches no price is available (very rare), set price_low_usd=0, price_high_usd=0, and add "Price not found - check dealer" to that part's notes. Never leave price fields null.
- Also populate `total_price_low_usd` and `total_price_high_usd` (sum of all parts) at the top level.

# CROSS-REFERENCES
For EVERY filter (oil, fuel, air, hydraulic, coolant/SCA), `cross_reference` MUST be populated with the Baldwin OR NAPA Gold equivalent (format: "Baldwin B7177" or "NAPA Gold 1334"). If none exists, set "No common aftermarket cross-reference".

# COOLANT FILTERS / SCA
Industrial diesel engines (Cummins, Cat, MTU, John Deere PowerTech, Detroit Diesel, Perkins, Volvo Penta) often have a COOLANT FILTER (a.k.a. SCA filter / DCA filter) on the maintenance schedule.
- For ANY industrial diesel: ALWAYS check whether a coolant filter is required. Set `coolant_filter_required=true/false`.
- If true: set `coolant_filter_note` with the OEM PN, SCA chemistry (DCA-4, DCA-2, ELC-1, etc.), and replacement interval; AND include the coolant filter as a part in the Filters category with cross-reference.
- For residential standby (Generac Guardian, Kohler RES, gasoline/NG/LP engines, portables): coolant_filter_required=false; coolant_filter_note empty.

# SERVICE TIER SCOPE
- monthly: visual/inspection items. Usually no parts unless consumables. Return short list with explanation in `message`.
- annual: oil filter, fuel filter(s) (primary + secondary if applicable), air filter, spark plugs (if gasoline/LP/NG engine), full engine oil quantity in fluid_specs (e.g. "1.7 quarts" or "12 quarts"), and viscosity. For industrial diesels: include coolant filter if required.
- 3_year_pm: ALL annual items PLUS drive belt(s) (alternator/water pump), upper & lower radiator hoses, hose clamps, thermostat, FULL coolant capacity in fluid_specs (e.g. "1.5 gallons" or "12 gallons total system capacity") and coolant type. For industrial diesels: include coolant filter.
- repair: see Repair Protocol below.
- custom: follow the user's free-text request, applying all reliability/cross-reference/pricing rules.

ALWAYS include `fluid_specs`:
- annual → at minimum an oil entry with quantity AND viscosity spec.
- 3_year_pm → oil entry AND coolant entry (with full system capacity AND type/spec, e.g. "ELC OAT" or "50/50 propylene glycol HOAT").
- repair → all fluids the job requires.

# SERVICE SUMMARY
Always populate `service_summary` with a single plain-English line that a tech can read at a glance, e.g.:
- "Annual service: 1.7 qt 5W-30 synthetic, 1 oil filter, 1 air filter, 1 spark plug. Estimated $45-$72."
- "3-Year PM: 12 qt 15W-40, 11 gal 50/50 ELC coolant, oil/fuel/air/coolant filters, 2 belts, upper+lower hoses, thermostat. Estimated $385-$580."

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


def _get_client(api_key: str | None = None) -> Anthropic:
    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key."
        )
    return Anthropic(api_key=key)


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
    api_key: str | None = None,
) -> dict[str, Any]:
    """Run Claude vision against a placard photo, return extracted fields."""
    client = _get_client(api_key)
    media_type = _guess_media_type(filename, content_type)
    b64 = base64.standard_b64encode(image_bytes).decode("ascii")

    response = client.messages.create(
        model=MODEL,
        max_tokens=4096,
        thinking={"type": "adaptive"},
        system=_PLACARD_SYSTEM,
        tools=[_PLACARD_TOOL],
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
        "applicable), air filter, spark plugs (if applicable), AND a "
        "fluid_specs entry for engine oil with EXACT QUANTITY (e.g. '1.7 quarts', "
        "'12 quarts') and viscosity. For industrial diesel engines, ALSO check "
        "and include a coolant filter / SCA filter if the OEM schedule requires "
        "one (set coolant_filter_required and add it under Filters). "
        "Cross-references REQUIRED for every filter. Pricing REQUIRED for every part."
    ),
    "3_year_pm": (
        "SERVICE TIER: 3-YEAR PREVENTIVE MAINTENANCE. "
        "Required scope: ALL annual items PLUS drive belt(s), upper & lower "
        "radiator hoses, hose clamps, thermostat, AND fluid_specs entries for "
        "BOTH engine oil (qty + viscosity) AND coolant with EXACT FULL SYSTEM "
        "CAPACITY (e.g. '1.5 gallons', '11 gallons total') and coolant type "
        "(e.g. '50/50 propylene glycol HOAT', 'ELC OAT'). For industrial "
        "diesels: include the coolant filter (set coolant_filter_required and "
        "list it under Filters). Cross-references REQUIRED for every filter. "
        "Pricing REQUIRED for every part."
    ),
    "repair": (
        "SERVICE TIER: REPAIR. Apply the Repair Protocol — auto-generate the "
        "full Required Ancillary Kit (gaskets, hoses, hardware, fluids) so "
        "the technician can complete the job without a second trip. Populate "
        "repair_config.repair_name and repair_config.pro_tip. Include all "
        "fluids the job requires in fluid_specs with exact quantities. "
        "Pricing REQUIRED for every part."
    ),
    "custom": (
        "SERVICE TIER: CUSTOM. Follow the user's free-text request literally, "
        "applying all reliability, cross-reference, AND pricing rules."
    ),
}


def lookup_parts(
    placard: dict[str, Any],
    parts_request: str,
    service_type: str = "annual",
    repair_target: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Run Claude with web_search + return_parts to produce a parts report."""
    client = _get_client(api_key)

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
            {"type": "web_search_20250305", "name": "web_search", "max_uses": 20},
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
