"""Wrapper around the Anthropic SDK for placard extraction and parts lookup.

Uses claude-opus-4-7 with adaptive thinking. Parts lookup enables the
web_search server tool and constrains output via a custom `return_parts`
client tool. Placard extraction constrains output via `return_placard`.
"""

from __future__ import annotations

import base64
import json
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
        "Return the final list of replacement parts for the generator. "
        "Call this exactly once after completing web searches."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "parts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Common part name, e.g. 'Oil filter'."},
                        "part_number": {"type": "string", "description": "OEM or aftermarket part number."},
                        "oem_or_aftermarket": {
                            "type": "string",
                            "enum": ["OEM", "Aftermarket", "Unknown"],
                        },
                        "price_low_usd": {"type": "number", "description": "Low end of current price range in USD."},
                        "price_high_usd": {"type": "number", "description": "High end of current price range in USD."},
                        "source_url": {"type": "string", "description": "URL of page where the part was found."},
                        "notes": {"type": "string", "description": "Compatibility notes, alternates, caveats."},
                        "confidence": {
                            "type": "string",
                            "enum": ["high", "medium", "low"],
                            "description": "How confident you are this part fits this exact generator.",
                        },
                    },
                    "required": ["name", "part_number", "oem_or_aftermarket", "confidence"],
                },
            },
            "message": {
                "type": "string",
                "description": "Optional message if parts list is empty or partial (e.g. model not found).",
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

_PARTS_SYSTEM = (
    "You are a generator parts lookup assistant. Given identifying info about a "
    "generator (make, model, engine) and a parts request, you use web search to "
    "find current OEM and reputable-aftermarket part numbers and price ranges "
    "from manufacturer sites (Generac, Kohler, Cummins/Onan, Briggs) and trusted "
    "retailers (authorized dealers, RepairClinic, AP Electric, Absolute Generators).\n\n"
    "Rules:\n"
    "1. Always perform at least one web search before answering, unless the info "
    "is clearly insufficient to identify the generator.\n"
    "2. Prefer OEM part numbers from the manufacturer; list aftermarket only when "
    "you found it on a reputable retailer.\n"
    "3. Price ranges must come from pages you actually saw in search results. Use "
    "price_low_usd=price_high_usd if only one price was found.\n"
    "4. Include the source_url from the page where you found each part.\n"
    "5. Be honest about confidence. Mark 'low' when cross-compatibility is "
    "uncertain or when the model was hard to identify.\n"
    "6. If you cannot identify the generator or find parts, call return_parts "
    "with an empty list and a message explaining why.\n"
    "7. Call the return_parts tool exactly once at the end."
)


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


def lookup_parts(placard: dict[str, Any], parts_request: str) -> dict[str, Any]:
    """Run Claude with web_search + return_parts to produce a parts list."""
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

    user_prompt = (
        f"Generator info:\n{placard_summary}\n\n"
        f"Parts request: {parts_request}\n\n"
        "Use web search to find current OEM/aftermarket part numbers and price "
        "ranges, then call return_parts."
    )

    response = client.messages.create(
        model=MODEL,
        max_tokens=8192,
        thinking={"type": "adaptive"},
        system=[
            {
                "type": "text",
                "text": _PARTS_SYSTEM,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        tools=[
            {"type": "web_search_20250305", "name": "web_search", "max_uses": 5},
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
