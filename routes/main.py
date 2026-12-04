"""Home page, configuration, projects and generic settings."""

import os

from flask import Blueprint, jsonify, render_template, request

from config import (
    SUPPORTED_LANGUAGES,
    _load_config_file,
    get_config,
    save_config as save_config_file,
)
from project import (
    BASE_BOOK_DIR,
    get_current_project_name,
    set_current_project_name,
    validate_project_name,
)
from storage import get_chapters, get_settings, save_settings
from streaming import get_job, job_response, list_jobs

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    return render_template("index.html", chapters=get_chapters())


@bp.route("/config", methods=["GET"])
def config():
    return render_template(
        "config.html",
        settings=get_config(),
        raw_settings=_load_config_file(),
        languages=SUPPORTED_LANGUAGES,
        book_language=get_settings().get("language", ""),
    )


@bp.route("/save_config", methods=["POST"])
def save_config():
    data = request.json
    if not data:
        return jsonify({"success": False, "error": "No data provided"}), 400
    save_config_file(data)
    return jsonify({"success": True, "message": "Configuration saved."})


def _openai_client(data):
    from openai import OpenAI

    cfg = get_config()["config_list"][0]
    return OpenAI(
        base_url=data.get("base_url") or cfg["base_url"],
        api_key=data.get("api_key") or cfg["api_key"],
    )


@bp.route("/check_connection", methods=["POST"])
def check_connection():
    try:
        _openai_client(request.json or {}).models.list()
        return jsonify({"success": True, "message": "Connection successful! API is reachable."})
    except Exception as e:
        return jsonify({"success": False, "message": f"Connection failed: {e}"})


@bp.route("/api/models", methods=["POST"])
def api_models():
    try:
        models = _openai_client(request.json or {}).models.list()
        return jsonify({"success": True, "models": sorted(m.id for m in models)})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@bp.route("/set_project", methods=["POST"])
def set_project():
    """Switch to a different project (book)."""
    try:
        name = validate_project_name((request.json or {}).get("project", "default"))
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    set_current_project_name(name)
    os.makedirs(os.path.join(BASE_BOOK_DIR, name, "chapters"), exist_ok=True)
    return jsonify({"success": True, "project": name})


@bp.route("/create_project", methods=["POST"])
def create_project():
    """Create a new project (empty book) and switch to it."""
    try:
        name = validate_project_name((request.json or {}).get("project", ""))
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    project_dir = os.path.join(BASE_BOOK_DIR, name)
    if os.path.exists(project_dir):
        return jsonify({"success": False, "error": f"Project '{name}' already exists"}), 400
    os.makedirs(os.path.join(project_dir, "chapters"), exist_ok=True)
    set_current_project_name(name)
    return jsonify({"success": True, "project": name})


@bp.route("/jobs", methods=["GET"])
def jobs():
    """Running and recently finished AI jobs (generations keep running when a tab closes)."""
    return jsonify(list_jobs())


@bp.route("/jobs/<job_id>/stream", methods=["GET"])
def job_stream(job_id):
    """Re-attach to a job's event stream (from event number ?from=N)."""
    job = get_job(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return job_response(job, request.args.get("from", 0, type=int))


@bp.route("/jobs/<job_id>/cancel", methods=["POST"])
def job_cancel(job_id):
    job = get_job(job_id)
    if not job:
        return jsonify({"success": False, "error": "Job not found"}), 404
    job.cancel_requested = True
    return jsonify({"success": True})


@bp.route("/save_setting", methods=["POST"])
def save_setting():
    """Save one value in the current book's settings.json (e.g. "language")."""
    data = request.json or {}
    key = data.get("key")
    value = data.get("value")
    if not key or value is None:
        return jsonify({"error": "Key or value missing"}), 400
    settings = get_settings()
    settings[key] = value
    save_settings(settings)
    return jsonify({"success": True, "project": get_current_project_name()})
