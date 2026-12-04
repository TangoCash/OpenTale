"""
Flask web application for OpenTale — powered by LangChain.

Routes live in routes/ (one blueprint per area); file access in storage.py and
project.py; model-output parsing in parsers.py.
"""

import os
import sys

from flask import Flask

from agents import PROMPT_DEBUGGING_DIR, check_openai_connection
from config import debug_enabled, get_config
from project import get_current_project_name, list_projects, paths
from routes import book, chapters, main, planning


def create_app() -> Flask:
    app = Flask(__name__)
    # Only used to sign flash messages. Set OPENTALE_SECRET_KEY to keep them across restarts.
    app.secret_key = os.environ.get("OPENTALE_SECRET_KEY") or os.urandom(24)

    for module in (main, planning, chapters, book):
        app.register_blueprint(module.bp)

    @app.context_processor
    def inject_project():
        return {"current_project": get_current_project_name(), "projects": list_projects()}

    with app.app_context():
        paths().ensure_dirs()

    return app


app = create_app()


def _flask_debug_requested() -> bool:
    """Flask's interactive debugger runs code from the browser, so it is opt-in only."""
    return os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "t", "yes")


if __name__ == "__main__":
    # The status messages contain emoji; don't crash on consoles/log files that can't show them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    check_openai_connection(get_config())
    if debug_enabled():
        print("=" * 50)
        print("🚀 CAUTION: DEBUG mode is enabled.")
        print(f"📝 Prompts, requests, and responses will be saved to the '{PROMPT_DEBUGGING_DIR}' directory.")
        print("=" * 50)
    app.run(debug=_flask_debug_requested())
