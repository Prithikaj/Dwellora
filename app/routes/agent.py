"""
dwellora — Agentic Operations Assistant routes (Phase 17).

POST /api/agent          run agent query
GET  /manager/assistant  AI assistant page (HTML)
GET  /api/agent/history  recent agent sessions from audit log
"""

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user

from app.agents.agent_service import run_agent
from utils.auth import manager_required, resident_required

agent_bp = Blueprint("agent", __name__)


def _ok(data, status=200):
    return jsonify(data), status


def _err(msg, status=400):
    return jsonify({"error": msg}), status


@agent_bp.post("/api/agent")
@resident_required
def api_agent():
    """
    POST /api/agent
    Body: { query, context?, approval_given? }
    """
    body     = request.get_json(silent=True) or {}
    query    = (body.get("query") or "").strip()
    if not query:
        return _err("query is required.", 400)
    if len(query) < 5:
        return _err("query too short.", 400)

    result = run_agent(
        query=query,
        user_id=current_user.id,
        user_role=current_user.role,
        context=body.get("context", {}),
        approval_given=bool(body.get("approval_given", False)),
    )
    return _ok(result)


@agent_bp.get("/manager/assistant")
@manager_required
def assistant_page():
    return render_template("manager/assistant.html")


@agent_bp.get("/api/agent/history")
@manager_required
def api_agent_history():
    """Return recent agent sessions from AuditLog."""
    from app.models.audit import AuditLog
    logs = (
        AuditLog.query
        .filter_by(action="agent_run")
        .order_by(AuditLog.created_at.desc())
        .limit(50)
        .all()
    )
    return _ok({"sessions": [
        {
            "id":          l.id,
            "description": l.description,
            "changes":     l.changes,
            "created_at":  l.created_at.isoformat() if l.created_at else None,
            "user_id":     l.user_id,
        }
        for l in logs
    ]})
