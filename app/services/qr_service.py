"""
dwellora — Room QR code service (Phase 18).

Each room gets a signed URL token stored in the DB.
The token is a URL-safe HMAC signature — not just the room ID —
so the browser cannot forge a room reference.

QR URL format:  /maintenance/room?token=<signed_token>

Security:
  - Token is signed with app SECRET_KEY (itsdangerous).
  - Login is still required after scanning.
  - Room ID is extracted only after signature verification.
  - Resident must have an active allocation in that room.
"""

from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from typing import Optional

import qrcode
import qrcode.image.svg
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from flask import current_app, url_for

_QR_SALT     = "dwellora-room-qr"
_QR_MAX_AGE  = 365 * 24 * 3600   # 1 year (regenerate annually)


# --------------------------------------------------------------------------- #
# Token helpers                                                               #
# --------------------------------------------------------------------------- #

def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"])


def generate_room_token(room_id: int) -> str:
    """Return a signed, URL-safe token encoding the room_id."""
    s = _serializer()
    return s.dumps({"room_id": room_id}, salt=_QR_SALT)


def verify_room_token(token: str) -> Optional[int]:
    """
    Verify token and return room_id, or None if invalid/expired.
    """
    s = _serializer()
    try:
        data = s.loads(token, salt=_QR_SALT, max_age=_QR_MAX_AGE)
        return int(data["room_id"])
    except (BadSignature, SignatureExpired, KeyError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# QR code generation                                                          #
# --------------------------------------------------------------------------- #

def generate_qr_png_bytes(room_id: int) -> bytes:
    """Return PNG bytes for the room QR code."""
    token = generate_room_token(room_id)
    # Build absolute URL — works without request context via SERVER_NAME if set,
    # otherwise falls back to a relative path.
    try:
        url = url_for("maintenance.resident_raise_qr", token=token, _external=True)
    except RuntimeError:
        url = f"/maintenance/room?token={token}"

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def generate_qr_svg_bytes(room_id: int) -> bytes:
    """Return SVG bytes for the room QR code (for printing)."""
    token  = generate_room_token(room_id)
    try:
        url = url_for("maintenance.resident_raise_qr", token=token, _external=True)
    except RuntimeError:
        url = f"/maintenance/room?token={token}"

    factory = qrcode.image.svg.SvgPathImage
    qr = qrcode.make(url, image_factory=factory)
    buf = io.BytesIO()
    qr.save(buf)
    return buf.getvalue()
