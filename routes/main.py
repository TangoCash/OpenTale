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


def _context_from_model_list(base_url: str, model: str, api_key: str = ""):
    """Context length from an OpenAI-style model list that reports it (OpenRouter's
    /api/v1/models has "context_length" per model). None if not reported."""
    import json as _json
    import urllib.request

    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    req = urllib.request.Request(base_url.rstrip("/") + "/models", headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        data = _json.loads(r.read().decode("utf-8"))
    for entry in data.get("data") or []:
        if entry.get("id") != model:
            continue
        tokens = (entry.get("context_length") or entry.get("max_context_length")
                  or (entry.get("top_provider") or {}).get("context_length"))
        return int(tokens) if tokens else None
    return None


def detect_context_length(base_url: str, model: str, api_key: str = ""):
    """Context length of the model, if the server reports it: LM Studio's /api/v0/models
    (the length the model is loaded with) or a model list with context lengths
    (OpenRouter). Returns (tokens, source) or (None, reason)."""
    import json as _json
    import urllib.parse
    import urllib.request

    base_url = (base_url or "").strip()
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    if not root.startswith(("http://", "https://")) or not model:
        return None, "Base URL and model are needed."
    if "openrouter.ai" not in root:
        url = f"{root}/api/v0/models/{urllib.parse.quote(model, safe='')}"
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                info = _json.loads(r.read().decode("utf-8"))
            if info.get("loaded_context_length"):
                return int(info["loaded_context_length"]), "loaded"
            if info.get("max_context_length"):
                return int(info["max_context_length"]), "maximum (model not loaded)"
        except Exception:
            pass
    try:
        tokens = _context_from_model_list(base_url, model, api_key)
    except Exception:
        tokens = None
    if tokens:
        return tokens, "reported by the provider"
    return None, "The server does not report the context length (LM Studio and OpenRouter do). Enter it by hand."


@bp.route("/api/context_size", methods=["POST"])
def api_context_size():
    data = request.json or {}
    cfg = get_config()["config_list"][0]
    tokens, detail = detect_context_length(data.get("base_url") or cfg["base_url"], data.get("model") or cfg["model"],
                                           data.get("api_key") or cfg.get("api_key") or "")
    if tokens is None:
        return jsonify({"success": False, "error": detail})
    return jsonify({"success": True, "context_size": tokens, "detail": detail})


SEARCH_TEST_ENGINES = "bing,brave,duckduckgo,google,mojeek,qwant,startpage,wikipedia"


@bp.route("/api/searxng_test", methods=["POST"])
def api_searxng_test():
    """Ask every engine (the configured ones, or a common set) one short query and report
    which of them deliver results, so the engine list can be chosen from what works."""
    from concurrent.futures import ThreadPoolExecutor

    from agents import BookAgents
    from config import language_info
    from storage import book_language

    data = request.json or {}
    host = (data.get("host") or "").strip()
    if not host:
        return jsonify({"success": False, "error": "SearXNG host is missing."}), 400
    raw = data.get("engines") or SEARCH_TEST_ENGINES
    engines = [e.strip().lower() for e in raw.replace(";", ",").split(",") if e.strip()]
    language = (language_info(book_language()).get("code") or "").split("-")[0].lower()
    query = "Leuchtturm" if language == "de" else "lighthouse"

    def check(engine):
        results = BookAgents._searxng_search(host, query, timeout=20, language=language, engines=engine)
        own = [r for r in results if r.get("engine") == engine or not r.get("engine")]
        problem = BookAgents._search_problems.get(engine, "")
        return {"engine": engine, "results": len(own), "problem": problem}

    BookAgents._search_problems = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        report = list(pool.map(check, engines))
    working = [r["engine"] for r in report if r["results"]]
    return jsonify({"success": True, "query": query, "language": language, "report": report,
                    "working": ",".join(working)})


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
