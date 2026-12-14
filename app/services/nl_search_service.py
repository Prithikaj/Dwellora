"""
dwellora — Natural-language accommodation search (Phase 15).

Pipeline:
  1. Receive user query string.
  2. Use Groq to extract structured filters (gracefully degrades to
     keyword-based extraction when API is unavailable).
  3. Validate extracted parameters.
  4. Call the existing search_service.search_vacant_beds().
  5. Return results with a natural-language summary.

Group requirement:
  When n > 1 (several employees from same department/shift) the service
  checks whether at least n beds are available and groups them by room.

SECURITY: The LLM is never given access to SQL or DB connections.
  It only receives a text query and returns a JSON filter dict.
  All DB work is performed by the existing search service.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from app.services.search_service import search_vacant_beds
from app.models.building import Building
from app.extensions import db


# --------------------------------------------------------------------------- #
# Keyword-based fallback extractor                                            #
# --------------------------------------------------------------------------- #

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}
_ROOM_TYPES = {"single", "double", "triple", "quad", "dormitory"}
_GENDERS    = ["female", "male", "mixed"]   # longest/most-specific first
_SHIFTS     = {"morning", "afternoon", "night", "rotating"}


def _keyword_extract(query: str) -> Dict[str, Any]:
    """
    Rule-based extraction — no AI dependency.
    Returns a partial filter dict (missing keys = no filter applied).
    """
    q   = query.lower()
    out: Dict[str, Any] = {}

    # --- Number of beds needed ---
    m = re.search(r'\b(\d+)\s*(bed|employee|person|people|staff|resident)', q)
    if m:
        out["count"] = int(m.group(1))

    # --- Room type ---
    for rt in _ROOM_TYPES:
        if rt in q or (rt == "double" and "double" in q) or \
           (rt == "single" and "single" in q):
            out["room_type"] = rt
            break
    # "sharing" → double
    if "sharing" in q and "room_type" not in out:
        out["room_type"] = "double"

    # --- Budget (require explicit currency symbol, limit preposition, or rate suffix) ---
    m = re.search(
        r'(?:(?:₹|\$|rs\.?|inr|usd)\s*(\d[\d,]*)|'
        r'(?:under|below|max|maximum|budget|less than|at most|up to|upto)\s*[₹$]?\s*(\d[\d,]*)|'
        r'(\d[\d,]*)\s*(?:per month|/month|/mo|monthly|a month|pm)\b)',
        q,
    )
    if m:
        raw = next((g for g in m.groups() if g), "").replace(",", "")
        try:
            out["max_rent"] = Decimal(raw)
        except InvalidOperation:
            pass

    # --- Gender ---
    for g in _GENDERS:
        # Use word-boundary check to avoid 'male' matching inside 'female'
        if re.search(rf'\b{g}\b', q):
            out["gender_eligibility"] = g
            break

    # --- Shift ---
    for s in _SHIFTS:
        if s in q or (s == "night" and "night shift" in q):
            out["shift"] = s
            break

    # --- Building name (look for known buildings or "Building <X>") ---
    buildings = Building.query.filter_by(is_active=True).all()
    for b in buildings:
        if b.building_name.lower() in q or \
           (b.worksite and b.worksite.lower() in q):
            out["building_id"]   = b.id
            out["building_name"] = b.building_name
            break
    if "building_name" not in out:
        bm = re.search(r'\b(?:building|block)\s+([a-z0-9]+)\b', q)
        if bm:
            token = bm.group(1)
            for b in buildings:
                if b.building_name.lower().endswith(f" {token}") or b.building_name.lower() == token:
                    out["building_id"]   = b.id
                    out["building_name"] = b.building_name
                    break
            if "building_name" not in out:
                out["building_name"] = f"Building {token.upper()}"

    # --- Team / Department hints ---
    if "same team" in q or "same department" in q:
        out["department"] = "Same team / co-located"
    else:
        dm = re.search(r'\b(?:from|in)\s+([a-z]+)\s+(?:department|team)\b', q)
        if dm:
            out["department"] = dm.group(1).capitalize()

    # --- Check-in date ---
    # "next 30 days" / "next N days"
    m = re.search(r'next\s+(\d+)\s+day', q)
    if m:
        out["check_in"]  = date.today()
        out["check_out"] = date.today() + timedelta(days=int(m.group(1)))

    # "from January 1" / "from Jan 1"
    if "check_in" not in out:
        for month_str, month_num in _MONTHS.items():
            pattern = rf'from\s+{month_str}\s+(\d{{1,2}})'
            m = re.search(pattern, q)
            if m:
                day = int(m.group(1))
                yr  = date.today().year
                try:
                    candidate = date(yr, month_num, day)
                    if candidate < date.today():
                        candidate = date(yr + 1, month_num, day)
                    out["check_in"] = candidate
                except ValueError:
                    pass
                break

    # --- Amenities ---
    amenities = []
    for amenity in ("wifi", "ac", "gym", "locker", "parking", "laundry",
                    "kitchen", "tv", "heater", "balcony"):
        if amenity in q:
            amenities.append(amenity)
    if amenities:
        out["amenities"] = amenities

    # --- Worksite ---
    m = re.search(r'(?:near|at|worksite)\s+([\w\s]+?)(?:\s|$|,|\.)', q)
    if m:
        out["worksite"] = m.group(1).strip()

    return out


# --------------------------------------------------------------------------- #
# Groq-enhanced extractor                                                     #
# --------------------------------------------------------------------------- #

_EXTRACT_SCHEMA = """\
{
  "check_in": "YYYY-MM-DD or null",
  "check_out": "YYYY-MM-DD or null",
  "building_name": "string or null",
  "room_type": "single|double|triple|quad|dormitory or null",
  "gender_eligibility": "male|female|mixed or null",
  "max_rent": number or null,
  "amenities": ["list", "of", "strings"] or null,
  "worksite": "string or null",
  "shift": "morning|afternoon|night|rotating or null",
  "count": integer (number of beds/employees needed) or null,
  "department": "string or null"
}"""


def _groq_extract(query: str) -> Dict[str, Any]:
    """
    Use Groq to extract structured filters from a natural-language query.
    Returns a dict matching _EXTRACT_SCHEMA, or raises to trigger fallback.
    """
    api_key = os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        raise RuntimeError("No GROQ_API_KEY")

    from groq import Groq
    from flask import current_app

    client = Groq(api_key=api_key)
    model  = current_app.config.get("GROQ_MODEL", "llama3-8b-8192")
    today  = date.today().isoformat()

    prompt = f"""You are a parameter extractor for an accommodation search system.
Today's date is {today}.
Extract search parameters from the query below and respond with ONLY valid JSON.
No markdown. No explanation. Just the JSON object.

Schema:
{_EXTRACT_SCHEMA}

Rules:
- If a value is not mentioned, use null.
- For relative dates like "next 30 days", compute from today ({today}).
- For "double-sharing" use room_type "double".
- Budget numbers: extract the numeric value only (remove currency symbols).
- Never generate or suggest SQL.

Query: {query}"""

    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=400,
    )
    raw = response.choices[0].message.content.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw)


# --------------------------------------------------------------------------- #
# Parameter validation and normalisation                                      #
# --------------------------------------------------------------------------- #

def _validate_and_normalise(params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """
    Validate extracted parameters.
    Returns (clean_params, list_of_warnings).
    """
    clean    = {}
    warnings = []
    today    = date.today()

    # check_in
    ci = params.get("check_in")
    if ci:
        if isinstance(ci, str):
            try:
                ci = date.fromisoformat(ci)
            except ValueError:
                warnings.append(f"Could not parse check_in date '{ci}'. Ignoring.")
                ci = None
        if ci and ci < today:
            warnings.append(f"check_in date {ci} is in the past. Using today instead.")
            ci = today
    clean["check_in"] = ci or today

    # check_out
    co = params.get("check_out")
    if co:
        if isinstance(co, str):
            try:
                co = date.fromisoformat(co)
            except ValueError:
                warnings.append(f"Could not parse check_out date '{co}'. Ignoring.")
                co = None
        if co and co <= clean["check_in"]:
            warnings.append("check_out must be after check_in. Ignoring check_out.")
            co = None
    clean["check_out"] = co

    # building
    if params.get("building_id"):
        clean["building_id"] = int(params["building_id"])
    elif params.get("building_name"):
        b = Building.query.filter(
            Building.building_name.ilike(f"%{params['building_name']}%"),
            Building.is_active == True,            # noqa: E712
        ).first()
        if b:
            clean["building_id"] = b.id
        else:
            warnings.append(f"Building '{params['building_name']}' not found.")

    # room_type
    rt = params.get("room_type")
    if rt and rt in {"single", "double", "triple", "quad", "dormitory"}:
        clean["room_type"] = rt
    elif rt:
        warnings.append(f"Unknown room_type '{rt}'. Ignoring.")

    # gender
    g = params.get("gender_eligibility")
    if g and g in {"male", "female", "mixed"}:
        clean["gender_eligibility"] = g
    elif g:
        warnings.append(f"Unknown gender_eligibility '{g}'. Ignoring.")

    # max_rent
    mr = params.get("max_rent")
    if mr is not None:
        try:
            clean["max_rent"] = Decimal(str(mr))
        except (InvalidOperation, ValueError):
            warnings.append(f"Invalid max_rent '{mr}'. Ignoring.")

    # amenities
    amenities = params.get("amenities")
    if amenities and isinstance(amenities, list):
        clean["amenities"] = [str(a).lower().strip() for a in amenities if a]

    # worksite
    if params.get("worksite"):
        clean["worksite"] = str(params["worksite"])

    # count (number of beds needed for group requirement)
    count = params.get("count")
    if count:
        try:
            clean["count"] = max(1, int(count))
        except (ValueError, TypeError):
            pass

    # department / shift (informational — passed to response)
    if params.get("department"):
        clean["department"] = str(params["department"])
    if params.get("shift"):
        clean["shift"] = str(params["shift"])

    return clean, warnings


# --------------------------------------------------------------------------- #
# Natural-language summary generator                                          #
# --------------------------------------------------------------------------- #

def _summarise(query: str, params: Dict[str, Any],
               results: List[Dict], meta: Dict,
               warnings: List[str],
               group_summary: Optional[Dict]) -> str:
    """Build a human-readable summary of search results."""
    parts = []

    total = meta.get("total", 0)
    count = params.get("count", 1)

    if total == 0:
        parts.append(f"No available beds were found matching your query.")
        if warnings:
            parts.append("Note: " + "; ".join(warnings) + ".")
        return " ".join(parts)

    ci = params.get("check_in")
    co = params.get("check_out")
    date_str = ""
    if ci:
        date_str = f" from {ci}"
    if co:
        date_str += f" to {co}"

    parts.append(f"Found {total} available bed{'s' if total != 1 else ''}{date_str}.")

    if params.get("building_id"):
        b = db.session.get(Building, params["building_id"])
        if b:
            parts.append(f"Building: {b.building_name}.")

    if params.get("room_type"):
        parts.append(f"Room type: {params['room_type']}.")

    if params.get("max_rent"):
        parts.append(f"Within budget: {params['max_rent']}/month.")

    if group_summary:
        if group_summary["satisfied"]:
            parts.append(
                f"Group requirement satisfied: {count} beds available across "
                f"{group_summary['room_count']} room(s)."
            )
        else:
            parts.append(
                f"Group requirement NOT fully satisfied: only {total} bed(s) available "
                f"but {count} are needed."
            )

    if results:
        top = results[0]
        parts.append(
            f"Best match: Bed {top['bed_number']}, Room {top['room_number']} "
            f"in {top['building_name']} ({top['floor_name'] or 'Floor ' + str(top['floor_number'])}) "
            f"at {top['monthly_rent']}/month."
        )

    if warnings:
        parts.append("Note: " + "; ".join(warnings) + ".")

    return " ".join(parts)


# --------------------------------------------------------------------------- #
# Group requirement check                                                     #
# --------------------------------------------------------------------------- #

def _check_group(results: List[Dict], count: int) -> Dict[str, Any]:
    """
    Check if the group requirement (count beds) can be satisfied.
    Groups beds by room to find rooms that have enough consecutive beds.
    """
    if count <= 1:
        return {"satisfied": True, "room_count": len(results), "beds_available": len(results)}

    # Count beds per room
    rooms: Dict[int, List] = {}
    for bed in results:
        rid = bed["room_id"]
        rooms.setdefault(rid, []).append(bed)

    # Rooms that individually have enough beds
    suitable_rooms = {rid: beds for rid, beds in rooms.items() if len(beds) >= count}

    # Also check: total beds across all rooms
    total_available = len(results)

    return {
        "satisfied":        total_available >= count,
        "room_count":       len(rooms),
        "beds_available":   total_available,
        "single_room_fit":  len(suitable_rooms) > 0,
        "suitable_rooms":   len(suitable_rooms),
    }


# --------------------------------------------------------------------------- #
# Main entry point                                                            #
# --------------------------------------------------------------------------- #

def natural_language_search(
    query: str,
    page: int = 1,
    per_page: int = 20,
) -> Dict[str, Any]:
    """
    Execute a natural-language accommodation search.

    Returns:
      {
        query:         original query string,
        extracted:     structured params,
        warnings:      list of validation warnings,
        results:       list of matching beds,
        meta:          pagination meta,
        summary:       natural-language summary string,
        group:         group requirement check (when count > 1),
        ai_used:       bool,
      }
    """
    if not query or len(query.strip()) < 3:
        return {
            "query": query, "extracted": {}, "warnings": ["Query too short."],
            "results": [], "meta": {}, "summary": "Please enter a more descriptive query.",
            "group": None, "ai_used": False,
        }

    # Stage 1: extract parameters
    ai_used   = False
    raw_params: Dict[str, Any] = {}

    try:
        raw_params = _groq_extract(query)
        ai_used    = True
    except Exception:
        raw_params = _keyword_extract(query)

    # Stage 2: validate
    params, warnings = _validate_and_normalise(raw_params)

    # Stage 3: search
    try:
        results, meta = search_vacant_beds(
            check_in           = params["check_in"],
            check_out          = params.get("check_out"),
            building_id        = params.get("building_id"),
            room_type          = params.get("room_type"),
            gender_eligibility = params.get("gender_eligibility"),
            amenities          = params.get("amenities"),
            max_rent           = params.get("max_rent"),
            worksite           = params.get("worksite"),
            page               = page,
            per_page           = per_page,
            sort_by            = "monthly_rent",
            sort_dir           = "asc",
        )
    except ValueError as e:
        warnings.append(str(e))
        results, meta = [], {"total": 0, "page": 1, "per_page": per_page,
                              "pages": 0, "has_next": False, "has_prev": False}

    # Stage 4: group requirement
    count        = params.get("count", 1)
    group_data   = _check_group(results, count) if count > 1 else None

    # Stage 5: summarise
    # Fetch ALL results (up to 500) to count total for group check
    if count > 1 and meta.get("total", 0) > per_page:
        try:
            all_results, _ = search_vacant_beds(
                check_in           = params["check_in"],
                check_out          = params.get("check_out"),
                building_id        = params.get("building_id"),
                room_type          = params.get("room_type"),
                gender_eligibility = params.get("gender_eligibility"),
                amenities          = params.get("amenities"),
                max_rent           = params.get("max_rent"),
                worksite           = params.get("worksite"),
                page               = 1,
                per_page           = 500,
            )
            group_data = _check_group(all_results, count)
        except Exception:
            pass

    summary = _summarise(query, params, results, meta, warnings, group_data)

    return {
        "query":     query,
        "extracted": {k: str(v) if isinstance(v, (date, Decimal)) else v
                      for k, v in params.items()},
        "warnings":  warnings,
        "results":   results,
        "meta":      meta,
        "summary":   summary,
        "group":     group_data,
        "ai_used":   ai_used,
    }
