"""
dwellora — Intelligent Bed Recommendation Engine (Phase 14).

Two-stage algorithm:
  Stage 1 — Hard eligibility filter (policy enforcement):
    Removes any bed that violates a hard rule. No recommendation score
    can override this stage.

  Stage 2 — Preference scoring:
    Scores each eligible bed on soft preferences and returns a ranked list.

HARD RULES (any failure = bed removed from candidates):
  1. Building must be active.
  2. Room must be active.
  3. Bed physical status must be 'available'.
  4. Gender eligibility: room gender must match employee gender or be 'mixed'.
  5. Building gender policy must match employee gender or be 'mixed'.
  6. No active allocation overlapping the requested date range.
  7. Contract period must overlap requested occupancy period.

PREFERENCE SCORING (configurable weights):
  - worksite_match:   building worksite == employee worksite              (+30)
  - gender_exact:     room gender_eligibility == employee gender (not mixed) (+15)
  - shift_match:      same-shift neighbours in room                      (+20)
  - dept_match:       same-department neighbours                         (+15)
  - budget_match:     rent ≤ employee budget                             (+25)
  - rent_efficiency:  closer to budget → higher score                    (+10)
  - amenity_match:    each matching amenity                               (+5)
  - room_type_pref:   preferred room type                                (+20)

Score is a plain ranking integer (0–140+), not a probability.
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.allocation import Allocation
from app.models.employee import Employee


# --------------------------------------------------------------------------- #
# Weights                                                                      #
# --------------------------------------------------------------------------- #

WEIGHTS = {
    "worksite_match":   30,
    "gender_exact":     15,
    "shift_match":      20,
    "dept_match":       15,
    "budget_match":     25,
    "rent_efficiency":  10,
    "amenity_match":     5,   # per matching amenity
    "room_type_pref":   20,
}


# --------------------------------------------------------------------------- #
# Hard eligibility filter                                                      #
# --------------------------------------------------------------------------- #

def _overlapping_alloc(bed_id: int, check_in: date, check_out: Optional[date]) -> bool:
    """Return True if an active allocation overlaps the requested range."""
    stmt = (
        select(Allocation.id)
        .where(
            Allocation.bed_id == bed_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date < (check_out or date(9999, 12, 31)),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date > check_in,
            ),
        )
    )
    return db.session.execute(stmt).first() is not None


def _gender_eligible(room_gender: str, building_gender: str, employee_gender: str) -> bool:
    """Return True if the employee is gender-eligible for this room."""
    if building_gender not in ("mixed", employee_gender):
        return False
    if room_gender not in ("mixed", employee_gender):
        return False
    return True


def _eligible_beds(
    employee: Employee,
    check_in: date,
    check_out: Optional[date],
    building_id: Optional[int] = None,
    room_type: Optional[str] = None,
    max_budget: Optional[Decimal] = None,
    required_amenities: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Return all beds that pass every hard eligibility rule.
    Each item is a dict with bed, room, floor, building data.
    """
    q = (
        db.session.query(Bed, Room, Floor, Building)
        .join(Room,     Room.id     == Bed.room_id)
        .join(Floor,    Floor.id    == Room.floor_id)
        .join(Building, Building.id == Floor.building_id)
        .filter(
            Building.is_active == True,       # noqa: E712
            Room.status == "active",
            Bed.status  == "available",
        )
    )

    if building_id:
        q = q.filter(Building.id == building_id)
    if room_type:
        q = q.filter(Room.room_type == room_type)
    if max_budget is not None:
        q = q.filter(Room.monthly_rent <= max_budget)
    if required_amenities:
        for a in required_amenities:
            q = q.filter(Room.amenities.ilike(f"%{a}%"))

    candidates = []
    for bed, room, floor, building in q.all():
        # Hard rule: gender policy
        if not _gender_eligible(room.gender_eligibility, building.gender_policy,
                                employee.gender):
            continue
        # Hard rule: contract period overlap with requested stay
        if employee.contract_end_date and check_in > employee.contract_end_date:
            continue
        # Hard rule: no allocation overlap
        if _overlapping_alloc(bed.id, check_in, check_out):
            continue

        amenity_list = (
            [a.strip().lower() for a in room.amenities.split(",") if a.strip()]
            if room.amenities else []
        )
        candidates.append({
            "bed_id":             bed.id,
            "bed_number":         bed.bed_number,
            "room_id":            room.id,
            "room_number":        room.room_number,
            "room_type":          room.room_type,
            "gender_eligibility": room.gender_eligibility,
            "monthly_rent":       room.monthly_rent,
            "amenities":          amenity_list,
            "floor_id":           floor.id,
            "floor_number":       floor.floor_number,
            "floor_name":         floor.floor_name,
            "building_id":        building.id,
            "building_name":      building.building_name,
            "building_worksite":  building.worksite,
            "building_gender":    building.gender_policy,
        })

    return candidates


# --------------------------------------------------------------------------- #
# Preference scoring                                                           #
# --------------------------------------------------------------------------- #

def _score_bed(
    candidate: Dict[str, Any],
    employee: Employee,
    preferred_room_type: Optional[str],
    max_budget: Optional[Decimal],
    required_amenities: Optional[List[str]],
) -> Dict[str, Any]:
    """
    Score one eligible candidate.
    Returns the candidate dict enriched with score + matched_preferences + explanation.
    """
    score    = 0
    matched  = []
    tradeoffs = []

    # Worksite match
    if employee.worksite and candidate["building_worksite"]:
        if employee.worksite.lower() == candidate["building_worksite"].lower():
            score += WEIGHTS["worksite_match"]
            matched.append("worksite match")
        else:
            tradeoffs.append("different worksite")

    # Gender exact (not mixed)
    if candidate["gender_eligibility"] == employee.gender:
        score += WEIGHTS["gender_exact"]
        matched.append("gender-specific room")

    # Room type preference
    if preferred_room_type and candidate["room_type"] == preferred_room_type:
        score += WEIGHTS["room_type_pref"]
        matched.append(f"preferred room type ({preferred_room_type})")
    elif preferred_room_type:
        tradeoffs.append(f"room type is {candidate['room_type']} not {preferred_room_type}")

    # Budget fit
    rent = candidate["monthly_rent"]
    if max_budget is not None:
        if rent <= max_budget:
            score += WEIGHTS["budget_match"]
            matched.append("within budget")
            # Rent efficiency: closer to budget = higher sub-score
            diff_ratio = float(max_budget - rent) / float(max_budget) if float(max_budget) > 0 else 0
            efficiency = int(WEIGHTS["rent_efficiency"] * (1 - diff_ratio))
            score += efficiency
        else:
            tradeoffs.append("exceeds budget")

    # Amenity matches
    if required_amenities:
        for amenity in required_amenities:
            if amenity.lower() in candidate["amenities"]:
                score += WEIGHTS["amenity_match"]
                matched.append(f"{amenity} amenity")
            else:
                tradeoffs.append(f"missing {amenity}")

    # Shift compatibility — count same-shift residents in room
    if employee.shift_timing:
        same_shift = _count_same_attribute_in_room(
            candidate["room_id"], "shift_timing", employee.shift_timing
        )
        if same_shift > 0:
            score += min(WEIGHTS["shift_match"], same_shift * 5)
            matched.append(f"{same_shift} same-shift neighbours")

    # Department match
    if employee.department:
        same_dept = _count_same_attribute_in_room(
            candidate["room_id"], "department", employee.department
        )
        if same_dept > 0:
            score += min(WEIGHTS["dept_match"], same_dept * 5)
            matched.append(f"{same_dept} same-department neighbours")

    # Build explanation
    explanation_parts = []
    if matched:
        explanation_parts.append(
            f"Bed {candidate['bed_number']} in Room {candidate['room_number']} "
            f"({candidate['building_name']}) is recommended because it satisfies: "
            + ", ".join(matched) + "."
        )
    if tradeoffs:
        explanation_parts.append("Trade-offs: " + ", ".join(tradeoffs) + ".")

    return {
        **candidate,
        "monthly_rent":          str(rent),
        "score":                 score,
        "matched_preferences":   matched,
        "tradeoffs":             tradeoffs,
        "explanation":           " ".join(explanation_parts) or
                                 f"Bed {candidate['bed_number']} meets basic eligibility requirements.",
    }


def _count_same_attribute_in_room(room_id: int, attr: str, value: str) -> int:
    """Count current residents in a room who share a given Employee attribute."""
    today = date.today()
    rows = (
        db.session.query(Employee)
        .join(Allocation, Allocation.employee_id == Employee.id)
        .join(Bed,        Bed.id == Allocation.bed_id)
        .filter(
            Bed.room_id == room_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date <= today,
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= today,
            ),
        )
        .all()
    )
    return sum(1 for e in rows if getattr(e, attr, None) == value)


# --------------------------------------------------------------------------- #
# Public API                                                                   #
# --------------------------------------------------------------------------- #

def recommend_beds(
    employee_id: int,
    check_in: date,
    check_out: Optional[date] = None,
    preferred_building_id: Optional[int] = None,
    preferred_room_type: Optional[str] = None,
    max_budget: Optional[Decimal] = None,
    required_amenities: Optional[List[str]] = None,
    top_n: int = 5,
) -> Dict[str, Any]:
    """
    Return up to *top_n* recommended beds for an employee.

    Returns:
      {
        employee_id, check_in, check_out,
        recommendations: [{...scored candidate...}],
        total_eligible: int,
        hard_rules_applied: [str],
      }
    """
    employee = db.session.get(Employee, employee_id)
    if employee is None:
        raise ValueError(f"Employee {employee_id} not found.")

    if check_out and check_out <= check_in:
        raise ValueError("check_out must be after check_in.")

    # Stage 1: hard filter
    candidates = _eligible_beds(
        employee=employee,
        check_in=check_in,
        check_out=check_out,
        building_id=preferred_building_id,
        room_type=preferred_room_type,
        max_budget=max_budget,
        required_amenities=required_amenities,
    )

    total_eligible = len(candidates)

    if not candidates:
        return {
            "employee_id":    employee_id,
            "check_in":       str(check_in),
            "check_out":      str(check_out) if check_out else None,
            "recommendations": [],
            "total_eligible": 0,
            "hard_rules_applied": [
                "building active", "room active", "bed available",
                "gender eligibility", "no allocation overlap", "contract validity",
            ],
            "message": "No eligible beds found after applying hard eligibility rules.",
        }

    # Stage 2: score and rank
    scored = [
        _score_bed(c, employee, preferred_room_type, max_budget, required_amenities)
        for c in candidates
    ]
    scored.sort(key=lambda x: x["score"], reverse=True)

    return {
        "employee_id":       employee_id,
        "employee_name":     employee.full_name,
        "check_in":          str(check_in),
        "check_out":         str(check_out) if check_out else None,
        "recommendations":   scored[:top_n],
        "total_eligible":    total_eligible,
        "hard_rules_applied": [
            "building active", "room active", "bed available",
            "gender eligibility", "no allocation overlap", "contract validity",
        ],
    }


# --------------------------------------------------------------------------- #
# Groq-enhanced explanation                                                    #
# --------------------------------------------------------------------------- #

def enhance_explanation_with_ai(
    recommendation: Dict[str, Any],
    employee: Employee,
) -> str:
    """
    Use Groq to generate a natural-language explanation for the top recommendation.
    Falls back to the rule-based explanation if the API is unavailable.
    """
    api_key = os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        return recommendation.get("explanation", "")

    try:
        from groq import Groq
        from flask import current_app

        model  = current_app.config.get("GROQ_MODEL", "llama3-8b-8192")
        client = Groq(api_key=api_key)

        prompt = f"""You are an accommodation advisor. Write one concise paragraph (2-3 sentences)
explaining why this bed is a good fit for the employee. Be specific and use the data provided.
Do not add fictional information.

Employee: {employee.full_name}, Department: {employee.department or 'N/A'},
Gender: {employee.gender}, Worksite: {employee.worksite or 'N/A'},
Shift: {employee.shift_timing or 'N/A'}

Recommended bed:
  Building: {recommendation['building_name']} (Worksite: {recommendation['building_worksite']})
  Room: {recommendation['room_number']} ({recommendation['room_type']})
  Bed: {recommendation['bed_number']}
  Rent: {recommendation['monthly_rent']}/month
  Amenities: {', '.join(recommendation['amenities']) or 'None listed'}
  Gender eligibility: {recommendation['gender_eligibility']}
  Score: {recommendation['score']}
  Matched preferences: {', '.join(recommendation['matched_preferences']) or 'Basic eligibility'}
  Trade-offs: {', '.join(recommendation['tradeoffs']) or 'None'}"""

        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=200,
        )
        return response.choices[0].message.content.strip()
    except Exception:
        return recommendation.get("explanation", "")
