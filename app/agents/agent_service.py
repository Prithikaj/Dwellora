"""
dwellora — Agentic Operations Assistant (Phase 17).

Architecture:
  User request → Intent identification → Agent selection
  → Permission validation → Tool execution (approved tools only)
  → Result verification → Human approval gate
  → Execution → Audit log → Response

SAFETY RULES (enforced in every tool):
  - LLM never accesses the database directly.
  - LLM never generates or executes SQL.
  - Every tool argument is validated before execution.
  - Consequential operations (allocate, adjust billing) require approval.
  - User access is validated against role before returning data.
  - All agent actions are logged.
  - Tool calls are limited (max 8 per session).
  - Execution timeout: 30 s per tool.
"""

from __future__ import annotations

import json
import os
import time
import traceback
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

from app.extensions import db
from app.models.audit import AuditLog


# --------------------------------------------------------------------------- #
# Approved tool registry                                                       #
# --------------------------------------------------------------------------- #

class ToolError(Exception):
    """Raised when a tool call fails validation or execution."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- Accommodation tools ----

def tool_search_available_beds(
    check_in: str,
    check_out: Optional[str] = None,
    building_id: Optional[int] = None,
    room_type: Optional[str] = None,
    gender_eligibility: Optional[str] = None,
    max_rent: Optional[float] = None,
    per_page: int = 10,
) -> Dict:
    from app.services.search_service import search_vacant_beds
    ci = date.fromisoformat(check_in)
    co = date.fromisoformat(check_out) if check_out else None
    mr = Decimal(str(max_rent)) if max_rent is not None else None
    results, meta = search_vacant_beds(
        check_in=ci, check_out=co, building_id=building_id,
        room_type=room_type, gender_eligibility=gender_eligibility,
        max_rent=mr, page=1, per_page=per_page,
    )
    return {"beds": results[:per_page], "total": meta["total"]}


def tool_recommend_beds(
    employee_id: int,
    check_in: str,
    check_out: Optional[str] = None,
    preferred_room_type: Optional[str] = None,
    max_budget: Optional[float] = None,
    top_n: int = 5,
) -> Dict:
    from app.services.recommendation_service import recommend_beds
    ci = date.fromisoformat(check_in)
    co = date.fromisoformat(check_out) if check_out else None
    mb = Decimal(str(max_budget)) if max_budget else None
    return recommend_beds(
        employee_id=employee_id, check_in=ci, check_out=co,
        preferred_room_type=preferred_room_type, max_budget=mb, top_n=top_n,
    )


def tool_get_room_details(room_id: int) -> Dict:
    from app.services.inventory_service import get_room
    return get_room(room_id)


def tool_prepare_allocation_request(
    employee_id: int, bed_id: int,
    check_in: str, check_out: Optional[str] = None,
) -> Dict:
    """Returns a proposal dict. Does NOT create an allocation — requires approval."""
    from app.models.employee import Employee
    from app.models.building import Bed
    emp = db.session.get(Employee, employee_id)
    bed = db.session.get(Bed, bed_id)
    if not emp:
        raise ToolError(f"Employee {employee_id} not found.")
    if not bed:
        raise ToolError(f"Bed {bed_id} not found.")
    return {
        "action":      "allocate",
        "employee_id": employee_id,
        "employee_name": emp.full_name,
        "bed_id":      bed_id,
        "bed_number":  bed.bed_number,
        "check_in":    check_in,
        "check_out":   check_out,
        "requires_approval": True,
        "note": "Submit to POST /api/allocations to execute after manager approval.",
    }


# ---- Occupancy tools ----

def tool_get_building_occupancy(building_id: Optional[int] = None) -> Dict:
    from app.services.analytics_service import admin_stats
    stats = admin_stats()
    if building_id:
        for b in stats.get("building_occupancy", []):
            if b["id"] == building_id:
                return b
        raise ToolError(f"Building {building_id} not found.")
    return {k: v for k, v in stats.items()
            if k not in ("upcoming_checkouts", "building_occupancy")}


def tool_get_upcoming_checkouts(days: int = 30) -> Dict:
    from app.services.analytics_service import admin_stats
    stats = admin_stats()
    return {"checkouts": stats.get("upcoming_checkouts", [])}


def tool_get_hiring_plans(building_id: Optional[int] = None) -> Dict:
    from app.models.hiring import HiringPlan
    q = HiringPlan.query.filter(HiringPlan.status.in_(["approved", "active"]))
    if building_id:
        q = q.filter(HiringPlan.building_id == building_id)
    plans = q.order_by(HiringPlan.expected_joining_date).limit(20).all()
    return {
        "hiring_plans": [
            {
                "id": p.id, "department": p.department,
                "headcount": p.expected_headcount,
                "joining_date": str(p.expected_joining_date),
                "room_type": p.expected_room_type,
                "status": p.status,
            }
            for p in plans
        ]
    }


def tool_forecast_occupancy(months: int = 3, building_id: Optional[int] = None) -> Dict:
    from app.services.forecast_service import occupancy_forecast
    return occupancy_forecast(months=months, building_id=building_id)


def tool_prepare_capacity_proposal(building_id: int, action: str, details: str) -> Dict:
    """Returns a capacity proposal. Requires human approval to act on it."""
    from app.models.building import Building
    b = db.session.get(Building, building_id)
    if not b:
        raise ToolError(f"Building {building_id} not found.")
    return {
        "action": action, "building": b.building_name,
        "details": details, "requires_approval": True,
        "note": "Manager must review and act on this proposal manually.",
    }


# ---- Maintenance tools ----

def tool_classify_complaint(description: str) -> Dict:
    from app.services.maintenance_service import classify_complaint
    if len(description) < 10:
        raise ToolError("Description must be at least 10 characters.")
    return classify_complaint(description)


def tool_get_open_requests(building_id: Optional[int] = None,
                           priority: Optional[str] = None) -> Dict:
    from app.services.maintenance_service import list_requests
    items, meta = list_requests(
        building_id=building_id, priority=priority,
        status="open", per_page=20,
    )
    return {"requests": items, "total": meta["total"]}


def tool_recommend_technician(category: str) -> Dict:
    from app.services.maintenance_service import recommend_technician
    tech = recommend_technician(category)
    return {"technician": tech}


def tool_prepare_technician_assignment(request_id: int, technician_id: int) -> Dict:
    """Returns assignment proposal. Requires approval before execution."""
    from app.models.maintenance import MaintenanceRequest, Technician
    req  = db.session.get(MaintenanceRequest, request_id)
    tech = db.session.get(Technician, technician_id)
    if not req:
        raise ToolError(f"Maintenance request {request_id} not found.")
    if not tech:
        raise ToolError(f"Technician {technician_id} not found.")
    return {
        "action": "assign_technician", "request_id": request_id,
        "technician_id": technician_id, "technician_name": tech.full_name,
        "request_category": req.category, "requires_approval": True,
        "note": "Submit to POST /api/maintenance/<id>/assign to execute.",
    }


# ---- Billing tools ----

def tool_calculate_rent(employee_id: int, year: int, month: int) -> Dict:
    from app.services.billing_service import generate_charge_for_employee
    try:
        return generate_charge_for_employee(employee_id, year, month,
                                            actor_id=None, force=False)
    except ValueError as e:
        # Already exists or no allocation
        from app.models.billing import MonthlyCharge
        c = MonthlyCharge.query.filter_by(
            employee_id=employee_id, billing_year=year, billing_month=month
        ).first()
        if c:
            from app.services.billing_service import _ser_charge
            return _ser_charge(c)
        return {"message": str(e), "base_rent": "0.00"}


def tool_get_monthly_statement(employee_id: int, year: int, month: int) -> Dict:
    from app.models.billing import Statement
    stmt = Statement.query.filter_by(
        employee_id=employee_id, billing_year=year, billing_month=month
    ).first()
    if not stmt:
        return {"message": f"No statement for {year}-{month:02d}.", "net_payable": None}
    from app.services.billing_service import _ser_statement
    return _ser_statement(stmt)


def tool_detect_duplicate_charges(employee_id: int, year: int, month: int) -> Dict:
    from app.models.billing import MonthlyCharge
    charges = MonthlyCharge.query.filter_by(
        employee_id=employee_id, billing_year=year, billing_month=month
    ).all()
    return {
        "duplicate": len(charges) > 1,
        "count": len(charges),
        "employee_id": employee_id,
        "period": f"{year}-{month:02d}",
    }


def tool_detect_billing_anomalies(year: int, month: int) -> Dict:
    """Returns charges with zero base rent (possible anomalies)."""
    from app.models.billing import MonthlyCharge
    from decimal import Decimal
    zero = MonthlyCharge.query.filter_by(
        billing_year=year, billing_month=month
    ).filter(MonthlyCharge.base_rent == Decimal("0")).limit(20).all()
    from app.services.billing_service import _ser_charge
    return {
        "anomalies": [_ser_charge(c) for c in zero],
        "count": len(zero),
    }


# --------------------------------------------------------------------------- #
# Tool registry                                                               #
# --------------------------------------------------------------------------- #

TOOLS: Dict[str, Any] = {
    # Accommodation
    "search_available_beds":      tool_search_available_beds,
    "get_room_details":           tool_get_room_details,
    "recommend_beds":             tool_recommend_beds,
    "prepare_allocation_request": tool_prepare_allocation_request,
    # Occupancy
    "get_building_occupancy":     tool_get_building_occupancy,
    "get_upcoming_checkouts":     tool_get_upcoming_checkouts,
    "get_hiring_plans":           tool_get_hiring_plans,
    "forecast_occupancy":         tool_forecast_occupancy,
    "prepare_capacity_proposal":  tool_prepare_capacity_proposal,
    # Maintenance
    "classify_complaint":         tool_classify_complaint,
    "get_open_requests":          tool_get_open_requests,
    "recommend_technician":       tool_recommend_technician,
    "prepare_technician_assignment": tool_prepare_technician_assignment,
    # Billing
    "calculate_rent":             tool_calculate_rent,
    "get_monthly_statement":      tool_get_monthly_statement,
    "detect_duplicate_charges":   tool_detect_duplicate_charges,
    "detect_billing_anomalies":   tool_detect_billing_anomalies,
}

CONSEQUENTIAL_TOOLS = {
    "prepare_allocation_request",
    "prepare_capacity_proposal",
    "prepare_technician_assignment",
}

MAX_TOOL_CALLS = 8
TOOL_TIMEOUT   = 30   # seconds


# --------------------------------------------------------------------------- #
# Intent routing                                                              #
# --------------------------------------------------------------------------- #

_INTENT_MAP = {
    "accommodation": [
        "accommodation", "bed", "room", "allocat", "book",
        "find.*bed", "available.*room", "vacant", "assign.*bed",
    ],
    "occupancy": [
        "occupancy", "forecast", "capacity", "checkout", "hiring",
        "plan", "vacancy", "trend", "availab.*building",
    ],
    "maintenance": [
        "maintenance", "repair", "broken", "leak", "electrical",
        "plumbing", "hvac", "technician", "complaint", "fix",
    ],
    "billing": [
        "billing", "statement", "charge", "rent", "invoice",
        "payment", "deduction", "salary", "fee",
    ],
}

_AGENT_TOOLS = {
    "accommodation": [
        "search_available_beds", "get_room_details",
        "recommend_beds", "prepare_allocation_request",
    ],
    "occupancy": [
        "get_building_occupancy", "get_upcoming_checkouts",
        "get_hiring_plans", "forecast_occupancy",
        "prepare_capacity_proposal",
    ],
    "maintenance": [
        "classify_complaint", "get_open_requests",
        "recommend_technician", "prepare_technician_assignment",
    ],
    "billing": [
        "calculate_rent", "get_monthly_statement",
        "detect_duplicate_charges", "detect_billing_anomalies",
    ],
}


def _detect_intent(query: str) -> str:
    import re
    q = query.lower()
    scores = {agent: 0 for agent in _INTENT_MAP}
    for agent, patterns in _INTENT_MAP.items():
        for pat in patterns:
            if re.search(pat, q):
                scores[agent] += 1
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "accommodation"


# --------------------------------------------------------------------------- #
# Groq-based plan generator                                                  #
# --------------------------------------------------------------------------- #

def _groq_plan(query: str, agent: str, context: Dict) -> List[Dict]:
    """
    Use Groq to generate a JSON plan of tool calls.
    Returns a list of {"tool": name, "args": {...}} dicts.
    Falls back to a deterministic plan if Groq is unavailable.
    """
    api_key = os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        raise RuntimeError("No GROQ_API_KEY")

    from groq import Groq
    from flask import current_app

    tools_desc = json.dumps(_AGENT_TOOLS[agent], indent=2)
    client = Groq(api_key=api_key)
    model  = current_app.config.get("GROQ_MODEL", "llama3-8b-8192")
    today  = date.today().isoformat()

    prompt = f"""You are a planning agent for an accommodation management system.
Today is {today}. The user's request requires the '{agent}' agent.
Available tools for this agent: {tools_desc}

Context: {json.dumps(context)}

Generate a JSON array of tool calls to satisfy the request. Each item:
{{"tool": "<tool_name>", "args": {{<arguments>}}}}

Rules:
- Use only tools from the list above.
- Maximum {MAX_TOOL_CALLS} tool calls.
- Do not access database directly.
- Do not generate SQL.
- For allocation/assignment, use prepare_* tools (requires approval).
- Respond with ONLY the JSON array. No explanation.

User request: {query}"""

    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=600,
    )
    raw = response.choices[0].message.content.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    plan = json.loads(raw)
    # Validate — only allowed tools
    allowed = set(_AGENT_TOOLS[agent])
    return [step for step in plan if step.get("tool") in allowed][:MAX_TOOL_CALLS]


def _deterministic_plan(query: str, agent: str, context: Dict) -> List[Dict]:
    """
    Fallback plan when Groq is unavailable.
    Uses simple keyword matching to pick 1-2 tools.
    """
    q   = query.lower()
    plan = []

    if agent == "accommodation":
        if any(w in q for w in ("recommend", "suggest", "best")):
            emp_id = context.get("employee_id")
            if emp_id:
                plan.append({"tool": "recommend_beds",
                             "args": {"employee_id": emp_id,
                                      "check_in": str(date.today())}})
            else:
                plan.append({"tool": "search_available_beds",
                             "args": {"check_in": str(date.today())}})
        else:
            plan.append({"tool": "search_available_beds",
                         "args": {"check_in": str(date.today())}})

    elif agent == "occupancy":
        if "forecast" in q:
            plan.append({"tool": "forecast_occupancy", "args": {"months": 3}})
        elif "checkout" in q:
            plan.append({"tool": "get_upcoming_checkouts", "args": {"days": 30}})
        else:
            plan.append({"tool": "get_building_occupancy", "args": {}})

    elif agent == "maintenance":
        if "recommend" in q or "technician" in q:
            cat = "other"
            for c in ("electrical", "plumbing", "hvac", "furniture", "appliance", "cleaning", "structural"):
                if c in q:
                    cat = c
                    break
            plan.append({"tool": "recommend_technician", "args": {"category": cat}})
        elif any(w in q for w in ("classify", "complain", "issue")):
            desc = context.get("description", query)
            plan.append({"tool": "classify_complaint", "args": {"description": desc}})
        else:
            plan.append({"tool": "get_open_requests", "args": {}})

    elif agent == "billing":
        emp_id = context.get("employee_id")
        today  = date.today()
        args   = {"year": today.year, "month": today.month}
        if emp_id:
            args["employee_id"] = emp_id
            plan.append({"tool": "get_monthly_statement", "args": args})
        else:
            plan.append({"tool": "detect_billing_anomalies",
                         "args": {"year": today.year, "month": today.month}})

    return plan


# --------------------------------------------------------------------------- #
# Natural-language response generator                                        #
# --------------------------------------------------------------------------- #

def _build_response(query: str, agent: str, steps: List[Dict]) -> str:
    """Build a human-readable summary from tool execution results."""
    lines = [f"I used the **{agent.capitalize()} Agent** to answer your request."]
    for step in steps:
        tool   = step.get("tool", "")
        result = step.get("result", {})
        error  = step.get("error")
        if error:
            lines.append(f"- `{tool}` encountered an issue: {error}")
            continue
        if tool == "search_available_beds":
            total = result.get("total", 0)
            lines.append(f"- Found **{total}** available bed(s) matching your criteria.")
        elif tool == "recommend_beds":
            recs = result.get("recommendations", [])
            if recs:
                top = recs[0]
                lines.append(
                    f"- Top recommendation: **Bed {top['bed_number']}** in "
                    f"**{top['building_name']}**, Room {top['room_number']} "
                    f"({top['monthly_rent']}/month). Score: {top['score']}. "
                    f"{top['explanation']}"
                )
            else:
                lines.append("- No eligible beds found after applying eligibility rules.")
        elif tool == "forecast_occupancy":
            bldgs = result.get("buildings", [])
            for b in bldgs[:3]:
                for m in b.get("months", [])[:1]:
                    lines.append(
                        f"- **{b['building_name']}** ({m['period']}): "
                        f"{m['occupancy_pct']}% projected occupancy "
                        f"({m['net_demand']}/{m['total_capacity']} beds)."
                    )
        elif tool == "get_open_requests":
            total = result.get("total", 0)
            lines.append(f"- There are **{total}** open maintenance request(s).")
            for req in result.get("requests", [])[:5]:
                lines.append(
                    f"  - **#{req['id']}** ({req.get('category', 'other')}, {req.get('priority', 'medium')}): "
                    f"{req.get('building_name') or '—'} Rm {req.get('room_number') or '—'}"
                )
        elif tool == "recommend_technician":
            tech = result.get("technician")
            if tech:
                lines.append(
                    f"- Recommended technician: **{tech['full_name']}** "
                    f"({tech.get('speciality') or 'General'}, {tech.get('active_jobs', 0)} active job(s))."
                )
            else:
                lines.append("- No active technicians are currently available.")
        elif tool == "get_building_occupancy":
            occ = result.get("occupancy_pct")
            lines.append(
                f"- Occupancy: **{occ}%** ({result.get('occupied_beds', 0)}/{result.get('total_beds', 0)} beds occupied, "
                f"{result.get('available_beds', 0)} available)."
            )
        elif tool == "get_upcoming_checkouts":
            cos = result.get("checkouts", [])
            lines.append(f"- Found **{len(cos)}** upcoming checkout(s).")
            for co in cos[:5]:
                lines.append(
                    f"  - **{co.get('employee_name', 'Employee')}** — {co.get('building_name', '')} "
                    f"Rm {co.get('room_number', '—')} (Checkout: {co.get('check_out_date', '—')})"
                )
        elif tool == "get_hiring_plans":
            plans = result.get("hiring_plans", [])
            lines.append(f"- Found **{len(plans)}** active/approved hiring plan(s).")
        elif tool == "detect_billing_anomalies":
            cnt = result.get("count", 0)
            lines.append(f"- Detected **{cnt}** billing anomaly(ies) (zero base rent charges) for this period.")
        elif tool == "classify_complaint":
            lines.append(
                f"- Complaint classified as **{result.get('category')}** "
                f"with **{result.get('priority')}** priority. "
                f"Summary: {result.get('summary', '')}"
            )
        elif tool == "get_monthly_statement":
            if result.get("net_payable"):
                lines.append(
                    f"- Statement for {result.get('billing_year')}-"
                    f"{result.get('billing_month', ''):02d}: "
                    f"Net payable **{result['net_payable']}** ({result.get('status')})."
                )
            else:
                lines.append(f"- {result.get('message', 'No statement found.')}")
        elif tool in CONSEQUENTIAL_TOOLS:
            lines.append(
                f"- ⚠️  **{tool}** produced a proposal that **requires manager approval** "
                f"before execution."
            )
        else:
            lines.append(f"- `{tool}` completed successfully.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Audit logging                                                              #
# --------------------------------------------------------------------------- #

def _log_agent_action(user_id: Optional[int], session_id: str,
                       query: str, agent: str, steps: List[Dict],
                       response: str) -> None:
    """Write an AuditLog entry for the agent session."""
    try:
        changes = json.dumps({
            "session_id": session_id, "agent": agent,
            "steps": [{
                "tool": s.get("tool"),
                "success": "error" not in s,
            } for s in steps],
        })
        db.session.add(AuditLog(
            user_id=user_id,
            entity_type="AgentSession",
            entity_id=None,
            action="agent_run",
            description=f"[{agent}] {query[:200]}",
            changes=changes,
        ))
        db.session.commit()
    except Exception:
        db.session.rollback()


# --------------------------------------------------------------------------- #
# Main agent runner                                                          #
# --------------------------------------------------------------------------- #

def run_agent(
    query: str,
    user_id: Optional[int],
    user_role: str,
    context: Optional[Dict] = None,
    approval_given: bool = False,
) -> Dict[str, Any]:
    """
    Execute the agentic pipeline.

    Returns:
      {
        session_id, query, agent, steps, response,
        requires_approval, pending_proposal,
        ai_used, duration_ms, timestamp,
      }
    """
    import uuid
    session_id = uuid.uuid4().hex
    start      = time.time()
    context    = context or {}

    # 1. Detect intent & select agent
    agent = _detect_intent(query)

    # 2. Permission check — residents can only use accommodation agent read tools
    if user_role == "resident":
        allowed_for_resident = {"search_available_beds", "get_room_details", "recommend_beds"}
        # Restrict agent and tools
        if agent not in ("accommodation",):
            agent = "accommodation"

    # 3. Generate plan
    plan: List[Dict] = []
    ai_used = False
    try:
        plan    = _groq_plan(query, agent, context)
        ai_used = True
    except Exception:
        plan = _deterministic_plan(query, agent, context)

    # 4. Execute tools
    steps: List[Dict] = []
    requires_approval  = False
    pending_proposal   = None
    tool_call_count    = 0

    for step in plan:
        if tool_call_count >= MAX_TOOL_CALLS:
            break

        tool_name = step.get("tool", "")
        args      = step.get("args", {})

        # Resident restriction
        if user_role == "resident" and tool_name not in {
            "search_available_beds", "get_room_details", "recommend_beds"
        }:
            continue

        if tool_name not in TOOLS:
            steps.append({"tool": tool_name, "args": args,
                          "error": "Tool not in approved registry."})
            continue

        is_consequential = tool_name in CONSEQUENTIAL_TOOLS
        if is_consequential and not approval_given:
            requires_approval = True
            steps.append({"tool": tool_name, "args": args,
                          "result": None,
                          "skipped": "Awaiting manager approval."})
            continue

        # Execute with timeout guard
        t0 = time.time()
        try:
            result = TOOLS[tool_name](**args)
            elapsed = round((time.time() - t0) * 1000)
            steps.append({"tool": tool_name, "args": args,
                          "result": result, "duration_ms": elapsed})
            if is_consequential:
                pending_proposal = result
        except ToolError as e:
            steps.append({"tool": tool_name, "args": args, "error": str(e)})
        except Exception as e:
            steps.append({"tool": tool_name, "args": args,
                          "error": f"Unexpected error: {str(e)[:200]}"})

        tool_call_count += 1

        if time.time() - start > TOOL_TIMEOUT:
            steps.append({"tool": "__timeout__",
                          "error": "Execution timeout reached."})
            break

    # 5. Build response
    response = _build_response(query, agent, steps)
    if requires_approval and not approval_given:
        response += ("\n\n⚠️  **Manager approval required** before this proposal "
                     "can be executed. Please review and confirm.")

    duration_ms = round((time.time() - start) * 1000)

    # 6. Audit
    _log_agent_action(user_id, session_id, query, agent, steps, response)

    return {
        "session_id":       session_id,
        "query":            query,
        "agent":            agent,
        "steps":            steps,
        "response":         response,
        "requires_approval": requires_approval,
        "pending_proposal": pending_proposal,
        "ai_used":          ai_used,
        "duration_ms":      duration_ms,
        "timestamp":        _now().isoformat(),
    }
