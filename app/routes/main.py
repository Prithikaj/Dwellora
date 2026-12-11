"""
dwellora — Main / landing page blueprint.
"""

from flask import Blueprint, render_template

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def index():
    """Render the dwellora welcome / landing page."""
    return render_template("main/index.html")
